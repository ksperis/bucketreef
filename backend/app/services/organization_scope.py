# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Organization boundaries for UI principals and allocated RGW resources."""
from __future__ import annotations

from sqlalchemy import and_, literal, or_, select
from sqlalchemy.orm import InstrumentedAttribute, Session
from sqlalchemy.sql import ColumnElement

from app.db import Organization, S3Account, S3User, StorageAllocation


def native_resource_in_scope(
    resource: type[S3Account] | type[S3User],
    organization_id: int | InstrumentedAttribute[int | None] | None,
    *,
    active_only: bool = True,
) -> ColumnElement[bool]:
    """A global principal sees global links; any allocation must prove the same scope."""
    scope = literal(organization_id) if organization_id is None or isinstance(organization_id, int) else organization_id
    allocation = (
        select(StorageAllocation.id)
        .join(Organization, Organization.id == StorageAllocation.organization_id)
        .where(
            StorageAllocation.id == resource.storage_allocation_id,
            StorageAllocation.storage_endpoint_id == resource.storage_endpoint_id,
            StorageAllocation.organization_id == scope,
        )
        .correlate_except(StorageAllocation, Organization)
    )
    if active_only:
        allocation = allocation.where(Organization.is_active.is_(True))
    return or_(and_(resource.storage_allocation_id.is_(None), scope.is_(None)), allocation.exists())


def native_resource_organization_id(db: Session, resource: S3Account | S3User) -> int | None:
    if resource.storage_allocation_id is None:
        return None
    organization_id = db.scalar(
        select(StorageAllocation.organization_id).where(
            StorageAllocation.id == resource.storage_allocation_id,
            StorageAllocation.storage_endpoint_id == resource.storage_endpoint_id,
        )
    )
    if organization_id is None:
        raise ValueError("The resource allocation does not match its endpoint.")
    return organization_id


def require_same_organization(actual_id: int | None, expected_id: int | None) -> None:
    if actual_id != expected_id:
        raise ValueError("Association is outside the organization scope.")


def has_allocated_native_resources(db: Session) -> bool:
    return bool(db.scalar(select(or_(
        select(S3Account.id).where(S3Account.storage_allocation_id.is_not(None)).exists(),
        select(S3User.id).where(S3User.storage_allocation_id.is_not(None)).exists(),
    ))))
