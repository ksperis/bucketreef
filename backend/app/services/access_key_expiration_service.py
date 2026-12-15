# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.sensitive_data import sanitize_persisted_error
from app.db import ManagerAccessKeyMetadata, S3Account, S3User
from app.core.domain_enums import StorageProvider
from app.models.access_key_metadata import AccessKeyExpirationRunResult
from app.models.iam import AccessKey
from app.services.audit_service import AuditService
from app.services.rgw_iam import RGWIAMService
from app.services.personal_key_service import PersonalKeyService
from app.services.managed_private_access_query_service import ManagedPrivateAccessQueryService
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_access_key_service import S3UserAccessKeyService
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.s3_client_options import resolve_iam_client_options
from app.utils.time import utcnow


class PermanentExpirationError(RuntimeError):
    pass


class RetryableExpirationError(RuntimeError):
    """Expected operational failure that should be retried by the scheduler."""


class StaleExpirationAttempt(RuntimeError):
    """The selected metadata changed since the scheduler read it."""


@dataclass(frozen=True)
class _ExpirationRevision:
    row_id: int
    created_at: datetime
    updated_at: datetime

    def predicates(self) -> tuple:
        return (
            ManagerAccessKeyMetadata.id == self.row_id,
            ManagerAccessKeyMetadata.created_at == self.created_at,
            ManagerAccessKeyMetadata.updated_at == self.updated_at,
        )


