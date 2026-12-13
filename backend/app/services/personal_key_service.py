# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Retire only the managed key when a native identity loses its last consumer."""
from __future__ import annotations

import logging
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.db_transactions import run_replayable_db_unit
from app.db import KeyRotationIntent, ManagedPrivateAccess, S3Account, S3Connection, S3User, User
from app.models.iam import AccessKey
from app.models.managed_private_access import ManagedIAMPrivateAccessRequest, ManagedRGWUserPrivateAccessRequest
from app.models.s3_user import S3UserGeneratedKey
from app.services.effective_access_loader import EffectiveAccessLoader
from app.services.managed_private_access_audit_service import ManagedPrivateAccessAuditService
from app.services.managed_private_access_errors import ManagedPrivateAccessConflict, ManagedPrivateAccessError
from app.services.managed_private_access_iam_service import ManagedPrivateAccessIAMService
from app.services.managed_resource_naming import managed_private_iam_username
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_access_key_service import S3UserAccessKeyService
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.utils.rgw_identifiers import rgw_tenant_or_default
from app.utils.rgw_payloads import rgw_qualified_uid
from app.utils.time import utcnow


NATIVE_MODE = {"account": "personal_iam", "s3_user": "personal_key"}
logger = logging.getLogger(__name__)


def _linked(db: Session, records: list[ManagedPrivateAccess]) -> set[int]:
    if not records:
        return set()
    owners = {row.owner_user_id for row in records}
    users = list(db.scalars(select(User).where(User.id.in_(owners))))
    grants = EffectiveAccessLoader(db).persisted_browser_grants(users)
    linked = set()
    for row in records:
        resource = row.source_context_type, row.source_context_id
        if (row.connection and row.connection.access_manager) or any(
            grant.mode == NATIVE_MODE[row.source_context_type]
            for grant in grants[row.owner_user_id].get(resource, ())
        ):
            linked.add(row.id)
    return linked


def capture_personal_keys(
    db: Session, *, owner_ids: Iterable[int] | None = None, resource: tuple[str, int] | None = None,
) -> set[int]:
    """Lock the affected slots before editing links. Never sweep previously detached keys."""
    # Include in-flight issuance in the lock order. Its own activation must
    # see a concurrent withdrawal even when it did not yet have a key ID.
    stmt = select(ManagedPrivateAccess).where(
        ManagedPrivateAccess.state.in_(("active", "provisioning")),
        ManagedPrivateAccess.source_context_type.in_(tuple(NATIVE_MODE)),
    )
    if owner_ids is not None:
        stmt = stmt.where(ManagedPrivateAccess.owner_user_id.in_(owner_ids))
    if resource is not None:
        stmt = stmt.where(
            ManagedPrivateAccess.source_context_type == resource[0],
            ManagedPrivateAccess.source_context_id == resource[1],
        )
    rows = db.scalars(
        stmt.order_by(ManagedPrivateAccess.id).with_for_update()
        .options(selectinload(ManagedPrivateAccess.connection).load_only(S3Connection.access_manager))
        .execution_options(populate_existing=True)
    )
    return _linked(db, [row for row in rows if row.created_access_key and row.key_state is None])


def stage_personal_key_revocations(db: Session, before: set[int]) -> list[int]:
    """Write a durable intent in the same transaction as the final withdrawal."""
    if not before:
        return []
    db.flush()
    rows = list(db.scalars(
        select(ManagedPrivateAccess).where(
            ManagedPrivateAccess.id.in_(before),
            ManagedPrivateAccess.state == "active",
            ManagedPrivateAccess.created_access_key.is_(True),
            ManagedPrivateAccess.key_state.is_(None),
        ).order_by(ManagedPrivateAccess.id).with_for_update().options(
            selectinload(ManagedPrivateAccess.connection).defer(S3Connection.secret_access_key)
        )
    ))
    remaining = _linked(db, rows)
    pending = []
    for row in rows:
        if row.id in remaining:
            continue
        if db.scalar(select(KeyRotationIntent.id).where(
            KeyRotationIntent.key_type == "managed_private_access", KeyRotationIntent.target_id == row.id,
        )) is not None:
            raise ManagedPrivateAccessConflict("Complete the key rotation before withdrawing the last access")
        connection = row.connection
        if (not connection or not connection.server_managed or connection.is_shared
                or connection.created_by_user_id != row.owner_user_id
                or not row.access_key_id or connection.access_key_id != row.access_key_id):
            raise ManagedPrivateAccessConflict("Cannot verify personal key ownership")
        row.key_state = "revoking"
        connection.is_active = False
        connection.secret_access_key = ""
        pending.append(row.id)
    return pending


