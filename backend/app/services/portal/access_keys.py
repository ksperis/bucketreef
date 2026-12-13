# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import logging
import re
import secrets
from typing import Optional, TYPE_CHECKING

from sqlalchemy import select

from app.core.db_transactions import rollback_safely, run_replayable_db_unit
from app.db import AccountIAMUser, PortalExternalAccessCredential, PortalStorageSpaceMetadata, S3Account, User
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

    def create_external_access_key(
        self,
        user: User,
        access: "AccountAccess",
        payload: PortalAccessKeyCreate,
    ) -> PortalAccessKey:
        metadata, external_email, permission = self._validate_external_access_key_request(user, access, payload)
        iam_service = self._get_iam_service(access.account)
        iam_username = self._external_username(access.account, metadata, external_email)
        iam_user: Optional[IAMUser] = None
        new_key: Optional[ModelAccessKey] = None
        credential_id: int | None = None
        projection_attempted = False
        try:
            iam_user, _ = iam_service.create_user(iam_username, create_key=False, allow_existing=False)
            iam_service.put_user_inline_policy(
                iam_username,
                self._external_access_policy_name,
                self._external_access_policy(access.account, metadata.bucket_name, permission),
            )
            new_key = iam_service.create_access_key(iam_username)
            account_id = int(access.account.id)
            metadata_id = int(metadata.id)
            bucket_name = str(metadata.bucket_name)
            created_by_user_id = int(user.id)
            persisted_iam_user_id = iam_user.user_id or iam_user.arn or iam_username
            persisted_iam_username = iam_user.name or iam_username
            access_key_id = str(new_key.access_key_id)
            status = new_key.status or "Active"
            persisted_at = utcnow()

            def stage_credential_once(write_db) -> int:
                credential = PortalExternalAccessCredential(
                    account_id=account_id,
                    storage_space_metadata_id=metadata_id,
                    bucket_name=bucket_name,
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
            credential = self.db.get(
                PortalExternalAccessCredential,
                credential_id,
                populate_existing=True,
            )
            if credential is None:  # pragma: no cover - defensive consistency check
                raise PortalOperationError("External Portal access could not be reloaded.")
            projection_attempted = True
            self._sync_storage_space_access_projection(access.account, metadata, sync_participants=False)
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
        iam_service.update_access_key_status(link.iam_username, access_key_id, status_value)
        metas = iam_service.list_access_keys(link.iam_username)
        meta = next((m for m in metas if m.access_key_id == access_key_id), None)
        if meta is None:
            raise PortalNotFoundError("Clé introuvable après mise à jour")
        return portal_access_key_from_iam_metadata(
            meta,
            is_portal=False,
            deletable=True,
            active_default=active,
            status=meta.status or status_value,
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
        iam_service.delete_access_key(link.iam_username, access_key_id)
        return None
