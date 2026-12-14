# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Reconcile personal-access bookkeeping after explicit Manager operations."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_errors import ResourceConflictError
from app.db import KeyRotationIntent, ManagedPrivateAccess
from app.services.managed_private_access_query_service import ManagedPrivateAccessQueryService


def owner_label(row: ManagedPrivateAccess) -> str | None:
    owner = row.owner
    return (owner.full_name or owner.email) if owner else None


class ManagerPersonalAccessService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.queries = ManagedPrivateAccessQueryService(db)

    def prepare(self, source: tuple[str, int] | None, *, username: str | None = None,
                access_key: str | None = None) -> int | None:
        if source is None:
            return None
        row = (self.queries.managed_key(*source, access_key) if access_key is not None
               else self.queries.managed_iam_user(*source, username or ""))
        if row is None or (username is not None and row.iam_username != username):
            return None
        if row.state != "active" or row.key_state in {"revoking", "issuing"} or self.db.scalar(
            select(KeyRotationIntent.id).where(
                KeyRotationIntent.key_type == "managed_private_access",
                KeyRotationIntent.target_id == row.id,
            )
        ) is not None:
            raise ResourceConflictError("A personal-access lifecycle operation is in progress; retry when it completes")
        return int(row.id)

    def reconcile(self, record_id: int | None, *, username: str | None = None,
                  new_name: str | None = None, deleted_user: bool = False,
                  deleted_key: str | None = None, active: bool | None = None,
                  access_key: str | None = None) -> None:
        if record_id is None:
            return

        def persist(db: Session) -> None:
            row = db.get(ManagedPrivateAccess, record_id, with_for_update=True, populate_existing=True)
            if (row is None or (username is not None and row.iam_username != username)
                    or (access_key is not None and row.access_key_id != access_key)):
                return
            if new_name is not None:
                row.iam_username = new_name
                row.remote_principal_identifier = new_name
            if deleted_user:
                row.created_remote_principal = False
                row.iam_username = None
                row.iam_inline_policy_names = []
                row.iam_managed_policies = []
                row.iam_groups = []
            if deleted_user or (deleted_key is not None and row.access_key_id == deleted_key):
                row.created_access_key = False
                row.access_key_id = None
                row.key_state = "revoked"
                if row.connection is not None:
                    row.connection.is_active = False
                    row.connection.access_key_id = ""
                    row.connection.secret_access_key = ""
                    row.connection.remediation_required = True
                    row.connection.remediation_reason = "Personal access was deleted in Manager"
            elif active is not None and access_key is not None and row.connection is not None:
                reason = "Personal access key was disabled in Manager"
                if not active and not row.connection.remediation_required:
                    row.connection.remediation_required = True
                    row.connection.remediation_reason = reason
                elif active and row.connection.remediation_reason == reason:
                    row.connection.remediation_required = False
                    row.connection.remediation_reason = None

        run_replayable_db_unit(self.db, persist)
