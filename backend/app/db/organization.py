# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import relationship

from app.utils.time import utcnow

from .base import Base
from .utc_datetime import UTCDateTime


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        UniqueConstraint("name", name="uq_organizations_name"),
        CheckConstraint("length(trim(name)) > 0", name="ck_organizations_name_not_blank"),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False)
    description = Column(String(2000), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)


class StorageAllocation(Base):
    __tablename__ = "storage_allocations"
    __table_args__ = (
        UniqueConstraint("organization_id", "storage_endpoint_id", name="uq_storage_allocations_org_endpoint"),
        UniqueConstraint("organization_id", "scope_kind", "scope_key", name="uq_storage_allocations_org_scope"),
        CheckConstraint("capacity_bytes > 0", name="ck_storage_allocations_positive_capacity"),
        CheckConstraint("scope_kind IN ('zone', 'realm')", name="ck_storage_allocations_scope_kind"),
    )

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    storage_endpoint_id = Column(
        Integer, ForeignKey("storage_endpoints.id", ondelete="RESTRICT"), nullable=False, index=True,
    )
    scope_kind = Column(String(12), nullable=False)
    scope_key = Column(String, nullable=False)
    capacity_bytes = Column(BigInteger, nullable=False)
    reconciliation_required = Column(Boolean, nullable=False, default=False, server_default="0")
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)

    organization = relationship("Organization")
    storage_endpoint = relationship("StorageEndpoint")


class UserOrganizationAdminGrant(Base):
    __tablename__ = "user_organization_admin_grants"

    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="RESTRICT"), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)


class UiGroupOrganizationAdminGrant(Base):
    __tablename__ = "ui_group_organization_admin_grants"

    organization_id = Column(Integer, ForeignKey("organizations.id", ondelete="RESTRICT"), primary_key=True)
    group_id = Column(Integer, ForeignKey("ui_groups.id", ondelete="CASCADE"), primary_key=True, index=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)


class StorageAllocationOperation(Base):
    """Durable, secret-free reservation and Ceph outcome for one allocation mutation."""

    __tablename__ = "storage_allocation_operations"
    __table_args__ = (
        CheckConstraint("resource_kind IN ('account', 's3_user')", name="ck_storage_allocation_op_kind"),
        CheckConstraint("action IN ('attach', 'provision', 'quota', 'delete')", name="ck_storage_allocation_op_action"),
        CheckConstraint(
            "state IN ('reserved', 'applying', 'uncertain', 'confirmed', 'failed')",
            name="ck_storage_allocation_op_state",
        ),
        CheckConstraint("reserved_bytes >= 0", name="ck_storage_allocation_op_reserved_bytes"),
        Index("ix_storage_allocation_op_allocation_state", "allocation_id", "state"),
    )

    id = Column(String(36), primary_key=True)
    allocation_id = Column(Integer, ForeignKey("storage_allocations.id", ondelete="RESTRICT"), nullable=False)
    requested_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    resource_kind = Column(String(12), nullable=False)
    resource_id = Column(Integer, nullable=True)
    rgw_identifier = Column(String, nullable=False)
    rgw_tenant = Column(String, nullable=False)
    action = Column(String(12), nullable=False)
    state = Column(String(12), nullable=False)
    request_fingerprint = Column(String(64), nullable=True)
    expected_bytes = Column(BigInteger, nullable=True)
    target_bytes = Column(BigInteger, nullable=True)
    reserved_bytes = Column(BigInteger, nullable=False)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    updated_at = Column(UTCDateTime(), nullable=False, default=utcnow, onupdate=utcnow)
