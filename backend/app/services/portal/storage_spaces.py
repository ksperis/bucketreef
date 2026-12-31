# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import delete, func, select, update

from app.core.db_transactions import (
    acquire_sqlite_write_transaction,
    rollback_safely,
    run_replayable_db_unit,
)
from app.db import (
    PortalExternalAccessCredential,
    PortalPublicLink as DBPortalPublicLink,
    PortalStorageSpaceCreationIntent,
    PortalStorageSpaceGrant,
    PortalStorageSpaceMetadata,
    S3Account,
    User,
)
from app.core.domain_enums import PortalAccountRole
from app.models.portal_storage_spaces import (
    PortalStorageSpaceAccountMemberRole,
    PortalStorageSpaceCatalogEntry,
    PortalStorageSpaceInitialShare,
    PortalStorageSpaceNamingMode,
    PortalStorageSpaceRole,
    PortalStorageSpaceShareScope,
    PortalStorageSpaceUpdate,
    PortalStorageSpaceVisibility,
)
from app.services import s3_client, s3_deletion
from app.services.portal.exceptions import (
    PortalBadRequestError,
    PortalConflictError,
    PortalForbiddenError,
    PortalNotFoundError,
    PortalOperationError,
    PortalStorageSpaceNotEmpty,
)
from app.services.rgw_admin import RGWAdminError
from app.utils.rgw_identifiers import rgw_tenant_or_default
from app.utils.s3_errors import matches_s3_error
from app.utils.time import utcnow
from app.utils.usage_stats import extract_usage_stats

if TYPE_CHECKING:
    from app.services.access_context_contracts import AccountAccess


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _StorageSpaceDeletionSnapshot:
    participant_user_ids: set[int]
    external_access_count: int
    public_links: list[DBPortalPublicLink]
    storage_space_name: str
    origin: str


