# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Iterable, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_errors import CompensationFailureError
from app.db import ManagerAccessKeyMetadata, S3Account, S3User
from app.core.domain_enums import StorageProvider
from app.models.feature_policy import FeaturePolicy, ManagerFeaturePolicies, resolve_feature_policy
from app.services.feature_policy_service import resource_feature_override
from app.models.access_key_metadata import AccessKeyMetadata, AccessKeyMetadataInput
from app.models.iam import AccessKey
from app.models.s3_user import S3UserAccessKey, S3UserGeneratedKey
from app.services.app_settings_service import load_app_settings_for_db
from app.services.s3_execution_context import S3ExecutionContext
from app.utils.time import utcnow


AccessKeyWithMetadata = AccessKey | S3UserAccessKey | S3UserGeneratedKey


@dataclass(frozen=True)
class AccessKeyMetadataAvailability:
    metadata: bool = False
    expiration: bool = False


class AccessKeyMetadataService:
    def __init__(self, db: Session):
        self.db = db

    def availability_for_context(
        self,
        context: S3ExecutionContext,
        *,
        policies: ManagerFeaturePolicies | None = None,
    ) -> AccessKeyMetadataAvailability:
        if policies is None:
            policies = load_app_settings_for_db(self.db).manager.feature_policies
        metadata_possible = policies.access_key_metadata != FeaturePolicy.DISABLED
        expiration_possible = (
            policies.access_key_expiration != FeaturePolicy.DISABLED
            and get_settings().scheduled_jobs_enabled
            and context.storage_endpoint is not None
            and context.storage_endpoint.provider == StorageProvider.CEPH.value
        )
        if not metadata_possible and not expiration_possible:
            return AccessKeyMetadataAvailability()
        if context.context_kind == "account" and context.id is not None:
            resource = self.db.get(S3Account, context.id)
        elif context.context_kind == "s3_user" and context.s3_user_id is not None:
            resource = self.db.get(S3User, context.s3_user_id)
        else:
            return AccessKeyMetadataAvailability()
        if resource is None:
            return AccessKeyMetadataAvailability()
        if isinstance(resource, S3User) and expiration_possible:
            expiration_possible = resolve_feature_policy(
                policies.ceph_s3_user_keys,
                resource_feature_override(resource, "ceph_s3_user_keys"),
            ).enabled
        return AccessKeyMetadataAvailability(
            metadata=metadata_possible and resolve_feature_policy(
                policies.access_key_metadata,
                resource_feature_override(resource, "access_key_metadata"),
            ).enabled,
            expiration=expiration_possible and resolve_feature_policy(
                policies.access_key_expiration,
                resource_feature_override(resource, "access_key_expiration"),
            ).enabled,
        )

    @staticmethod
    def metadata_requested(payload: AccessKeyMetadataInput) -> bool:
        return bool({"name", "notes"} & payload.model_fields_set)

    @staticmethod
    def expiration_requested(payload: AccessKeyMetadataInput) -> bool:
        return "expires_at" in payload.model_fields_set

    def validate_payload(self, context: S3ExecutionContext, payload: AccessKeyMetadataInput) -> None:
        metadata_requested = self.metadata_requested(payload)
        expiration_requested = self.expiration_requested(payload)
        if not metadata_requested and not expiration_requested:
            return
        availability = self.availability_for_context(context)
        if metadata_requested and not availability.metadata:
            raise PermissionError("Access-key names and notes are not enabled for this Manager context")
        if expiration_requested:
            if not availability.expiration:
                raise PermissionError("Access-key expiration is not enabled for this Manager context")
            if payload.expires_at is not None and payload.expires_at <= utcnow():
                raise ValueError("Access-key expiration must be in the future")

    @staticmethod
    def _metadata_values(
        row: ManagerAccessKeyMetadata, *, include_labels: bool = True,
    ) -> dict[str, object]:
        values = {
            "expires_at": row.expires_at,
            "expiration_state": row.expiration_state,
            "expiration_enforced_at": row.expiration_enforced_at,
            "expiration_last_attempt_at": row.expiration_last_attempt_at,
            "expiration_last_error": row.expiration_last_error,
        }
        if include_labels:
            values.update(name=row.name, notes=row.notes)
        return values

    @staticmethod
    def to_api(row: ManagerAccessKeyMetadata | None) -> AccessKeyMetadata:
        if row is None:
            return AccessKeyMetadata()
        return AccessKeyMetadata(**AccessKeyMetadataService._metadata_values(row))

    @staticmethod
    def _iam_predicates(account_id: int, principal_name: str):
        return (
            ManagerAccessKeyMetadata.account_id == account_id,
            ManagerAccessKeyMetadata.principal_name == principal_name,
        )

    @staticmethod
    def _s3_user_predicates(s3_user_id: int):
        return (
            ManagerAccessKeyMetadata.s3_user_id == s3_user_id,
        )

    def _iam_row(
        self,
        account_id: int,
        principal_name: str,
        access_key_id: str,
        *,
        db: Session | None = None,
    ) -> ManagerAccessKeyMetadata | None:
        active_db = db or self.db
        return active_db.scalar(
            select(ManagerAccessKeyMetadata).where(
                *self._iam_predicates(account_id, principal_name),
                ManagerAccessKeyMetadata.access_key_id == access_key_id,
            )
        )

    def _s3_user_row(
        self,
        s3_user_id: int,
        access_key_id: str,
        *,
        db: Session | None = None,
    ) -> ManagerAccessKeyMetadata | None:
        active_db = db or self.db
        return active_db.scalar(
            select(ManagerAccessKeyMetadata).where(
                *self._s3_user_predicates(s3_user_id),
                ManagerAccessKeyMetadata.access_key_id == access_key_id,
            )
        )

    def iam_metadata(self, account_id: int, principal_name: str) -> dict[str, ManagerAccessKeyMetadata]:
        rows = self.db.scalars(
            select(ManagerAccessKeyMetadata).where(
                *self._iam_predicates(account_id, principal_name)
            )
        ).all()
        return {row.access_key_id: row for row in rows}

    def s3_user_metadata(self, s3_user_id: int) -> dict[str, ManagerAccessKeyMetadata]:
        rows = self.db.scalars(
            select(ManagerAccessKeyMetadata).where(
                *self._s3_user_predicates(s3_user_id)
            )
        ).all()
        return {row.access_key_id: row for row in rows}

    def set_iam_metadata(
        self,
        account_id: int,
        principal_name: str,
        access_key_id: str,
        payload: AccessKeyMetadataInput,
    ) -> ManagerAccessKeyMetadata | None:
        return self._set(
            lambda write_db: self._iam_row(
                account_id,
                principal_name,
                access_key_id,
                db=write_db,
            ),
            payload,
            account_id=account_id,
            principal_name=principal_name,
            access_key_id=access_key_id,
        )

    def set_s3_user_metadata(
        self,
        s3_user_id: int,
        access_key_id: str,
        payload: AccessKeyMetadataInput,
    ) -> ManagerAccessKeyMetadata | None:
        return self._set(
            lambda write_db: self._s3_user_row(s3_user_id, access_key_id, db=write_db),
            payload,
            s3_user_id=s3_user_id,
            access_key_id=access_key_id,
        )

    def _set(
        self,
        load_row: Callable[[Session], Optional[ManagerAccessKeyMetadata]],
        payload: AccessKeyMetadataInput,
        **identity: object,
    ) -> ManagerAccessKeyMetadata | None:
        def persist_once(write_db: Session) -> ManagerAccessKeyMetadata | None:
            row = load_row(write_db)
            if row is None:
                if not self._payload_creates_metadata(payload):
                    return None
                row = ManagerAccessKeyMetadata(**identity)
                write_db.add(row)
            self._apply_metadata_patch(row, payload)
            if self._metadata_row_is_empty(row):
                write_db.delete(row)
                return None
            write_db.flush()
            return row

        return run_replayable_db_unit(self.db, persist_once)

    @staticmethod
    def _payload_creates_metadata(payload: AccessKeyMetadataInput) -> bool:
        fields = payload.model_fields_set
        return bool(
            ("name" in fields and payload.name is not None)
            or ("notes" in fields and payload.notes is not None)
            or ("expires_at" in fields and payload.expires_at is not None)
        )

    @staticmethod
    def _apply_metadata_patch(
        row: ManagerAccessKeyMetadata,
        payload: AccessKeyMetadataInput,
    ) -> None:
        fields = payload.model_fields_set
        if "name" in fields:
            row.name = payload.name
        if "notes" in fields:
            row.notes = payload.notes
        if "expires_at" in fields:
            row.expires_at = payload.expires_at
            row.expiration_state = "scheduled" if payload.expires_at is not None else None
            row.expiration_enforced_at = None
            row.expiration_last_attempt_at = None
            row.expiration_last_error = None

    @staticmethod
    def _metadata_row_is_empty(row: ManagerAccessKeyMetadata) -> bool:
        return row.name is None and row.notes is None and row.expires_at is None

    def _delete_metadata(self, *predicates) -> None:
        def delete_once(write_db: Session) -> None:
            write_db.execute(delete(ManagerAccessKeyMetadata).where(*predicates))

        run_replayable_db_unit(self.db, delete_once)

    def delete_iam_metadata(self, account_id: int, principal_name: str, access_key_id: str) -> None:
        self._delete_metadata(
            *self._iam_predicates(account_id, principal_name),
            ManagerAccessKeyMetadata.access_key_id == access_key_id,
        )

    def delete_iam_principal_metadata(self, account_id: int, principal_name: str) -> None:
        self._delete_metadata(*self._iam_predicates(account_id, principal_name))

    def rename_iam_principal_metadata(self, account_id: int, principal_name: str, new_principal_name: str) -> None:
        def rename_once(write_db: Session) -> None:
            write_db.execute(
                update(ManagerAccessKeyMetadata)
                .where(
                    *self._iam_predicates(account_id, principal_name),
                )
                .values(principal_name=new_principal_name)
            )

        run_replayable_db_unit(self.db, rename_once)

    def delete_s3_user_metadata(self, s3_user_id: int, access_key_id: str) -> None:
        self._delete_metadata(
            *self._s3_user_predicates(s3_user_id),
            ManagerAccessKeyMetadata.access_key_id == access_key_id,
        )

    def expiration_due(
        self,
        *,
        access_key_id: str,
        account_id: int | None = None,
        principal_name: str | None = None,
        s3_user_id: int | None = None,
    ) -> bool:
        if account_id is not None and principal_name is not None:
            row = self._iam_row(account_id, principal_name, access_key_id)
        elif s3_user_id is not None:
            row = self._s3_user_row(s3_user_id, access_key_id)
        else:
            return False
        return bool(row and row.expires_at is not None and row.expires_at <= utcnow())

    @staticmethod
    def apply_metadata(
        keys: Iterable[AccessKeyWithMetadata],
        metadata: dict[str, ManagerAccessKeyMetadata],
        *,
        include_labels: bool = True,
    ) -> None:
        for key in keys:
            row = metadata.get(key.access_key_id)
            if row is not None:
                for field, value in AccessKeyMetadataService._metadata_values(
                    row, include_labels=include_labels,
                ).items():
                    setattr(key, field, value)


def persist_created_key_metadata(
    key: AccessKeyWithMetadata,
    *,
    persist: Callable[[str], ManagerAccessKeyMetadata | None],
    cleanup: Callable[[str], None],
) -> None:
    """Compensate remote key creation when its local metadata cannot be saved."""
    try:
        row = persist(key.access_key_id)
    except Exception:
        try:
            cleanup(key.access_key_id)
        except Exception as cleanup_exc:
            raise CompensationFailureError(
                "Unable to persist access-key metadata and remote key cleanup failed"
            ) from cleanup_exc
        raise
    if row is not None:
        AccessKeyMetadataService.apply_metadata([key], {key.access_key_id: row})
