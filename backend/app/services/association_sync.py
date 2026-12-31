# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from sqlalchemy import Column, Table, delete, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.db import UiGroupS3Account, UiGroupS3User, UserS3Account, UserS3User
from app.models.account_access import AccountAccessGrant, S3UserAccessGrant
from app.utils.account_roles import portal_account_role_rank
from app.utils.time import utcnow


WorkspaceAccessLink = UserS3Account | UiGroupS3Account | UserS3User | UiGroupS3User
WorkspaceAccessGrant = AccountAccessGrant | S3UserAccessGrant


def workspace_access_changes(
    row: WorkspaceAccessLink,
    grant: WorkspaceAccessGrant,
) -> dict[str, str | bool | None]:
    """Return the persisted column changes for an explicitly submitted grant."""

    values: dict[str, str | bool | None] = {
        "allow_manager_browser_data_access": grant.allow_manager_browser_data_access,
    }
    if isinstance(grant, AccountAccessGrant):
        values["manager_role"] = grant.manager_role
        values["portal_role"] = grant.portal_role
    else:
        values["manager_access"] = grant.manager_access
    if "browser_mode" in grant.model_fields_set:
        values["browser_mode"] = grant.browser_mode
    return {field: value for field, value in values.items() if getattr(row, field) != value}


def workspace_access_removal_changes(
    row: WorkspaceAccessLink, *, preserve_hidden_browser: bool,
) -> dict[str, str | bool | None] | None:
    """Return column changes for an omitted link, or None when it must be deleted."""
    if not preserve_hidden_browser or row.browser_mode is None:
        return None
    values: dict[str, str | bool | None] = {"allow_manager_browser_data_access": False}
    if isinstance(row, (UserS3Account, UiGroupS3Account)):
        values.update(manager_role=None, portal_role=None)
    else:
        values["manager_access"] = False
    return {field: value for field, value in values.items() if getattr(row, field) != value}


def update_workspace_access_link(row: WorkspaceAccessLink, grant: WorkspaceAccessGrant) -> None:
    changes = workspace_access_changes(row, grant)
    for field, value in changes.items():
        setattr(row, field, value)
    if changes and isinstance(row, (UserS3Account, UiGroupS3Account)):
        row.updated_at = utcnow()


def sync_simple_association_links(
    db: Session,
    *,
    owner_column: InstrumentedAttribute[int],
    owner_id: int,
    target_column: InstrumentedAttribute[int],
    desired_ids: Iterable[int],
    within_ids: set[int] | None = None,
) -> set[int]:
    """Synchronize a plain many-to-many link table, optionally restricted to particular targets."""

    desired_id_set = {int(target_id) for target_id in desired_ids}
    statement = select(target_column).where(owner_column == owner_id)
    if within_ids is not None:
        desired_id_set &= within_ids
        statement = statement.where(target_column.in_(within_ids))
    existing_ids = {
        int(target_id) for target_id in db.scalars(statement)
    }
    removed_ids = existing_ids - desired_id_set
    added_ids = desired_id_set - existing_ids
    if removed_ids:
        db.execute(
            delete(owner_column.class_)
            .where(
                owner_column == owner_id,
                target_column.in_(removed_ids),
            )
            .execution_options(synchronize_session=False)
        )
    for target_id in sorted(added_ids):
        db.add(owner_column.class_(**{owner_column.key: owner_id, target_column.key: target_id}))
    return removed_ids | added_ids


def sync_table_association_links(
    db: Session,
    *,
    table: Table,
    owner_column: Column[int],
    owner_id: int,
    target_column: Column[int],
    desired_ids: Iterable[int],
) -> set[int]:
    """Synchronize a SQLAlchemy Core association table and return changed IDs."""

    desired_id_set = {int(target_id) for target_id in desired_ids}
    existing_ids = table_association_ids(
        db, owner_column=owner_column, owner_id=owner_id, target_column=target_column,
    )
    removed_ids = existing_ids - desired_id_set
    added_ids = desired_id_set - existing_ids
    if removed_ids:
        db.execute(
            delete(table).where(
                owner_column == owner_id,
                target_column.in_(removed_ids),
            )
        )
    for target_id in sorted(added_ids):
        db.execute(
            table.insert().values(
                {
                    owner_column.key: owner_id,
                    target_column.key: target_id,
                }
            )
        )
    return removed_ids | added_ids


def table_association_ids(
    db: Session,
    *,
    owner_column: Column[int],
    owner_id: int,
    target_column: Column[int],
) -> set[int]:
    return set(db.scalars(select(target_column).where(owner_column == owner_id)))


def sync_workspace_association_links(
    db: Session,
    *,
    owner_column: InstrumentedAttribute[int],
    owner_id: int,
    target_column: InstrumentedAttribute[int],
    desired_by_id: Mapping[int, WorkspaceAccessGrant],
    before_create: Callable[[set[int]], None] | None = None,
    on_create: Callable[[int], None] | None = None,
) -> None:
    """Synchronize account or RGW User grants, preserving hidden Browser access."""

    from app.services.app_settings_service import load_app_settings_for_db
    from app.services.effective_access_service import standalone_browser_enabled

    link_model = owner_column.class_
    desired = {int(target_id): metadata for target_id, metadata in desired_by_id.items()}
    existing = db.scalars(
        select(link_model).where(owner_column == owner_id)
    ).all()
    existing_by_id = {
        int(getattr(link, target_column.key)): link
        for link in existing
    }
    general = load_app_settings_for_db(db).general
    preserve_hidden_browser = not standalone_browser_enabled(general)
    if not general.allow_shared_identity_access:
        for target_id, grant in desired.items():
            if (
                grant.browser_mode in {"account_root", "shared_key"}
                and grant.browser_mode != getattr(existing_by_id.get(target_id), "browser_mode", None)
            ):
                raise ValueError("Shared identity access is disabled")
    portal_promotions = any(
        isinstance(grant, AccountAccessGrant)
        and portal_account_role_rank(grant.portal_role)
        > portal_account_role_rank(getattr(existing_by_id.get(target_id), "portal_role", None))
        for target_id, grant in desired.items()
    )
    if portal_promotions:
        from app.services.portal_role_sync import require_portal_for_promotion

        require_portal_for_promotion(db)
    new_ids = set(desired) - set(existing_by_id)
    if new_ids and before_create is not None:
        before_create(new_ids)

    for target_id in set(existing_by_id) - set(desired):
        row = existing_by_id[target_id]
        changes = workspace_access_removal_changes(
            row, preserve_hidden_browser=preserve_hidden_browser,
        )
        if changes is None:
            db.delete(row)
        else:
            for field, value in changes.items():
                setattr(row, field, value)

    for target_id, metadata in desired.items():
        row = existing_by_id.get(target_id)
        if row is None:
            if on_create is not None:
                on_create(target_id)
            row = link_model(**{owner_column.key: owner_id, target_column.key: target_id})
        update_workspace_access_link(row, metadata)
        db.add(row)
