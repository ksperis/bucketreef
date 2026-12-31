# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import logging
import re
import secrets
from typing import Any, Optional, TYPE_CHECKING

from sqlalchemy import delete, select

from app.core.db_transactions import rollback_safely, run_replayable_db_unit
from app.db import (
    AccountIAMUser,
    PortalExternalAccessCredential,
    PortalExternalAccessCredentialIntent,
    PortalStorageSpaceMetadata,
    S3Account,
    User,
)
from app.core.domain_enums import PortalAccountRole
from app.models.app_settings import PortalEffectiveSettings
from app.models.iam import AccessKey as ModelAccessKey, IAMUser
from app.models.portal_storage_spaces import PortalStorageSpaceRole
from app.models.portal_access_keys import (
    PortalAccessKey,
    PortalAccessKeyCreate,
    PortalAccessKeysState,
    PortalIAMUser,
)
from app.services.iam_verified_mutations import delete_iam_access_key, update_iam_access_key_status
from app.services.managed_resource_naming import (
    PORTAL_EXTERNAL_STORAGE_SPACE_SID,
    portal_external_iam_username,
)
from app.services.mappers.portal import (
    portal_access_key_from_external_credential,
    portal_access_key_from_iam_metadata,
)
from app.services.portal.exceptions import (
    PortalAccessKeyLimitExceeded,
    PortalAccessKeyManagementDisabled,
    PortalAccessKeyProtected,
    PortalBadRequestError,
    PortalConflictError,
    PortalNotFoundError,
    PortalOperationError,
)
from app.services.s3_client_options import resolve_s3_client_options
from app.utils.time import utcnow

if TYPE_CHECKING:
    from app.services.access_context_contracts import AccountAccess
    from app.services.rgw_iam import RGWIAMService

logger = logging.getLogger(__name__)

_EXTERNAL_REVOCATION_PENDING_STATUS = "RevocationPending"