class PortalStorageSpacesMixin:
    def _acquire_storage_space_write_transaction(self, metadata_id: int) -> bool:
        def acquire_once(write_db) -> bool:
            changed = write_db.execute(
                update(PortalStorageSpaceMetadata)
                .where(PortalStorageSpaceMetadata.id == metadata_id)
                .values(id=PortalStorageSpaceMetadata.id)
            ).rowcount
            if changed != 1:
                raise PortalNotFoundError("Storage space not found or not allowed.")
            return True

        return acquire_sqlite_write_transaction(self.db, acquire_once) is True

    def create_storage_space(
        self,
        user: User,
        access: "AccountAccess",
        *,
        name: str,
        naming_mode: PortalStorageSpaceNamingMode,
        visibility: PortalStorageSpaceVisibility,
        share_scope: PortalStorageSpaceShareScope,
        account_member_role: Optional[PortalStorageSpaceAccountMemberRole],
        initial_shares: list[PortalStorageSpaceInitialShare],
        description: Optional[str] = None,
        project_key: Optional[str] = None,
        dataset_label: Optional[str] = None,
    ) -> PortalStorageSpaceCatalogEntry:
        portal_settings = self._validate_storage_space_creation_access(
            access,
            visibility=visibility,
        )
        share_scope, account_member_role = self._validate_storage_space_sharing(
            visibility,
            share_scope,
            account_member_role,
        )
        validated_initial_shares = self._validate_initial_storage_space_shares(
            access,
            visibility=visibility,
            share_scope=share_scope,
            initial_shares=initial_shares,
        )
        self._recover_pending_storage_space_creation_intents(user, access)
        bucket_name, origin, name_editable = self._storage_space_creation_target(
            user,
            access,
            name=name,
            naming_mode=naming_mode,
            portal_settings=portal_settings,
        )
        bucket_created = False
        account_id = int(access.account.id)
        user_id = int(user.id)
        self._record_storage_space_creation_intent(
            account_id,
            user_id,
            bucket_name,
            self._storage_space_creation_request_snapshot(
                name=name,
                naming_mode=naming_mode,
                visibility=visibility,
                share_scope=share_scope,
                account_member_role=account_member_role,
                initial_shares=validated_initial_shares,
                description=description,
                project_key=project_key,
                dataset_label=dataset_label,
            ),
        )
        try:
            self.create_bucket(user, access, bucket_name, portal_settings=portal_settings)
            bucket_created = True
            self._confirm_storage_space_creation_step(account_id, bucket_name, "bucket_created")
            self.sync_storage_space_server_access_logging(
                access.account,
                bucket_name,
                portal_settings=portal_settings,
            )
            metadata = self._persist_storage_space_metadata(
                account_id=account_id,
                user_id=user_id,
                bucket_name=bucket_name,
                display_name=name,
                description=description,
                visibility=visibility,
                share_scope=share_scope,
                account_member_role=account_member_role,
                project_key=project_key,
                dataset_label=dataset_label,
                origin=origin,
                name_editable=name_editable,
                initial_shares=validated_initial_shares,
            )
            self._confirm_storage_space_creation_step(
                account_id,
                bucket_name,
                "metadata_id",
                int(metadata.id),
            )
            try:
                self._sync_storage_space_access_projection(access.account, metadata)
            except Exception:
                self._remove_storage_space_metadata(int(metadata.id))
                raise
            self._confirm_storage_space_creation_step(account_id, bucket_name, "projection_confirmed")
            self._complete_storage_space_creation_intent(account_id, bucket_name)
        except Exception as exc:
            self.db.rollback()
            if bucket_created:
                self._cleanup_failed_storage_space_creation(user, access, account_id, bucket_name)
            elif matches_s3_error(
                exc,
                codes={"BucketAlreadyExists", "BucketAlreadyOwnedByYou"},
            ):
                # The bucket demonstrably pre-dated this attempt, so no
                # partial state of ours needs recovery: same principle as
                # the migration probe preparation.
                self._finish_storage_space_creation_journal(account_id, bucket_name)
            raise
        storage_space = self.get_storage_space(user, access, bucket_name)
        if storage_space is None:
            raise PortalOperationError("Created Storage Space is not visible.")
        return storage_space

    def _persist_storage_space_metadata(
        self,
        *,
        account_id: int,
        user_id: int,
        bucket_name: str,
        display_name: str,
        description: str | None,
        visibility: PortalStorageSpaceVisibility,
        share_scope: PortalStorageSpaceShareScope,
        account_member_role: PortalStorageSpaceAccountMemberRole | None,
        project_key: str | None,
        dataset_label: str | None,
        origin: str,
        name_editable: bool,
        initial_shares: list[PortalStorageSpaceInitialShare],
    ) -> PortalStorageSpaceMetadata:
        persisted_at = utcnow()
        share_rows = [(int(share.user_id), str(share.role)) for share in initial_shares]

        def persist_once(write_db) -> int:
            metadata = PortalStorageSpaceMetadata(
                account_id=account_id,
                bucket_name=bucket_name,
                display_name=display_name,
                description=description,
                owner_user_id=user_id if visibility == "private" else None,
                visibility=visibility,
                share_scope=share_scope,
                account_member_role=account_member_role,
                project_key=project_key,
                dataset_label=dataset_label,
                origin=origin,
                name_editable=name_editable,
                created_at=persisted_at,
                updated_at=persisted_at,
            )
            write_db.add(metadata)
            write_db.flush()
            for share_user_id, role in share_rows:
                write_db.add(
                    PortalStorageSpaceGrant(
                        storage_space_metadata_id=metadata.id,
                        user_id=share_user_id,
                        role=role,
                        created_by_user_id=user_id,
                        created_at=persisted_at,
                        updated_at=persisted_at,
                    )
                )
            write_db.flush()
            return int(metadata.id)

        metadata_id = run_replayable_db_unit(self.db, persist_once)
        metadata = self.db.get(
            PortalStorageSpaceMetadata,
            metadata_id,
            populate_existing=True,
        )
        if metadata is None:  # pragma: no cover - defensive consistency check
            raise PortalOperationError("Storage space metadata could not be reloaded.")
        return metadata

    def _remove_storage_space_metadata(self, metadata_id: int) -> None:
        def remove_once(write_db) -> None:
            write_db.execute(
                delete(PortalStorageSpaceMetadata).where(
                    PortalStorageSpaceMetadata.id == metadata_id
                )
            )

        run_replayable_db_unit(self.db, remove_once)

    def _storage_space_creation_request_snapshot(
        self,
        *,
        name: str,
        naming_mode: PortalStorageSpaceNamingMode,
        visibility: PortalStorageSpaceVisibility,
        share_scope: PortalStorageSpaceShareScope,
        account_member_role: Optional[PortalStorageSpaceAccountMemberRole],
        initial_shares: list[PortalStorageSpaceInitialShare],
        description: Optional[str],
        project_key: Optional[str],
        dataset_label: Optional[str],
    ) -> dict[str, Any]:
        # Secret-free snapshot of the creation request: the remote identity is
        # rebuilt from the account at recovery time, never read back from here.
        return {
            "name": name,
            "naming_mode": naming_mode,
            "visibility": visibility,
            "share_scope": share_scope,
            "account_member_role": account_member_role,
            "description": description,
            "project_key": project_key,
            "dataset_label": dataset_label,
            "initial_shares": [
                {"user_id": int(share.user_id), "role": str(share.role)}
                for share in initial_shares
            ],
        }

    def _record_storage_space_creation_intent(
        self,
        account_id: int,
        user_id: int,
        bucket_name: str,
        request: dict[str, Any],
    ) -> None:
        def record_once(write_db) -> None:
            intent = write_db.scalar(
                select(PortalStorageSpaceCreationIntent).where(
                    PortalStorageSpaceCreationIntent.account_id == account_id,
                    PortalStorageSpaceCreationIntent.bucket_name == bucket_name,
                )
            )
            now = utcnow()
            if intent is None:
                write_db.add(
                    PortalStorageSpaceCreationIntent(
                        account_id=account_id,
                        created_by_user_id=user_id,
                        bucket_name=bucket_name,
                        request=request,
                        steps={},
                        created_at=now,
                        updated_at=now,
                    )
                )
            else:
                intent.request = request
                intent.steps = {}
                intent.cleanup_error = None
                intent.updated_at = now

        run_replayable_db_unit(self.db, record_once)

    def _confirm_storage_space_creation_step(
        self,
        account_id: int,
        bucket_name: str,
        step: str,
        value: Any = True,
    ) -> None:
        def confirm_once(write_db) -> None:
            intent = write_db.scalar(
                select(PortalStorageSpaceCreationIntent).where(
                    PortalStorageSpaceCreationIntent.account_id == account_id,
                    PortalStorageSpaceCreationIntent.bucket_name == bucket_name,
                )
            )
            if intent is None:  # pragma: no cover - defensive consistency check
                raise PortalOperationError(
                    "Storage Space creation journal entry is missing during confirmation."
                )
            intent.steps = {**(intent.steps or {}), step: value}
            intent.updated_at = utcnow()

        run_replayable_db_unit(self.db, confirm_once)

    def _complete_storage_space_creation_intent(
        self,
        account_id: int,
        bucket_name: str,
    ) -> None:
        def complete_once(write_db) -> None:
            write_db.execute(
                delete(PortalStorageSpaceCreationIntent).where(
                    PortalStorageSpaceCreationIntent.account_id == account_id,
                    PortalStorageSpaceCreationIntent.bucket_name == bucket_name,
                )
            )

        run_replayable_db_unit(self.db, complete_once)

    def _mark_storage_space_creation_cleanup_error(
        self,
        account_id: int,
        bucket_name: str,
        message: str,
    ) -> None:
        def mark_once(write_db) -> None:
            intent = write_db.scalar(
                select(PortalStorageSpaceCreationIntent).where(
                    PortalStorageSpaceCreationIntent.account_id == account_id,
                    PortalStorageSpaceCreationIntent.bucket_name == bucket_name,
                )
            )
            if intent is None:  # pragma: no cover - defensive consistency check
                return
            intent.cleanup_error = message
            intent.updated_at = utcnow()

        run_replayable_db_unit(self.db, mark_once)

    def _cleanup_failed_storage_space_creation(
        self,
        user: User,
        access: "AccountAccess",
        account_id: int,
        bucket_name: str,
    ) -> None:
        try:
            self.delete_bucket(user, access, bucket_name, use_root=True)
        except Exception as cleanup_exc:
            if matches_s3_error(cleanup_exc, codes={"NoSuchBucket", "NoBucket"}):
                self._finish_storage_space_creation_journal(account_id, bucket_name)
                return
            logger.warning(
                "Unable to delete failed Portal Storage Space bucket %s: %s",
                bucket_name,
                cleanup_exc,
            )
            self._mark_storage_space_creation_cleanup_error(
                account_id,
                bucket_name,
                str(cleanup_exc),
            )
            return
        self._finish_storage_space_creation_journal(account_id, bucket_name)

    def _finish_storage_space_creation_journal(
        self,
        account_id: int,
        bucket_name: str,
    ) -> None:
        try:
            self._complete_storage_space_creation_intent(account_id, bucket_name)
        except Exception as journal_exc:  # pragma: no cover - defensive
            # The recovery path reconciles a stale journal entry on the next
            # creation attempt, so a journal write failure must not mask the
            # original creation error.
            logger.warning(
                "Unable to finalize the Storage Space creation journal for %s: %s",
                bucket_name,
                journal_exc,
            )

    def _probe_storage_space_bucket_exists(
        self,
        account: S3Account,
        bucket_name: str,
    ) -> bool:
        rgw_admin = self._runtime_read_for_account(account)
        tenant = rgw_tenant_or_default(account.rgw_tenant)
        try:
            info = rgw_admin.get_bucket_info(
                bucket_name,
                allow_not_found=True,
                uid=account.rgw_user_uid,
                **({"tenant": tenant} if tenant else {}),
            )
        except RGWAdminError as exc:
            raise PortalOperationError(
                f"Unable to establish whether Storage Space bucket '{bucket_name}' "
                f"still exists: {exc}"
            ) from exc
        return info is not None

    def _recover_pending_storage_space_creation_intents(
        self,
        user: User,
        access: "AccountAccess",
    ) -> None:
        intents = list(
            self.db.execute(
                select(PortalStorageSpaceCreationIntent)
                .where(PortalStorageSpaceCreationIntent.account_id == access.account.id)
                .order_by(PortalStorageSpaceCreationIntent.id)
            ).scalars()
        )
        for intent in intents:
            self._recover_storage_space_creation_intent(user, access, intent)

    def _recover_storage_space_creation_intent(
        self,
        user: User,
        access: "AccountAccess",
        intent: PortalStorageSpaceCreationIntent,
    ) -> None:
        account = access.account
        account_id = int(account.id)
        steps = dict(intent.steps or {})
        bucket_name = intent.bucket_name
        if steps.get("projection_confirmed") is True:
            # The space is fully materialised; only the stale journal entry remains.
            self._complete_storage_space_creation_intent(account_id, bucket_name)
            return
        metadata_id = steps.get("metadata_id")
        if metadata_id is not None:
            # A scoped SELECT rather than Session.get: the caller session may
            # still hold the expired pre-compensation instance of this row in
            # its identity map, and Session.get would mark it deleted and
            # block the isolated SQLite writer below.
            metadata = self.db.scalar(
                select(PortalStorageSpaceMetadata).where(
                    PortalStorageSpaceMetadata.id == int(metadata_id),
                    PortalStorageSpaceMetadata.account_id == account_id,
                    PortalStorageSpaceMetadata.bucket_name == bucket_name,
                )
            )
            if metadata is not None:
                # The bucket and metadata committed but the IAM projection
                # never confirmed: complete it instead of publishing an
                # incomplete space or destroying a working bucket.
                try:
                    self._sync_storage_space_access_projection(account, metadata)
                except Exception as exc:
                    raise PortalOperationError(
                        f"Unable to recover the interrupted Storage Space creation "
                        f"for '{bucket_name}': {exc}"
                    ) from exc
                self._complete_storage_space_creation_intent(account_id, bucket_name)
                return
            # The metadata row disappeared in the meantime; the confirmed
            # bucket below still needs removal.
        if steps.get("bucket_created") is not True:
            # Creation was never confirmed: the bucket may pre-date this
            # intent, so removing it requires operator verification.
            if self._probe_storage_space_bucket_exists(account, bucket_name):
                message = (
                    f"Creation of Storage Space bucket '{bucket_name}' was not "
                    "confirmed and the bucket exists. Verify its ownership, "
                    "remove it, then retry."
                )
                self._mark_storage_space_creation_cleanup_error(account_id, bucket_name, message)
                raise PortalOperationError(message)
            self._complete_storage_space_creation_intent(account_id, bucket_name)
            return
        # The bucket creation was confirmed but the space never published:
        # this account created it, so removal is safe.
        try:
            self.delete_bucket(user, access, bucket_name, use_root=True)
        except Exception as exc:
            if matches_s3_error(exc, codes={"NoSuchBucket", "NoBucket"}):
                self._complete_storage_space_creation_intent(account_id, bucket_name)
                return
            message = (
                f"Unable to remove the interrupted Storage Space bucket "
                f"'{bucket_name}': {exc}"
            )
            self._mark_storage_space_creation_cleanup_error(account_id, bucket_name, message)
            raise PortalOperationError(message) from exc
        self._complete_storage_space_creation_intent(account_id, bucket_name)

    def _validate_storage_space_creation_access(
        self,
        access: "AccountAccess",
        *,
        visibility: PortalStorageSpaceVisibility,
    ):
        portal_settings = self.get_effective_portal_settings(access.account)
        allow_private_create = portal_settings.allow_private_storage_space_create
        is_portal_user = access.portal_role == PortalAccountRole.PORTAL_USER.value
        is_portal_manager = access.portal_role == PortalAccountRole.PORTAL_MANAGER.value
        if not (is_portal_manager or (allow_private_create and is_portal_user)):
            raise PortalForbiddenError("Storage Space creation not allowed for this role.")
        if is_portal_user and visibility != "private":
            raise PortalForbiddenError("Portal users can only create private Storage Spaces.")
        if visibility == "private" and not allow_private_create:
            raise PortalForbiddenError(
                "Private Storage Space creation is disabled for this project."
            )
        return portal_settings

    def _storage_space_creation_target(
        self,
        user: User,
        access: "AccountAccess",
        *,
        name: str,
        naming_mode: PortalStorageSpaceNamingMode,
        portal_settings,
    ) -> tuple[str, str, bool]:
        existing = {
            space.internal_bucket_name or space.id
            for space in self.list_storage_spaces(
                user,
                access,
                include_archived=True,
            )
        }
        if naming_mode != "named_bucket":
            return self._unique_uuid_storage_space_bucket_name(existing), "portal_generic", True
        if not portal_settings.allow_portal_named_bucket_create:
            raise PortalForbiddenError(
                "Named bucket Storage Space creation is not allowed for this account."
            )
        return self._unique_storage_space_bucket_name(name, existing), "portal_named", False

    def import_storage_space(
        self,
        user: User,
        access: "AccountAccess",
        *,
        bucket_name: str,
        visibility: PortalStorageSpaceVisibility,
        share_scope: PortalStorageSpaceShareScope,
        account_member_role: Optional[PortalStorageSpaceAccountMemberRole],
        initial_shares: list[PortalStorageSpaceInitialShare],
        description: Optional[str] = None,
        project_key: Optional[str] = None,
        dataset_label: Optional[str] = None,
    ) -> PortalStorageSpaceCatalogEntry:
        cleaned_bucket_name = (bucket_name or "").strip()
        if not cleaned_bucket_name:
            raise PortalBadRequestError("Bucket name requis.")
        self._validate_storage_space_import_access(
            access,
            bucket_name=cleaned_bucket_name,
            visibility=visibility,
        )
        share_scope, account_member_role = self._validate_storage_space_sharing(
            visibility,
            share_scope,
            account_member_role,
        )
        validated_initial_shares = self._validate_initial_storage_space_shares(
            access,
            visibility=visibility,
            share_scope=share_scope,
            initial_shares=initial_shares,
        )
        self._require_storage_space_import_bucket(
            access.account,
            cleaned_bucket_name,
        )
        self._prepare_storage_space_import_identity(user, access)
        metadata = self._persist_storage_space_metadata(
            account_id=int(access.account.id),
            user_id=int(user.id),
            bucket_name=cleaned_bucket_name,
            display_name=cleaned_bucket_name,
            description=description,
            visibility=visibility,
            share_scope=share_scope,
            account_member_role=account_member_role,
            project_key=project_key,
            dataset_label=dataset_label,
            origin="imported",
            name_editable=False,
            initial_shares=validated_initial_shares,
        )
        try:
            self._sync_storage_space_access_projection(access.account, metadata)
        except Exception:
            self.db.rollback()
            self._remove_storage_space_metadata(int(metadata.id))
            raise
        storage_space = self.get_storage_space(user, access, cleaned_bucket_name)
        if storage_space is None:
            raise PortalOperationError("Imported Storage Space is not visible.")
        return storage_space

    def _validate_storage_space_import_access(
        self,
        access: "AccountAccess",
        *,
        bucket_name: str,
        visibility: PortalStorageSpaceVisibility,
    ) -> None:
        if access.portal_role != PortalAccountRole.PORTAL_MANAGER.value:
            raise PortalForbiddenError("Storage Space import not allowed for this role.")
        portal_settings = self.get_effective_portal_settings(access.account)
        if visibility == "private" and not portal_settings.allow_private_storage_space_create:
            raise PortalForbiddenError("Private Storage Space creation is disabled for this project.")
        if self._storage_space_metadata(access.account, bucket_name) is not None:
            raise PortalConflictError("Bucket is already registered as a Storage Space.")

    def _require_storage_space_import_bucket(
        self,
        account: S3Account,
        bucket_name: str,
    ) -> None:
        access_key, secret_key = self._account_credentials(account)
        buckets = s3_client.list_buckets(
            access_key=access_key,
            secret_key=secret_key,
            **self._s3_client_kwargs(account),
        )
        if bucket_name not in {bucket.get("name") for bucket in buckets}:
            raise PortalNotFoundError("Bucket not found for this account.")

    def _prepare_storage_space_import_identity(
        self,
        user: User,
        access: "AccountAccess",
    ) -> None:
        iam_service = self._get_iam_service(access.account)
        link, _, _ = self._ensure_portal_user(user, access.account, iam_service)
        self._sync_user_group_membership(
            iam_service,
            link.iam_username,
            access.portal_role,
            account=access.account,
        )
        self._ensure_active_key(link, iam_service)

    def update_storage_space(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
        update: PortalStorageSpaceUpdate,
    ) -> PortalStorageSpaceCatalogEntry:
        bucket_name = self._resolve_storage_space_bucket_name(user, access, space_id, include_archived=True)
        if not bucket_name:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        self._require_storage_space_manager(user, access, bucket_name, include_archived=True)
        metadata = self._storage_space_metadata(access.account, bucket_name)
        if metadata is None:
            raise PortalOperationError("Storage space metadata is missing.")
        metadata_id = int(metadata.id)
        previous_participant_user_ids: set[int] = set()
        projection_attempted = False
        try:
            if self._acquire_storage_space_write_transaction(metadata_id):
                metadata = self.db.get(
                    PortalStorageSpaceMetadata,
                    metadata_id,
                    populate_existing=True,
                )
                if metadata is None or metadata.bucket_name != bucket_name:
                    raise PortalNotFoundError("Storage space not found or not allowed.")
                self._require_storage_space_manager(
                    user,
                    access,
                    bucket_name,
                    include_archived=True,
                )
            previous_participant_user_ids = self._storage_space_participant_user_ids(metadata)
            self._apply_storage_space_update(
                metadata,
                bucket_name=bucket_name,
                update=update,
            )
            self.db.flush()
            projection_attempted = True
            self._sync_storage_space_access_projection(
                access.account,
                metadata,
                extra_user_ids=previous_participant_user_ids,
            )
            self.db.commit()
        except Exception as exc:
            rollback_error = rollback_safely(self.db)
            if rollback_error is not None:  # pragma: no cover - defensive database failure
                logger.error(
                    "Unable to roll back failed Storage Space update: %s",
                    rollback_error,
                )
            projection_rollback_failed = False
            if projection_attempted and rollback_error is None:
                projection_rollback_failed = self._restore_storage_space_access_projection(
                    access.account,
                    metadata,
                    extra_user_ids=previous_participant_user_ids,
                )
            if rollback_error is not None or projection_rollback_failed:
                raise PortalOperationError(
                    "Unable to update Storage Space. Local or remote rollback also failed."
                ) from exc
            raise
        storage_space = self.get_storage_space(user, access, bucket_name)
        if storage_space is None:
            raise PortalNotFoundError("Storage space not found after update.")
        return storage_space

    def _apply_storage_space_update(
        self,
        metadata: PortalStorageSpaceMetadata,
        *,
        bucket_name: str,
        update: PortalStorageSpaceUpdate,
    ) -> None:
        fields_set = update.model_fields_set
        if "name" in fields_set:
            name = update.name
            if name is None:
                raise PortalBadRequestError("Storage Space name cannot be null.")
            current_name = self._display_storage_space_name(bucket_name, metadata)
            if not metadata.name_editable and name != current_name:
                raise PortalForbiddenError("Storage Space name cannot be changed for this bucket.")
            if metadata.name_editable:
                metadata.display_name = name
        if "description" in fields_set:
            metadata.description = update.description
        self._apply_storage_space_sharing_update(
            metadata,
            update=update,
        )
        if "project_key" in fields_set:
            metadata.project_key = update.project_key
        if "dataset_label" in fields_set:
            metadata.dataset_label = update.dataset_label
        if "archived" in fields_set:
            metadata.archived_at = utcnow() if update.archived else None
        metadata.updated_at = utcnow()

    def _apply_storage_space_sharing_update(
        self,
        metadata: PortalStorageSpaceMetadata,
        *,
        update: PortalStorageSpaceUpdate,
    ) -> None:
        fields_set = update.model_fields_set
        if not fields_set.intersection({"share_scope", "account_member_role"}):
            return

        current_visibility = self._metadata_visibility(metadata)
        next_share_scope = (
            update.share_scope
            if "share_scope" in fields_set
            else self._metadata_share_scope(metadata)
        )
        if next_share_scope is None:
            raise PortalBadRequestError("Storage Space share scope cannot be null.")
        if "account_member_role" in fields_set:
            next_account_member_role = update.account_member_role
        elif "share_scope" in fields_set:
            next_account_member_role = None
        else:
            next_account_member_role = self._metadata_account_member_role(metadata)
        (
            metadata.share_scope,
            metadata.account_member_role,
        ) = self._validate_storage_space_sharing(
            current_visibility,
            next_share_scope,
            next_account_member_role,
        )

    def take_private_storage_space_ownership(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
    ) -> PortalStorageSpaceCatalogEntry:
        if access.portal_role != PortalAccountRole.PORTAL_MANAGER.value:
            raise PortalForbiddenError("Only project managers can take ownership of a private Storage Space.")
        bucket_name = self._resolve_storage_space_bucket_name(user, access, space_id, include_archived=True)
        if not bucket_name:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        metadata = self._storage_space_metadata(access.account, bucket_name)
        if metadata is None or self._metadata_visibility(metadata) != "private":
            raise PortalForbiddenError("Ownership applies only to private Storage Spaces.")
        metadata_id = int(metadata.id)
        try:
            if self._acquire_storage_space_write_transaction(metadata_id):
                metadata = self.db.get(
                    PortalStorageSpaceMetadata,
                    metadata_id,
                    populate_existing=True,
                )
                if metadata is None or metadata.bucket_name != bucket_name:
                    raise PortalNotFoundError("Storage space not found or not allowed.")
                if self._metadata_visibility(metadata) != "private":
                    raise PortalForbiddenError("Ownership applies only to private Storage Spaces.")
            previous_owner_id = metadata.owner_user_id
            if previous_owner_id == user.id:
                raise PortalForbiddenError("You already own this private Storage Space.")
            metadata.owner_user_id = user.id
            metadata.updated_at = utcnow()
            self.db.flush()
            affected_user_ids = {user.id}
            if previous_owner_id is not None:
                affected_user_ids.add(previous_owner_id)
            self._sync_storage_space_user_projections(access.account, affected_user_ids)
            self._sync_storage_space_bucket_policy(access.account, bucket_name, metadata)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        storage_space = self.get_storage_space(user, access, bucket_name)
        if storage_space is None:
            raise PortalNotFoundError("Storage space not found after ownership transfer.")
        return storage_space

    def _storage_space_deletion_usage(
        self,
        account: S3Account,
        bucket_name: str,
    ) -> tuple[bool, Optional[int], Optional[int]]:
        try:
            stats = self._admin_bucket_info(account, bucket_name)
        except RGWAdminError as exc:
            raise PortalOperationError(f"Unable to fetch Storage Space deletion stats: {exc}") from exc
        if stats is None:
            return False, None, None
        usage = stats.get("usage") if isinstance(stats, dict) else None
        # RGW returns an empty usage map for a new bucket with no objects.
        # Missing or incomplete statistics must still block deletion.
        if usage == {}:
            return True, 0, 0
        used_bytes, object_count = extract_usage_stats(usage)
        return True, used_bytes, object_count

    def _require_empty_storage_space_for_deletion(
        self,
        account: S3Account,
        bucket_name: str,
    ) -> tuple[bool, Optional[int], Optional[int]]:
        bucket_exists, used_bytes, object_count = self._storage_space_deletion_usage(
            account,
            bucket_name,
        )
        if bucket_exists and (used_bytes is None or object_count is None):
            raise PortalOperationError(
                "Storage Space usage statistics are unavailable. Retry before deleting the space."
            )
        if bucket_exists and (used_bytes != 0 or object_count != 0):
            raise PortalStorageSpaceNotEmpty(
                "Storage Space is not empty. Delete all current files and clean up its history before deleting it."
            )
        return bucket_exists, used_bytes, object_count

    def delete_storage_space(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
    ) -> dict[str, Any]:
        bucket_name = self._resolve_storage_space_bucket_name(user, access, space_id, include_archived=True)
        if not bucket_name:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        metadata = self._storage_space_metadata(access.account, bucket_name)
        if metadata is None:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        self._require_storage_space_full_content_access(
            user,
            access,
            bucket_name,
            include_archived=True,
        )
        bucket_exists, used_bytes, object_count = (
            self._require_empty_storage_space_for_deletion(
                access.account,
                bucket_name,
            )
        )

        snapshot = self._storage_space_deletion_snapshot(
            access.account,
            metadata,
            bucket_name,
        )

        try:
            bucket_already_absent = self._delete_storage_space_bucket(
                access,
                bucket_name,
                bucket_exists=bucket_exists,
            )
            self._delete_storage_space_external_iam_credentials(access.account, metadata)
            metadata_id = int(metadata.id)
            public_link_ids = [int(link.id) for link in snapshot.public_links]
            revoked_at = utcnow()

            def delete_state_once(write_db) -> None:
                scoped = self if write_db is self.db else type(self)(write_db)
                scoped._delete_storage_space_state(
                    metadata_id,
                    public_link_ids,
                    revoked_at=revoked_at,
                )

            run_replayable_db_unit(self.db, delete_state_once)
            self._sync_storage_space_user_projections(
                access.account,
                snapshot.participant_user_ids,
            )
        except Exception:
            self.db.rollback()
            raise

        return self._storage_space_deletion_result(
            bucket_name=bucket_name,
            snapshot=snapshot,
            used_bytes=used_bytes,
            object_count=object_count,
            bucket_already_absent=bucket_already_absent,
        )

    def _storage_space_deletion_snapshot(
        self,
        account: S3Account,
        metadata: PortalStorageSpaceMetadata,
        bucket_name: str,
    ) -> _StorageSpaceDeletionSnapshot:
        participant_user_ids = self._storage_space_participant_user_ids(metadata)
        external_access_count = self.db.scalar(
            select(func.count())
            .select_from(PortalExternalAccessCredential)
            .where(
                PortalExternalAccessCredential.account_id == account.id,
                PortalExternalAccessCredential.storage_space_metadata_id == metadata.id,
            )
        ) or 0
        public_links = self.db.scalars(
            select(DBPortalPublicLink).where(
                DBPortalPublicLink.account_id == account.id,
                DBPortalPublicLink.bucket_name == bucket_name,
                DBPortalPublicLink.revoked_at.is_(None),
            )
        ).all()
        return _StorageSpaceDeletionSnapshot(
            participant_user_ids=participant_user_ids,
            external_access_count=external_access_count,
            public_links=public_links,
            storage_space_name=self._display_storage_space_name(bucket_name, metadata),
            origin=metadata.origin,
        )

    @staticmethod
    def _storage_space_deletion_result(
        *,
        bucket_name: str,
        snapshot: _StorageSpaceDeletionSnapshot,
        used_bytes: int | None,
        object_count: int | None,
        bucket_already_absent: bool,
    ) -> dict[str, Any]:
        return {
            "storage_space_id": bucket_name,
            "storage_space_name": snapshot.storage_space_name,
            "origin": snapshot.origin,
            "used_bytes": used_bytes or 0,
            "object_count": object_count or 0,
            "participant_count": len(snapshot.participant_user_ids),
            "external_access_count": snapshot.external_access_count,
            "public_link_count": len(snapshot.public_links),
            "bucket_already_absent": bucket_already_absent,
        }

    def _delete_storage_space_bucket(
        self,
        access: "AccountAccess",
        bucket_name: str,
        *,
        bucket_exists: bool,
    ) -> bool:
        if not bucket_exists:
            return True
        try:
            return not self.delete_empty_bucket(access, bucket_name)
        except s3_deletion.BucketNotEmptyError as exc:
            raise PortalStorageSpaceNotEmpty(
                "Storage Space is not empty. Delete all current files and clean up its history before deleting it."
            ) from exc

    def _delete_storage_space_state(
        self,
        metadata_id: int,
        public_link_ids: list[int],
        *,
        revoked_at,
    ) -> None:
        if public_link_ids:
            self.db.execute(
                update(DBPortalPublicLink)
                .where(DBPortalPublicLink.id.in_(public_link_ids))
                .values(revoked_at=revoked_at)
            )
        metadata = self.db.get(PortalStorageSpaceMetadata, metadata_id)
        if metadata is not None:
            self.db.delete(metadata)
            self.db.flush()

    def _resolve_storage_space_bucket_name(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
        include_archived: bool = False,
    ) -> Optional[str]:
        summary = self._visible_storage_space_summary(
            user,
            access,
            space_id,
            include_archived=include_archived,
        )
        return summary.internal_bucket_name if summary and summary.internal_bucket_name else None
