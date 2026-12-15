# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Read managed private-access ownership and active provisioning state."""
from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.domain_enums import MANAGED_PRIVATE_ACCESS_ACTIVE_STATES
from app.db import ManagedPrivateAccess
from app.models.iam import AccessKey
from app.models.s3_user import S3UserAccessKey


def owner_label(row: ManagedPrivateAccess) -> str | None:
    owner = row.owner
    return (owner.full_name or owner.email) if owner else None


class ManagedPrivateAccessQueryService:
    """Centralize read-only queries used to protect managed private resources."""

    def __init__(self, db: Session) -> None:
        self.db = db

    @staticmethod
    def _active_source_statement(source_kind: str, source_id: int):
        return select(ManagedPrivateAccess).where(
            ManagedPrivateAccess.source_context_type == source_kind,
            ManagedPrivateAccess.source_context_id == source_id,
            ManagedPrivateAccess.state.in_(MANAGED_PRIVATE_ACCESS_ACTIVE_STATES),
        )

    def managed_iam_user(
        self,
        source_kind: str,
        source_id: int,
        username: str,
    ) -> ManagedPrivateAccess | None:
        return self.db.scalar(
            self._active_source_statement(source_kind, source_id)
            .where(ManagedPrivateAccess.iam_username == username)
            .limit(1)
        )

    def managed_iam_users(
        self, source_kind: str, source_id: int, usernames: set[str],
    ) -> dict[str, ManagedPrivateAccess]:
        if not usernames:
            return {}
        rows = self.db.scalars(
            self._active_source_statement(source_kind, source_id)
            .where(ManagedPrivateAccess.iam_username.in_(usernames))
            .options(joinedload(ManagedPrivateAccess.owner))
            .order_by(ManagedPrivateAccess.id)
        )
        result = {}
        for row in rows:
            result.setdefault(row.iam_username, row)
        return result

    def managed_key(
        self,
        source_kind: str,
        source_id: int,
        access_key_id: str,
    ) -> ManagedPrivateAccess | None:
        return self.db.scalar(
            self._active_source_statement(source_kind, source_id)
            .where(ManagedPrivateAccess.access_key_id == access_key_id)
            .limit(1)
        )

    def annotate_managed_keys(
        self,
        keys: Sequence[AccessKey | S3UserAccessKey],
        source_kind: str,
        source_id: int,
        *,
        iam_username: str | None = None,
    ) -> None:
        """Project active key ownership within the selected resource and IAM principal."""
        key_ids = {key.access_key_id for key in keys if key.access_key_id}
        if not key_ids:
            return
        statement = self._active_source_statement(source_kind, source_id).where(
            ManagedPrivateAccess.access_key_id.in_(key_ids),
        )
        if iam_username is not None:
            statement = statement.where(ManagedPrivateAccess.iam_username == iam_username)
        managed = {row.access_key_id: row for row in self.db.scalars(statement)}
        for key in keys:
            provisioning = managed.get(key.access_key_id)
            if provisioning is not None:
                key.is_private_access_managed = True
                key.managed_connection_id = provisioning.s3_connection_id
                key.management_source = "private_connection" if source_kind == "connection" else "private_access"
                key.management_owner = owner_label(provisioning)

    def has_active_source(self, source_kind: str, source_id: int) -> bool:
        return self.db.scalar(
            self._active_source_statement(source_kind, source_id)
            .with_only_columns(ManagedPrivateAccess.id)
            .limit(1)
        ) is not None

    def active_for_source(
        self,
        owner_user_id: int,
        source_kind: str,
        source_id: int,
    ) -> ManagedPrivateAccess | None:
        return self.db.scalar(
            self._active_source_statement(source_kind, source_id)
            .where(ManagedPrivateAccess.owner_user_id == owner_user_id)
            .limit(1)
        )