class AccessKeyExpirationService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def run_due(self) -> AccessKeyExpirationRunResult:
        PersonalKeyService(self.db).retry_pending()
        now = utcnow()
        rows = self.db.execute(
            select(
                ManagerAccessKeyMetadata.id,
                ManagerAccessKeyMetadata.created_at,
                ManagerAccessKeyMetadata.updated_at,
            )
            .where(*self._due_predicates(now))
            .order_by(ManagerAccessKeyMetadata.expires_at.asc(), ManagerAccessKeyMetadata.id.asc())
            .limit(500)
        ).all()
        counts = {"processed": 0, "enforced": 0, "retried": 0, "blocked": 0, "missing": 0}
        self.db.rollback()
        for row_id, created_at, updated_at in rows:
            outcome = self._process(_ExpirationRevision(row_id, created_at, updated_at), now)
            if outcome is not None:
                counts["processed"] += 1
                counts[outcome] += 1
        return AccessKeyExpirationRunResult(status="ok", **counts)

    @staticmethod
    def _due_predicates(now: datetime) -> tuple:
        return (
            ManagerAccessKeyMetadata.expires_at <= now,
            or_(
                ManagerAccessKeyMetadata.expiration_state.is_(None),
                ManagerAccessKeyMetadata.expiration_state.in_(["scheduled", "retrying"]),
            ),
        )

    def _process(
        self,
        revision: _ExpirationRevision,
        due_at: datetime,
    ) -> str | None:
        attempt_at = utcnow()

        def mark_attempt(write_db: Session) -> bool:
            result = write_db.execute(
                update(ManagerAccessKeyMetadata)
                .where(*revision.predicates(), *self._due_predicates(due_at))
                .values(
                    expiration_last_attempt_at=attempt_at,
                    expiration_last_error=None,
                    updated_at=attempt_at,
                )
            )
            return result.rowcount == 1

        if not run_replayable_db_unit(self.db, mark_attempt):
            return None
        revision = replace(revision, updated_at=attempt_at)
        try:
            row = self.db.scalar(
                select(ManagerAccessKeyMetadata)
                .where(*revision.predicates())
                .execution_options(populate_existing=True)
            )
            if row is None:
                raise StaleExpirationAttempt
            if row.account_id is not None:
                return self._process_iam(revision, row)
            if row.s3_user_id is not None:
                return self._process_s3_user(revision, row)
            raise PermanentExpirationError("Access-key expiration has no valid resource scope")
        except StaleExpirationAttempt:
            self.db.rollback()
            return None
        except PermanentExpirationError as exc:
            return "blocked" if self._mark_failure(revision, exc, state="blocked") else None
        except Exception as exc:  # noqa: BLE001 - each due key must be retried independently
            return "retried" if self._mark_failure(revision, exc, state="retrying") else None

    def _require_current_attempt(self, revision: _ExpirationRevision) -> None:
        try:
            current = self.db.scalar(select(ManagerAccessKeyMetadata.id).where(*revision.predicates()))
        finally:
            self.db.rollback()
        if current is None:
            raise StaleExpirationAttempt

    def _process_iam(self, revision: _ExpirationRevision, row: ManagerAccessKeyMetadata) -> str | None:
        account_id = row.account_id
        account = self.db.get(S3Account, account_id)
        if account is None:
            return self._remove_missing(revision)
        principal_name = self._validated_iam_principal(row, account)
        if ManagedPrivateAccessQueryService(self.db).managed_iam_user("account", account_id, principal_name) is not None:
            raise PermanentExpirationError("BucketReef managed IAM access keys cannot be expired")
        context, iam = self._iam_service_for_account(account)
        access_key_id = row.access_key_id
        self.db.rollback()
        self._require_current_attempt(revision)
        if not self._ensure_iam_key_inactive(
            iam,
            principal_name=principal_name,
            access_key_id=access_key_id,
            before_update=lambda: self._require_current_attempt(revision),
        ):
            return self._remove_missing(revision)
        return self._mark_enforced(
            revision,
            entity_type="iam_user",
            entity_id=principal_name,
            execution_context=context,
        )

    def _validated_iam_principal(
        self,
        row: ManagerAccessKeyMetadata,
        account: S3Account,
    ) -> str:
        endpoint = account.storage_endpoint
        if endpoint is None or endpoint.provider != StorageProvider.CEPH.value:
            raise PermanentExpirationError("Individual access-key expiration is supported only for Ceph RGW accounts")
        if not row.principal_name:
            raise PermanentExpirationError("IAM principal is missing for the access-key expiration")
        return row.principal_name

    @staticmethod
    def _iam_service_for_account(account: S3Account) -> tuple[S3ExecutionContext, RGWIAMService]:
        context = S3ExecutionContext.from_account(
            account,
            access_key=account.rgw_access_key,
            secret_key=account.rgw_secret_key,
        )
        access_key, secret_key = context.effective_rgw_credentials()
        if not access_key or not secret_key:
            raise RetryableExpirationError(
                "RGW Account credentials are unavailable for expiration enforcement"
            )
        iam_endpoint, region, verify_tls = resolve_iam_client_options(context)
        iam = RGWIAMService(
            access_key,
            secret_key,
            endpoint=iam_endpoint,
            region=region,
            verify_tls=verify_tls,
        )
        return context, iam

    @staticmethod
    def _find_iam_access_key(
        iam: RGWIAMService,
        *,
        principal_name: str,
        access_key_id: str,
    ) -> AccessKey | None:
        return next(
            (
                key
                for key in iam.list_access_keys(principal_name)
                if key.access_key_id == access_key_id
            ),
            None,
        )

    @staticmethod
    def _iam_key_is_inactive(key: AccessKey) -> bool:
        return str(key.status or "Active").strip().lower() in {
            "inactive",
            "disabled",
            "suspended",
        }

    @classmethod
    def _ensure_iam_key_inactive(
        cls,
        iam: RGWIAMService,
        *,
        principal_name: str,
        access_key_id: str,
        before_update: Callable[[], None],
    ) -> bool:
        remote = cls._find_iam_access_key(
            iam,
            principal_name=principal_name,
            access_key_id=access_key_id,
        )
        if remote is None:
            return False
        if cls._iam_key_is_inactive(remote):
            return True

        before_update()
        iam.update_access_key_status(principal_name, access_key_id, "Inactive")
        remote = cls._find_iam_access_key(
            iam,
            principal_name=principal_name,
            access_key_id=access_key_id,
        )
        if remote is None:
            return False
        if not cls._iam_key_is_inactive(remote):
            raise RetryableExpirationError(
                "Provider did not confirm the IAM access key as inactive"
            )
        return True

    def _process_s3_user(self, revision: _ExpirationRevision, row: ManagerAccessKeyMetadata) -> str | None:
        s3_user_id = row.s3_user_id
        s3_user = self.db.get(S3User, s3_user_id)
        if s3_user is None:
            return self._remove_missing(revision)
        endpoint = s3_user.storage_endpoint
        if endpoint is None or endpoint.provider != StorageProvider.CEPH.value:
            raise PermanentExpirationError("Individual access-key expiration is supported only for Ceph RGW users")
        if row.access_key_id == s3_user.rgw_access_key:
            raise PermanentExpirationError("BucketReef interface access keys cannot be expired; rotate them instead")
        if ManagedPrivateAccessQueryService(self.db).managed_key("s3_user", s3_user_id, row.access_key_id) is not None:
            raise PermanentExpirationError("BucketReef managed personal access keys cannot be expired")
        admin = S3UserRgwContextService.admin_for_endpoint(endpoint)
        access_keys = S3UserAccessKeyService()
        access_key_id = row.access_key_id
        execution_context = S3ExecutionContext.from_s3_user(s3_user)
        self.db.expunge(s3_user)
        self.db.expunge(endpoint)
        self.db.rollback()
        self._require_current_attempt(revision)
        remote = access_keys.ensure_key_inactive(
            execution_context,
            admin,
            access_key_id,
            before_update=lambda: self._require_current_attempt(revision),
        )
        if remote is None:
            return self._remove_missing(revision)
        if remote.is_active:
            raise RetryableExpirationError(
                "Provider did not confirm the RGW access key as inactive"
            )
        return self._mark_enforced(
            revision,
            entity_type="s3_user",
            entity_id=str(s3_user_id),
            execution_context=execution_context,
        )

    def _mark_enforced(
        self,
        revision: _ExpirationRevision,
        *,
        entity_type: str,
        entity_id: str,
        execution_context: S3ExecutionContext,
    ) -> str | None:
        enforced_at = utcnow()

        def persist(write_db: Session) -> str | None:
            return write_db.scalar(
                update(ManagerAccessKeyMetadata)
                .where(*revision.predicates())
                .values(
                    expiration_state="enforced",
                    expiration_enforced_at=enforced_at,
                    expiration_last_error=None,
                )
                .returning(ManagerAccessKeyMetadata.access_key_id)
            )

        access_key_id = run_replayable_db_unit(self.db, persist)
        if access_key_id is None:
            return None
        AuditService(self.db).record_action(
            user=None,
            scope="manager",
            action="enforce_access_key_expiration",
            entity_type=entity_type,
            entity_id=entity_id,
            execution_context=execution_context,
            metadata={"access_key_id": access_key_id, "workflow": "scheduler"},
            user_email="scheduler@bucketreef.internal",
            user_role="system",
        )
        return "enforced"

    def _mark_failure(
        self,
        revision: _ExpirationRevision,
        exc: Exception,
        *,
        state: Literal["retrying", "blocked"],
    ) -> bool:
        self.db.rollback()
        attempted_at = utcnow()
        persisted_error = sanitize_persisted_error(exc)

        def persist(write_db: Session) -> bool:
            result = write_db.execute(
                update(ManagerAccessKeyMetadata)
                .where(*revision.predicates())
                .values(
                    expiration_state=state,
                    expiration_last_attempt_at=attempted_at,
                    expiration_last_error=persisted_error,
                )
            )
            return result.rowcount == 1

        return run_replayable_db_unit(self.db, persist)

    def _remove_missing(self, revision: _ExpirationRevision) -> str | None:
        def persist(write_db: Session) -> bool:
            result = write_db.execute(delete(ManagerAccessKeyMetadata).where(*revision.predicates()))
            return result.rowcount == 1

        return "missing" if run_replayable_db_unit(self.db, persist) else None
