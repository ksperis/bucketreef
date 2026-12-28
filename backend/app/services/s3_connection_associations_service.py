# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.db.s3_connection import UserS3Connection
from app.db.ui_group import UiGroup, UiGroupS3Connection
from app.db.user import User
from app.models.s3_connection_admin import S3ConnectionAdminUpdate
from app.services.association_validation import ensure_association_ids_exist, normalize_association_ids


@dataclass(frozen=True)
class S3ConnectionAssociationPlan:
    group_ids: list[int] | None
    user_ids: list[int] | None
    browser_group_ids: list[int] | None
    browser_user_ids: list[int] | None

    @property
    def has_changes(self) -> bool:
        return any(ids is not None for ids in (
            self.group_ids, self.user_ids, self.browser_group_ids, self.browser_user_ids,
        ))


def prepare_connection_access(
    db: Session,
    *,
    owner_column: InstrumentedAttribute[int],
    owner_id: int,
    target_column: InstrumentedAttribute[int],
    manager_ids: list[int] | None,
    browser_ids: list[int] | None,
) -> tuple[list[int] | None, list[int] | None]:
    """Omit unchanged access axes after their requested IDs have been validated."""
    if manager_ids is None and browser_ids is None:
        return None, None
    manager = None if manager_ids is None else normalize_association_ids(manager_ids)
    browser = None if browser_ids is None else normalize_association_ids(browser_ids)
    model = target_column.class_
    rows = db.execute(
        select(target_column, model.manager_access, model.browser_access)
        .where(owner_column == owner_id)
    ).all()
    # Do not replay a no-op axis after authorization or a transaction retry.
    if manager == {target_id for target_id, access, _ in rows if access}:
        manager = None
    if browser == {target_id for target_id, _, access in rows if access}:
        browser = None
    return (
        None if manager is None else sorted(manager),
        None if browser is None else sorted(browser),
    )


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
        for row in db.scalars(
            select(model).where(owner_column == owner_id).with_for_update()
            .execution_options(populate_existing=True)
        ).all()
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

    def prepare_update(
        self,
        connection_id: int,
        payload: S3ConnectionAdminUpdate,
    ) -> S3ConnectionAssociationPlan:
        ensure_association_ids_exist(
            self.db, UiGroup.id,
            set(payload.group_ids or ()) | set(payload.browser_group_ids or ()),
            entity_label="UI groups",
            scope=UiGroup.organization_id.is_(None),
        )
        group_ids, browser_group_ids = prepare_connection_access(
            self.db,
            owner_column=UiGroupS3Connection.s3_connection_id,
            owner_id=connection_id,
            target_column=UiGroupS3Connection.group_id,
            manager_ids=payload.group_ids,
            browser_ids=payload.browser_group_ids,
        )
        ensure_association_ids_exist(
            self.db, User.id,
            set(payload.user_ids or ()) | set(payload.browser_user_ids or ()),
            entity_label="UI users",
            scope=User.organization_id.is_(None),
        )
        user_ids, browser_user_ids = prepare_connection_access(
            self.db,
            owner_column=UserS3Connection.s3_connection_id,
            owner_id=connection_id,
            target_column=UserS3Connection.user_id,
            manager_ids=payload.user_ids,
            browser_ids=payload.browser_user_ids,
        )
        return S3ConnectionAssociationPlan(
            group_ids=group_ids,
            user_ids=user_ids,
            browser_group_ids=browser_group_ids,
            browser_user_ids=browser_user_ids,
        )

    def replace_links(
        self,
        connection_id: int,
        plan: S3ConnectionAssociationPlan,
    ) -> None:
        ensure_association_ids_exist(
            self.db, UiGroup.id, set(plan.group_ids or ()) | set(plan.browser_group_ids or ()),
            entity_label="UI groups", scope=UiGroup.organization_id.is_(None),
        )
        ensure_association_ids_exist(
            self.db, User.id, set(plan.user_ids or ()) | set(plan.browser_user_ids or ()),
            entity_label="UI users", scope=User.organization_id.is_(None),
        )
        sync_connection_access(
            self.db,
            owner_column=UiGroupS3Connection.s3_connection_id,
            owner_id=connection_id,
            target_column=UiGroupS3Connection.group_id,
            manager_ids=plan.group_ids,
            browser_ids=plan.browser_group_ids,
        )
        sync_connection_access(
            self.db,
            owner_column=UserS3Connection.s3_connection_id,
            owner_id=connection_id,
            target_column=UserS3Connection.user_id,
            manager_ids=plan.user_ids,
            browser_ids=plan.browser_user_ids,
        )
