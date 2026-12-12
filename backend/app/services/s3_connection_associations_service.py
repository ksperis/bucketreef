# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.db.s3_connection import UserS3Connection
from app.db.ui_group import UiGroup, UiGroupS3Connection
from app.db.user import User
from app.services.association_validation import ensure_association_ids_exist


def sync_connection_access(
    db: Session,
    *,
    owner_column: InstrumentedAttribute[int],
    owner_id: int,
    target_column: InstrumentedAttribute[int],
    manager_ids: list[int] | None,
    browser_ids: list[int] | None,
) -> None:
    """Replace only the supplied workspace axes of a shared-connection association."""
    if manager_ids is None and browser_ids is None:
        return
    model = owner_column.class_
    rows = {
        int(getattr(row, target_column.key)): row
        for row in db.scalars(select(model).where(owner_column == owner_id).with_for_update()).all()
    }
    manager = set(manager_ids) if manager_ids is not None else {
        target_id for target_id, row in rows.items() if row.manager_access
    }
    browser = set(browser_ids) if browser_ids is not None else {
        target_id for target_id, row in rows.items() if row.browser_access
    }
    for target_id in set(rows) - manager - browser:
        db.delete(rows[target_id])
    for target_id in sorted(manager | browser):
        row = rows.get(target_id)
        if row is None:
            row = model(**{owner_column.key: owner_id, target_column.key: target_id})
            db.add(row)
        row.manager_access = target_id in manager
        row.browser_access = target_id in browser


class S3ConnectionAssociationsService:
    """Validate and synchronize a shared connection's UI associations."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def validate_updates(
        self,
        *,
        group_ids: Optional[list[int]],
        user_ids: Optional[list[int]],
    ) -> tuple[Optional[list[int]], Optional[list[int]]]:
        return (
            self._validated_ids(group_ids, id_column=UiGroup.id, entity_label="UI groups"),
            self._validated_ids(user_ids, id_column=User.id, entity_label="UI users"),
        )

    def replace_links(
        self,
        connection_id: int,
        *,
        group_ids: Optional[list[int]],
        user_ids: Optional[list[int]],
        browser_group_ids: Optional[list[int]] = None,
        browser_user_ids: Optional[list[int]] = None,
    ) -> None:
        sync_connection_access(
            self.db,
            owner_column=UiGroupS3Connection.s3_connection_id,
            owner_id=connection_id,
            target_column=UiGroupS3Connection.group_id,
            manager_ids=group_ids,
            browser_ids=browser_group_ids,
        )
        sync_connection_access(
            self.db,
            owner_column=UserS3Connection.s3_connection_id,
            owner_id=connection_id,
            target_column=UserS3Connection.user_id,
            manager_ids=user_ids,
            browser_ids=browser_user_ids,
        )

    def _validated_ids(
        self,
        ids: Optional[list[int]],
        *,
        id_column: InstrumentedAttribute[int],
        entity_label: str,
    ) -> Optional[list[int]]:
        if ids is None:
            return None
        cleaned_ids = sorted({int(item_id) for item_id in ids})
        if not cleaned_ids:
            return []
        ensure_association_ids_exist(
            self.db,
            id_column,
            cleaned_ids,
            entity_label=entity_label,
        )
        return cleaned_ids