class PersonalKeyService:
    def __init__(self, db: Session, iam: ManagedPrivateAccessIAMService | None = None) -> None:
        self.db = db
        self.iam = iam or ManagedPrivateAccessIAMService(db)
        self.audit = ManagedPrivateAccessAuditService(db)

    def _remote_key(
        self, row: ManagedPrivateAccess, *, retire: str | None = None,
    ) -> AccessKey | S3UserGeneratedKey | None:
        """Resolve the persisted source, then release the DB snapshot before any RGW call."""
        kind, source_id = row.source_context_type, row.source_context_id
        source = self.db.get(S3Account if kind == "account" else S3User, source_id)
        connection = row.connection
        if (not source or not connection or not connection.server_managed or connection.is_shared
                or connection.created_by_user_id != row.owner_user_id
                or source.storage_endpoint_id != connection.storage_endpoint_id):
            raise ManagedPrivateAccessConflict("The managed key source has changed")
        if kind == "account":
            name = managed_private_iam_username(row.owner_user_id, kind, source_id)
            if (not row.created_remote_principal or row.remote_principal_type != "iam_user"
                    or row.iam_username != name or row.remote_principal_identifier != name
                    or source.rgw_account_id != connection.rgw_account_id):
                raise ManagedPrivateAccessConflict("Cannot verify the managed IAM principal")
            iam = self.iam.for_cleanup_source(row)
            self.db.rollback()
            if retire:
                iam.delete_access_key(name, retire)
                return None
            return iam.create_access_key(name)

        if (kind != "s3_user" or row.remote_principal_type != "rgw_user"
                or row.remote_principal_identifier != rgw_qualified_uid(
                    source.rgw_user_uid, rgw_tenant_or_default(source.rgw_tenant),
                )):
            raise ManagedPrivateAccessConflict("Cannot verify the managed RGW user")
        context = S3ExecutionContext.from_s3_user(source)
        rgw = S3UserRgwContextService(self.db)
        admin = rgw.admin_for_context(context)
        self.db.rollback()
        rgw.verified_user_tenant(context, admin)
        keys = S3UserAccessKeyService()
        existing = {key.access_key_id for key in keys.list_keys(context, admin)}
        if retire:
            if retire in existing:
                keys.delete_key(context, admin, retire)
            return None
        key = keys.create_key(context, admin)
        if key.access_key_id in existing or key.access_key_id == context.access_key:
            raise ManagedPrivateAccessError("RGW did not return a new personal key")
        return key

    def retry_pending(self) -> None:
        ids = self.db.scalars(select(ManagedPrivateAccess.id).where(
            ManagedPrivateAccess.state == "active", ManagedPrivateAccess.key_state == "revoking",
        ).order_by(ManagedPrivateAccess.updated_at, ManagedPrivateAccess.id).limit(100)).all()
        self.finish(ids)

    def finish(self, ids: Iterable[int]) -> None:
        """Never compensate a committed withdrawal by restoring access on remote failure."""
        for record_id in ids:
            self._retire_one(record_id)

    def _retire_one(self, record_id: int) -> None:
        row = self.db.get(ManagedPrivateAccess, record_id, populate_existing=True)
        if not row or row.state != "active" or row.key_state != "revoking":
            return
        old_key = row.access_key_id
        try:
            if not row.created_access_key or not old_key or not row.connection or row.connection.access_key_id != old_key:
                raise ManagedPrivateAccessConflict("Cannot verify personal key")
            self._remote_key(row, retire=old_key)
            revoked = True
        except Exception as exc:
            self.db.rollback()
            logger.warning("Personal key revocation pending for managed access %s (%s)", record_id, type(exc).__name__)
            revoked = False

        def checkpoint(db: Session) -> bool:
            current = db.get(ManagedPrivateAccess, record_id, with_for_update=True, populate_existing=True)
            if (not current or current.state != "active" or current.key_state != "revoking"
                    or current.access_key_id != old_key):
                return False
            # Move failed attempts behind other pending keys in the retry queue.
            current.updated_at = utcnow()
            if revoked:
                current.key_state = "revoked"
                current.created_access_key = False
                current.access_key_id = None
                current.connection.access_key_id = ""
            return True

        if run_replayable_db_unit(self.db, checkpoint):
            self.db.refresh(row)
            self.audit.record(
                None, row, "managed_private_access.key.revoke",
                status="success" if revoked else "failure",
                message=None if revoked else "Remote key revocation pending",
            )

    def reissue(
        self, existing: ManagedPrivateAccess, *,
        self_service: ManagedIAMPrivateAccessRequest | ManagedRGWUserPrivateAccessRequest | None = None,
    ) -> None:
        """Issue only a new key, without replaying principal or policy creation."""
        record_id = existing.id
        if existing.key_state == "revoking":
            self.finish([record_id])

        def claim(db: Session) -> bool:
            row = db.get(ManagedPrivateAccess, record_id, with_for_update=True, populate_existing=True)
            if not row or row.state != "active" or not row.connection or row.connection.remediation_required:
                raise ManagedPrivateAccessConflict("Managed personal access unavailable")
            if row.key_state is None:
                return False
            if row.key_state != "revoked" or row.created_access_key or row.access_key_id:
                raise ManagedPrivateAccessConflict("Personal key operation is still pending")
            if self_service is None and not _linked(db, [row]):
                raise ManagedPrivateAccessConflict("Personal access was withdrawn")
            row.key_state = "issuing"
            return True

        if not run_replayable_db_unit(self.db, claim):
            return
        row = self.db.get(ManagedPrivateAccess, record_id, populate_existing=True)
        key = None
        try:
            key = self._remote_key(row)
            if not key or not key.access_key_id or not key.secret_access_key:
                raise ManagedPrivateAccessError("Incomplete managed key")

            def activate(db: Session) -> None:
                current = db.get(ManagedPrivateAccess, record_id, with_for_update=True, populate_existing=True)
                if current.state != "active" or current.key_state != "issuing":
                    raise ManagedPrivateAccessConflict("Managed access changed during key issuance")
                if self_service is None and not _linked(db, [current]):
                    raise ManagedPrivateAccessConflict("Personal access was withdrawn during key issuance")
                connection = current.connection
                if self_service is not None:
                    current.browser_self_service = connection.access_browser = self_service.access_browser
                    connection.access_manager = self_service.access_manager
                current.access_key_id = connection.access_key_id = key.access_key_id
                connection.secret_access_key = key.secret_access_key
                current.created_access_key = connection.is_active = True
                current.key_state = None
                current.updated_at = utcnow()

            run_replayable_db_unit(self.db, activate)
        except Exception as exc:
            self.db.rollback()
            # A failed local activation still owns the returned remote key. Use
            # the same durable retirement path, never full principal cleanup.
            def compensate(db: Session) -> None:
                current = db.get(ManagedPrivateAccess, record_id, with_for_update=True, populate_existing=True)
                if current and current.key_state == "issuing":
                    if key and key.access_key_id:
                        current.access_key_id = current.connection.access_key_id = key.access_key_id
                        current.created_access_key = True
                        current.key_state = "revoking"
                    else:
                        current.key_state = "revoked"

            run_replayable_db_unit(self.db, compensate)
            self.finish([record_id])
            self.audit.record(row.owner, row, "managed_private_access.key.reissue", status="failure")
            raise ManagedPrivateAccessConflict("Unable to issue a fresh personal key") from exc
        self.db.refresh(row)
        self.audit.record(row.owner, row, "managed_private_access.key.reissue")
        if self_service is not None:
            self.audit.record(row.owner, row, "managed_private_access.self_service.grant")