class PortalAccessKeysMixin:
    def _delete_storage_space_external_iam_credentials(
        self,
        account: S3Account,
        metadata: PortalStorageSpaceMetadata,
    ) -> int:
        credentials = self.db.scalars(
            select(PortalExternalAccessCredential).where(
                PortalExternalAccessCredential.account_id == account.id,
                PortalExternalAccessCredential.storage_space_metadata_id == metadata.id,
                PortalExternalAccessCredential.revoked_at.is_(None),
            )
        ).all()
        if not credentials:
            return 0
        iam_service = self._get_iam_service(account)
        for credential in credentials:
            iam_service.delete_access_key(credential.iam_username, credential.access_key_id)
            iam_service.delete_user_inline_policy(
                credential.iam_username,
                self._external_access_policy_name,
            )
            iam_service.delete_user(credential.iam_username)
        return len(credentials)

    def list_access_keys(self, user: User, access: "AccountAccess") -> list[PortalAccessKey]:
        keys: list[PortalAccessKey] = []
        link = self._existing_portal_link(user, access.account)
        if link and link.iam_username:
            iam_service = self._get_iam_service(access.account)
            if iam_service.get_user(link.iam_username):
                keys.extend(self._list_access_keys(link, iam_service, include_portal=False))
        keys.extend(self._list_external_access_keys(user, access.account))
        return keys

    def get_access_keys_state(self, user: User, access: "AccountAccess") -> PortalAccessKeysState:
        portal_settings = self.get_effective_portal_settings(access.account)
        s3_endpoint, _, force_path_style, _ = resolve_s3_client_options(access.account)
        link = self._existing_portal_link(user, access.account)
        iam_user = None
        access_keys: list[PortalAccessKey] = []
        if link and link.iam_username:
            iam_service = self._get_iam_service(access.account)
            iam_user = iam_service.get_user(link.iam_username)
            if iam_user:
                access_keys = self._list_access_keys(link, iam_service, include_portal=False)
        access_keys.extend(self._list_external_access_keys(user, access.account))
        return PortalAccessKeysState(
            iam_user=PortalIAMUser(
                iam_user_id=link.iam_user_id if link else None,
                iam_username=link.iam_username if link else None,
                arn=iam_user.arn if iam_user else None,
                created_at=link.created_at if link else None,
            ),
            s3_endpoint=s3_endpoint,
            force_path_style=force_path_style,
            access_keys=access_keys,
            can_manage_access_keys=portal_settings.allow_portal_user_access_key_create,
            can_create_external_access=bool(
                access.portal_role == PortalAccountRole.PORTAL_MANAGER.value
                or (
                    access.portal_role == PortalAccountRole.PORTAL_USER.value
                    and portal_settings.allow_portal_user_external_sharing
                )
            ),
            max_access_keys=portal_settings.max_portal_user_access_keys,
        )

    def _list_external_credentials(
        self,
        user: User,
        account: S3Account,
    ) -> list[PortalExternalAccessCredential]:
        return self.db.scalars(
            select(PortalExternalAccessCredential)
            .where(
                PortalExternalAccessCredential.account_id == account.id,
                PortalExternalAccessCredential.created_by_user_id == user.id,
                PortalExternalAccessCredential.revoked_at.is_(None),
            )
            .order_by(PortalExternalAccessCredential.created_at.desc(), PortalExternalAccessCredential.id.desc())
        ).all()

    def _list_external_access_keys(self, user: User, account: S3Account) -> list[PortalAccessKey]:
        keys: list[PortalAccessKey] = []
        for credential in self._list_external_credentials(user, account):
            metadata = credential.storage_space
            keys.append(
                portal_access_key_from_external_credential(
                    credential,
                    storage_space_name=self._display_storage_space_name(credential.bucket_name, metadata),
                )
            )
        return keys

    def _find_external_credential(
        self,
        user: User,
        account: S3Account,
        access_key_id: str,
    ) -> Optional[PortalExternalAccessCredential]:
        return self.db.scalar(
            select(PortalExternalAccessCredential).where(
                PortalExternalAccessCredential.account_id == account.id,
                PortalExternalAccessCredential.created_by_user_id == user.id,
                PortalExternalAccessCredential.access_key_id == access_key_id,
                PortalExternalAccessCredential.revoked_at.is_(None),
            )
        )

    def _ensure_access_key_management_allowed(self, access: "AccountAccess") -> PortalEffectiveSettings:
        portal_settings = self.get_effective_portal_settings(access.account)
        if not portal_settings.allow_portal_user_access_key_create:
            raise PortalAccessKeyManagementDisabled("Portal access-key management is disabled for this account.")
        return portal_settings

    def _ensure_personal_iam_user_access_key_limit(
        self,
        *,
        portal_settings: PortalEffectiveSettings,
        personal_key_count: int,
    ) -> None:
        if personal_key_count >= portal_settings.max_portal_user_access_keys:
            raise PortalAccessKeyLimitExceeded(
                f"Maximum IAM user keys reached ({portal_settings.max_portal_user_access_keys}). Delete a key before creating a new one."
            )

    def create_access_key(
        self,
        user: User,
        access: "AccountAccess",
        payload: PortalAccessKeyCreate,
    ) -> PortalAccessKey:
        if payload.target_type == "external":
            return self.create_external_access_key(user, access, payload)
        return self.create_personal_access_key(user, access)

    def create_personal_access_key(self, user: User, access: "AccountAccess") -> PortalAccessKey:
        portal_settings = self.get_effective_portal_settings(access.account)
        if not portal_settings.allow_portal_user_access_key_create:
            raise PortalAccessKeyManagementDisabled("Portal access-key management is disabled for this account.")
        iam_service = self._get_iam_service(access.account)
        link, _, _ = self._ensure_portal_user(user, access.account, iam_service)
        self._sync_user_group_membership(
            iam_service,
            link.iam_username,
            access.portal_role,
            account=access.account,
        )
        if not link.iam_username:
            raise PortalOperationError("IAM username missing for this portal user")
        existing_user_keys = self._list_access_keys(link, iam_service, include_portal=False)
        self._ensure_personal_iam_user_access_key_limit(
            portal_settings=portal_settings,
            personal_key_count=len(existing_user_keys),
        )
        self._sync_personal_access_key_permissions(user, access, iam_service, link)
        new_key = iam_service.create_access_key(link.iam_username)
        return portal_access_key_from_iam_metadata(
            new_key,
            is_portal=False,
            deletable=True,
            secret_access_key=new_key.secret_access_key,
        )

    def _sync_personal_access_key_permissions(
        self,
        user: User,
        access: "AccountAccess",
        iam_service: RGWIAMService,
        link: AccountIAMUser,
    ) -> None:
        self._set_portal_storage_space_bucket_policy_sync_state(link, synced=False)
        self._sync_user_storage_space_projection(
            user, access.account, access.portal_role, iam_service, link.iam_username
        )
        # A previous attempt can have persisted the IAM identity before the
        # bucket policies were synchronized. Reconcile on retries as well.
        self._sync_account_storage_space_bucket_policies(access.account)
        self._set_portal_storage_space_bucket_policy_sync_state(link, synced=True)

    def _external_username(self, account: S3Account, metadata: PortalStorageSpaceMetadata, external_email: str) -> str:
        local_part = external_email.split("@", 1)[0]
        slug = re.sub(r"[^a-z0-9-]+", "-", local_part.strip().lower())
        slug = re.sub(r"-+", "-", slug).strip("-") or "external"
        token = secrets.token_hex(4)
        return portal_external_iam_username(account.id, metadata.id, slug, token)

    def _external_permission_role(self, permission: Optional[str]) -> PortalStorageSpaceRole:
        if permission == "read_write":
            return "Editor"
        return "Viewer"

    def _external_access_policy(
        self,
        account: S3Account,
        bucket_name: str,
        permission: Optional[str],
    ) -> dict:
        role = self._external_permission_role(permission)
        return {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Sid": PORTAL_EXTERNAL_STORAGE_SPACE_SID,
                    "Effect": "Allow",
                    "Action": self._storage_space_role_actions(role),
                    "Resource": self._bucket_arns(bucket_name, account),
                }
            ],
        }

    def _validate_external_access_key_request(
        self,
        user: User,
        access: "AccountAccess",
        payload: PortalAccessKeyCreate,
    ) -> tuple[PortalStorageSpaceMetadata, str, str]:
        if payload.target_type != "external":
            raise PortalBadRequestError("External credential payload required.")
        storage_space_id = (payload.storage_space_id or "").strip()
        if not storage_space_id:
            raise PortalBadRequestError("Storage Space is required for external credentials.")
        external_email = (payload.external_email or "").strip()
        if not external_email:
            raise PortalBadRequestError("External user label is required.")
        bucket_name = self._resolve_storage_space_bucket_name(user, access, storage_space_id)
        if not bucket_name:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        self._require_storage_space_full_content_access(user, access, bucket_name)
        metadata = self._require_storage_space_active(access.account, bucket_name)
        if metadata is None:
            raise PortalOperationError("Storage space metadata is missing.")
        if (
            access.portal_role != PortalAccountRole.PORTAL_MANAGER.value
            and not self._portal_user_can_create_external_sharing(user, access, bucket_name)
        ):
            raise PortalAccessKeyManagementDisabled(
                "External sharing is disabled for this Portal user."
            )
        permission = payload.permission if payload.permission in {"read_only", "read_write"} else "read_only"
        return metadata, external_email, permission

    def _record_external_credential_intent(
        self,
        *,
        account_id: int,
        metadata_id: int,
        created_by_user_id: int,
        external_email: str,
        permission: str,
        iam_username: str,
    ) -> int:
        def record_once(write_db) -> int:
            intent = write_db.scalar(
                select(PortalExternalAccessCredentialIntent).where(
                    PortalExternalAccessCredentialIntent.account_id == account_id,
                    PortalExternalAccessCredentialIntent.iam_username == iam_username,
                )
            )
            now = utcnow()
            if intent is None:
                intent = PortalExternalAccessCredentialIntent(
                    account_id=account_id,
                    storage_space_metadata_id=metadata_id,
                    created_by_user_id=created_by_user_id,
                    external_email=external_email,
                    permission=permission,
                    iam_username=iam_username,
                    steps={},
                    created_at=now,
                    updated_at=now,
                )
                write_db.add(intent)
            else:
                # The same deterministic username is reused only after a
                # verified cleanup; start a fresh confirmation cycle.
                intent.storage_space_metadata_id = metadata_id
                intent.created_by_user_id = created_by_user_id
                intent.external_email = external_email
                intent.permission = permission
                intent.steps = {}
                intent.cleanup_error = None
                intent.updated_at = now
            write_db.flush()
            return int(intent.id)

        return run_replayable_db_unit(self.db, record_once)

    def _confirm_external_credential_step(
        self,
        intent_id: int,
        step: str,
        value: Any = True,
    ) -> None:
        def confirm_once(write_db) -> None:
            intent = write_db.get(PortalExternalAccessCredentialIntent, intent_id)
            if intent is None:  # pragma: no cover - defensive consistency check
                raise PortalOperationError(
                    "External Portal credential journal entry is missing during confirmation."
                )
            intent.steps = {**(intent.steps or {}), step: value}
            intent.updated_at = utcnow()

        run_replayable_db_unit(self.db, confirm_once)

    def _complete_external_credential_journal(self, intent_id: int) -> None:
        def complete_once(write_db) -> None:
            write_db.execute(
                delete(PortalExternalAccessCredentialIntent).where(
                    PortalExternalAccessCredentialIntent.id == intent_id
                )
            )

        run_replayable_db_unit(self.db, complete_once)

    def _mark_external_credential_journal_error(
        self,
        intent_id: int,
        message: str,
    ) -> None:
        def mark_once(write_db) -> None:
            intent = write_db.get(PortalExternalAccessCredentialIntent, intent_id)
            if intent is None:  # pragma: no cover - defensive consistency check
                return
            intent.cleanup_error = message
            intent.updated_at = utcnow()

        run_replayable_db_unit(self.db, mark_once)

    def _finalize_failed_external_credential_journal(
        self,
        intent_id: int,
        *,
        compensation_failed: bool,
        identity_created_known: bool,
        error: Exception,
    ) -> None:
        try:
            if compensation_failed:
                self._mark_external_credential_journal_error(intent_id, str(error))
            elif identity_created_known:
                # Every confirmed remote effect was compensated; only when
                # the identity creation itself failed is the remote state
                # ambiguous, and the journal then stays pending so the
                # recovery probe on the next attempt can establish the facts.
                self._complete_external_credential_journal(intent_id)
        except Exception as journal_exc:  # pragma: no cover - defensive
            # The recovery path reconciles a stale journal entry on the next
            # creation attempt, so a journal write failure must not mask the
            # original creation error.
            logger.error(
                "Unable to finalize the external Portal credential journal %s: %s",
                intent_id,
                journal_exc,
            )

    def _recover_pending_external_credential_intents(
        self,
        access: "AccountAccess",
    ) -> None:
        intents = list(
            self.db.execute(
                select(PortalExternalAccessCredentialIntent)
                .where(PortalExternalAccessCredentialIntent.account_id == access.account.id)
                .order_by(PortalExternalAccessCredentialIntent.id)
            ).scalars()
        )
        if not intents:
            return
        iam_service = self._get_iam_service(access.account)
        for intent in intents:
            self._recover_external_credential_intent(iam_service, access, intent)

    def _recover_external_credential_intent(
        self,
        iam_service,
        access: "AccountAccess",
        intent: PortalExternalAccessCredentialIntent,
    ) -> None:
        account = access.account
        intent_id = int(intent.id)
        steps = dict(intent.steps or {})
        iam_username = str(intent.iam_username)
        if steps.get("projection_confirmed") is True:
            # The credential is fully published; only the stale journal entry remains.
            self._complete_external_credential_journal(intent_id)
            return
        space_gone = (
            self.db.scalar(
                select(PortalStorageSpaceMetadata.id).where(
                    PortalStorageSpaceMetadata.id == int(intent.storage_space_metadata_id),
                    PortalStorageSpaceMetadata.account_id == account.id,
                )
            )
            is None
        )
        credential_id = steps.get("credential_id")
        if credential_id is not None and not space_gone:
            # Staged but never published: the one-time secret was lost with
            # the interrupted response, so clean the credential up before a
            # new issuance instead of leaving a secretless active key behind.
            credential = self.db.scalar(
                select(PortalExternalAccessCredential).where(
                    PortalExternalAccessCredential.id == int(credential_id),
                    PortalExternalAccessCredential.iam_username == iam_username,
                )
            )
            if credential is not None:
                self._cleanup_interrupted_external_credential_remote(iam_service, intent, steps)
                self._remove_staged_external_credential(int(credential_id))
                self._complete_external_credential_journal(intent_id)
                return
            # The credential row is already gone (space deletion cascade or
            # manual removal); the remote cleanup below still applies.
        if steps.get("identity_created") is not True:
            # Creation was never confirmed: probe the deterministic identity
            # name recorded in the journal before touching remote state.
            try:
                existing_user = iam_service.get_user(iam_username)
            except Exception as exc:
                message = (
                    f"Unable to establish whether the external Portal identity "
                    f"'{iam_username}' was created: {exc}"
                )
                self._mark_external_credential_journal_error(intent_id, message)
                raise PortalOperationError(message) from exc
            if existing_user is not None:
                message = (
                    f"Creation of external Portal identity '{iam_username}' was not "
                    "confirmed and the identity exists. Verify its ownership, "
                    "remove it, then retry."
                )
                self._mark_external_credential_journal_error(intent_id, message)
                raise PortalOperationError(message)
            self._complete_external_credential_journal(intent_id)
            return
        # Confirmed remote effects that never reached publication: remove them.
        self._cleanup_interrupted_external_credential_remote(iam_service, intent, steps)
        self._complete_external_credential_journal(intent_id)

    def _cleanup_interrupted_external_credential_remote(
        self,
        iam_service,
        intent: PortalExternalAccessCredentialIntent,
        steps: dict,
    ) -> None:
        # The IAM deletion helpers tolerate missing entities, so this cleanup
        # is idempotent and safe to retry on every reconciliation.
        failed = self._cleanup_external_iam_resources(
            iam_service,
            iam_username=str(intent.iam_username),
            access_key_id=steps.get("access_key_id"),
            cleanup_identity=True,
        )
        if failed:
            message = (
                f"Unable to clean the interrupted external Portal access "
                f"'{intent.iam_username}'. Verify the remote state, then retry."
            )
            self._mark_external_credential_journal_error(int(intent.id), message)
            raise PortalOperationError(message)

    def _remove_staged_external_credential(self, credential_id: int) -> None:
        def remove_once(write_db) -> None:
            current = write_db.get(PortalExternalAccessCredential, credential_id)
            if current is not None:
                write_db.delete(current)

        run_replayable_db_unit(self.db, remove_once)

    def create_external_access_key(
        self,
        user: User,
        access: "AccountAccess",
        payload: PortalAccessKeyCreate,
    ) -> PortalAccessKey:
        metadata, external_email, permission = self._validate_external_access_key_request(user, access, payload)
        self._recover_pending_external_credential_intents(access)
        iam_service = self._get_iam_service(access.account)
        iam_username = self._external_username(access.account, metadata, external_email)
        intent_id = self._record_external_credential_intent(
            account_id=int(access.account.id),
            metadata_id=int(metadata.id),
            created_by_user_id=int(user.id),
            external_email=external_email,
            permission=permission,
            iam_username=iam_username,
        )
        iam_user: Optional[IAMUser] = None
        new_key: Optional[ModelAccessKey] = None
        credential_id: int | None = None
        projection_attempted = False
        try:
            iam_user, _ = iam_service.create_user(iam_username, create_key=False, allow_existing=False)
            self._confirm_external_credential_step(intent_id, "identity_created")
            iam_service.put_user_inline_policy(
                iam_username,
                self._external_access_policy_name,
                self._external_access_policy(access.account, metadata.bucket_name, permission),
            )
            self._confirm_external_credential_step(intent_id, "policy_applied")
            new_key = iam_service.create_access_key(iam_username)
            self._confirm_external_credential_step(intent_id, "access_key_id", str(new_key.access_key_id))
            metadata_id = int(metadata.id)
            created_by_user_id = int(user.id)
            persisted_iam_user_id = iam_user.user_id or iam_user.arn or iam_username
            persisted_iam_username = iam_user.name or iam_username
            access_key_id = str(new_key.access_key_id)
            status = new_key.status or "Active"
            persisted_at = utcnow()

            def stage_credential_once(write_db) -> int:
                # The publish transaction re-verifies the persisted Storage Space
                # and derives the account and bucket from its canonical row, so a
                # credential can never be staged against a space that vanished or
                # got archived while the remote IAM effects were in flight, nor
                # carry identifiers diverging from the anchored metadata.
                space = write_db.scalar(
                    select(PortalStorageSpaceMetadata)
                    .where(PortalStorageSpaceMetadata.id == metadata_id)
                    .with_for_update()
                )
                if space is None or space.archived_at is not None:
                    raise PortalConflictError(
                        "Storage space is no longer available for external access."
                    )
                credential = PortalExternalAccessCredential(
                    account_id=space.account_id,
                    storage_space_metadata_id=space.id,
                    bucket_name=space.bucket_name,
                    created_by_user_id=created_by_user_id,
                    external_email=external_email,
                    permission=permission,
                    iam_user_id=persisted_iam_user_id,
                    iam_username=persisted_iam_username,
                    access_key_id=access_key_id,
                    status=status,
                    created_at=persisted_at,
                    updated_at=persisted_at,
                )
                write_db.add(credential)
                write_db.flush()
                return int(credential.id)

            credential_id = run_replayable_db_unit(self.db, stage_credential_once)
            self._confirm_external_credential_step(intent_id, "credential_id", credential_id)
            credential = self.db.get(
                PortalExternalAccessCredential,
                credential_id,
                populate_existing=True,
            )
            if credential is None:  # pragma: no cover - defensive consistency check
                raise PortalOperationError("External Portal access could not be reloaded.")
            projection_attempted = True
            self._sync_storage_space_access_projection(access.account, metadata, sync_participants=False)
            self._confirm_external_credential_step(intent_id, "projection_confirmed")
            self._complete_external_credential_journal(intent_id)
        except Exception as exc:
            rollback_error = rollback_safely(self.db)
            if rollback_error is not None:  # pragma: no cover - defensive database failure
                logger.error(
                    "Unable to roll back failed external Portal access creation: %s",
                    rollback_error,
                )
            local_rollback_failed = False
            if credential_id is not None and rollback_error is None:
                try:
                    def remove_credential_once(write_db) -> None:
                        current = write_db.get(PortalExternalAccessCredential, credential_id)
                        if current is not None:
                            write_db.delete(current)

                    run_replayable_db_unit(self.db, remove_credential_once)
                except Exception as rollback_exc:  # pragma: no cover - defensive database failure
                    logger.error(
                        "Unable to remove failed external Portal credential %s: %s",
                        credential_id,
                        rollback_exc,
                    )
                    local_rollback_failed = True
            projection_rollback_failed = False
            if projection_attempted:
                try:
                    self._sync_storage_space_access_projection(
                        access.account,
                        metadata,
                        sync_participants=False,
                    )
                except Exception as rollback_exc:  # pragma: no cover - defensive remote failure
                    logger.error(
                        "Unable to restore storage-space access projection after failed external credential creation: %s",
                        rollback_exc,
                    )
                    projection_rollback_failed = True
            iam_rollback_failed = self._rollback_created_external_credential(
                iam_service,
                iam_username=iam_username,
                iam_user=iam_user,
                new_key=new_key,
            )
            if rollback_error is None:
                self._finalize_failed_external_credential_journal(
                    intent_id,
                    compensation_failed=(
                        local_rollback_failed
                        or projection_rollback_failed
                        or iam_rollback_failed
                    ),
                    identity_created_known=iam_user is not None or new_key is not None,
                    error=exc,
                )
            if (
                rollback_error is not None
                or local_rollback_failed
                or projection_rollback_failed
                or iam_rollback_failed
            ):
                raise PortalOperationError(
                    "Unable to create external Portal access. Local or remote rollback also failed."
                ) from exc
            raise
        self.db.refresh(credential)
        return portal_access_key_from_external_credential(
            credential,
            storage_space_name=self._display_storage_space_name(metadata.bucket_name, metadata),
            secret_access_key=new_key.secret_access_key if new_key else None,
        )

    def _rollback_created_external_credential(
        self,
        iam_service,
        *,
        iam_username: str,
        iam_user: Optional[IAMUser],
        new_key: Optional[ModelAccessKey],
    ) -> bool:
        return self._cleanup_external_iam_resources(
            iam_service,
            iam_username=iam_username,
            access_key_id=new_key.access_key_id if new_key is not None else None,
            cleanup_identity=iam_user is not None,
        )

    def _cleanup_external_iam_resources(
        self,
        iam_service,
        *,
        iam_username: str,
        access_key_id: Optional[str],
        cleanup_identity: bool,
    ) -> bool:
        cleanup_steps = []
        if access_key_id is not None:
            cleanup_steps.append(
                (
                    "access key",
                    lambda: iam_service.delete_access_key(iam_username, access_key_id),
                )
            )
        if cleanup_identity:
            cleanup_steps.extend(
                [
                    (
                        "inline policy",
                        lambda: iam_service.delete_user_inline_policy(
                            iam_username,
                            self._external_access_policy_name,
                        ),
                    ),
                    ("IAM user", lambda: iam_service.delete_user(iam_username)),
                ]
            )
        failed = False
        for resource, cleanup in cleanup_steps:
            try:
                cleanup()
            except Exception as exc:  # pragma: no cover - defensive remote failure
                logger.error(
                    "Unable to clean external Portal %s for %s: %s",
                    resource,
                    iam_username,
                    exc,
                )
                failed = True
        return failed

    def _persist_external_access_key_status(
        self,
        account: S3Account,
        credential: PortalExternalAccessCredential,
        *,
        remote_status: str,
        persisted_status: str,
        action: str,
    ) -> None:
        iam_service = self._get_iam_service(account)
        credential_id = int(credential.id)
        iam_username = str(credential.iam_username)
        access_key_id = str(credential.access_key_id)
        previous_status = str(credential.status)
        previous_updated_at = credential.updated_at
        metadata_id = int(credential.storage_space_metadata_id)
        persisted_at = utcnow()
        remote_update_attempted = False
        projection_attempted = False
        local_persisted = False
        try:
            if previous_status != remote_status:
                iam_service.update_access_key_status(
                    iam_username,
                    access_key_id,
                    remote_status,
                )
                remote_update_attempted = True

            def persist_status_once(write_db) -> None:
                current = write_db.get(PortalExternalAccessCredential, credential_id)
                if current is None or current.revoked_at is not None:
                    raise PortalConflictError("External Portal access no longer exists.")
                if current.status != previous_status:
                    raise PortalConflictError(
                        "External Portal access changed while its status was being updated. Retry the operation."
                    )
                current.status = persisted_status
                current.updated_at = persisted_at

            run_replayable_db_unit(self.db, persist_status_once)
            local_persisted = True
            metadata = self.db.get(PortalStorageSpaceMetadata, metadata_id)
            if metadata is not None:
                projection_attempted = True
                self._sync_storage_space_access_projection(
                    account,
                    metadata,
                    sync_participants=False,
                )
        except Exception as exc:
            rollback_error = rollback_safely(self.db)
            if rollback_error is not None:  # pragma: no cover - defensive database failure
                logger.error("Unable to roll back failed %s: %s", action, rollback_error)
            local_rollback_failed = False
            if local_persisted and rollback_error is None:
                try:
                    def restore_status_once(write_db) -> None:
                        current = write_db.get(PortalExternalAccessCredential, credential_id)
                        if current is None:
                            return
                        if current.status != persisted_status or current.updated_at != persisted_at:
                            raise PortalConflictError(
                                "External Portal access changed while a failed status update was being restored."
                            )
                        current.status = previous_status
                        current.updated_at = previous_updated_at

                    run_replayable_db_unit(self.db, restore_status_once)
                except Exception as rollback_exc:  # pragma: no cover - defensive database failure
                    logger.error(
                        "Unable to restore external Portal access-key database status %s: %s",
                        access_key_id,
                        rollback_exc,
                    )
                    local_rollback_failed = True
            remote_rollback_failed = False
            if remote_update_attempted:
                try:
                    iam_service.update_access_key_status(
                        iam_username,
                        access_key_id,
                        previous_status,
                    )
                except Exception as rollback_exc:  # pragma: no cover - defensive remote failure
                    logger.error(
                        "Unable to restore external IAM access-key status %s: %s",
                        access_key_id,
                        rollback_exc,
                    )
                    remote_rollback_failed = True
            projection_rollback_failed = False
            if (
                projection_attempted
                and rollback_error is None
                and not local_rollback_failed
            ):
                restored_metadata = self.db.get(PortalStorageSpaceMetadata, metadata_id)
                if restored_metadata is not None:
                    projection_rollback_failed = self._restore_storage_space_access_projection(
                        account,
                        restored_metadata,
                        sync_participants=False,
                    )
            if (
                rollback_error is not None
                or local_rollback_failed
                or remote_rollback_failed
                or projection_rollback_failed
            ):
                raise PortalOperationError(
                    f"Unable to {action}. Local or remote rollback also failed."
                ) from exc
            raise

    def _cleanup_external_credential_remote(
        self,
        iam_service,
        credential: PortalExternalAccessCredential,
    ) -> bool:
        return self._cleanup_external_iam_resources(
            iam_service,
            iam_username=credential.iam_username,
            access_key_id=credential.access_key_id,
            cleanup_identity=True,
        )

    def update_access_key_status(self, user: User, access: "AccountAccess", access_key_id: str, active: bool) -> PortalAccessKey:
        external = self._find_external_credential(user, access.account, access_key_id)
        if external is not None:
            if external.status == _EXTERNAL_REVOCATION_PENDING_STATUS:
                raise PortalConflictError(
                    "External Portal access revocation is pending. Retry deletion instead of changing its status."
                )
            status_value = "Active" if active else "Inactive"
            metadata = external.storage_space
            self._persist_external_access_key_status(
                access.account,
                external,
                remote_status=status_value,
                persisted_status=status_value,
                action="update external Portal access key",
            )
            self.db.refresh(external)
            return portal_access_key_from_external_credential(
                external,
                storage_space_name=self._display_storage_space_name(external.bucket_name, metadata),
            )
        self._ensure_access_key_management_allowed(access)
        iam_service = self._get_iam_service(access.account)
        link, _, _ = self._ensure_portal_user(user, access.account, iam_service)
        self._sync_user_group_membership(
            iam_service,
            link.iam_username,
            access.portal_role,
            account=access.account,
        )
        if not link.iam_username:
            raise PortalOperationError("IAM username missing for this portal user")
        if access_key_id == link.active_access_key:
            raise PortalAccessKeyProtected("Cannot update the portal access key")
        if active:
            self._sync_personal_access_key_permissions(user, access, iam_service, link)
        status_value = "Active" if active else "Inactive"
        meta = update_iam_access_key_status(iam_service, link.iam_username, access_key_id, status_value)
        return portal_access_key_from_iam_metadata(
            meta,
            is_portal=False,
            deletable=True,
        )

    def delete_access_key(self, user: User, access: "AccountAccess", access_key_id: str) -> Optional[PortalAccessKey]:
        external = self._find_external_credential(user, access.account, access_key_id)
        if external is not None:
            iam_service = self._get_iam_service(access.account)
            metadata = external.storage_space
            deleted = portal_access_key_from_external_credential(
                external,
                storage_space_name=self._display_storage_space_name(external.bucket_name, metadata),
            )
            if external.status != _EXTERNAL_REVOCATION_PENDING_STATUS:
                self._persist_external_access_key_status(
                    access.account,
                    external,
                    remote_status="Inactive",
                    persisted_status=_EXTERNAL_REVOCATION_PENDING_STATUS,
                    action="start external Portal access revocation",
                )
                self.db.refresh(external)
            if self._cleanup_external_credential_remote(iam_service, external):
                raise PortalOperationError(
                    "External Portal access revocation is pending because remote cleanup failed. Retry deletion."
                )
            credential_id = int(external.id)
            revoked_at = utcnow()
            updated_at = utcnow()

            def finalize_revocation_once(write_db) -> None:
                current = write_db.get(PortalExternalAccessCredential, credential_id)
                if current is None:
                    raise PortalConflictError("External Portal access no longer exists.")
                if current.revoked_at is not None:
                    return
                if current.status != _EXTERNAL_REVOCATION_PENDING_STATUS:
                    raise PortalConflictError(
                        "External Portal access changed while revocation was being finalized. Retry deletion."
                    )
                current.status = "Inactive"
                current.revoked_at = revoked_at
                current.updated_at = updated_at

            try:
                run_replayable_db_unit(self.db, finalize_revocation_once)
            except Exception as exc:
                self.db.rollback()
                raise PortalOperationError(
                    "External Portal access was removed remotely, but local revocation is pending. Retry deletion."
                ) from exc
            return deleted
        self._ensure_access_key_management_allowed(access)
        iam_service = self._get_iam_service(access.account)
        link, _, _ = self._ensure_portal_user(user, access.account, iam_service)
        self._sync_user_group_membership(
            iam_service,
            link.iam_username,
            access.portal_role,
            account=access.account,
        )
        if access_key_id == link.active_access_key:
            raise PortalAccessKeyProtected("Cannot delete the portal access key")
        if not link.iam_username:
            raise PortalOperationError("IAM username missing for this portal user")
        delete_iam_access_key(iam_service, link.iam_username, access_key_id)
        return None
