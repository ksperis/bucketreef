# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""SQLAlchemy models for user-scoped S3 connections (credential-first)."""

from __future__ import annotations

from app.db.utc_datetime import UTCDateTime
from app.utils.s3_connection_capabilities import DEFAULT_S3_CONNECTION_CAPABILITIES
from app.utils.time import utcnow

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.orm import relationship

from app.core.domain_enums import (
    MANAGED_PRIVATE_ACCESS_ACTIVE_STATES,
    MANAGED_PRIVATE_ACCESS_STATES,
)
from app.core.security import EncryptedString
from .base import Base


_MANAGED_PRIVATE_ACCESS_ACTIVE_STATES_SQL = ", ".join(
    repr(state) for state in MANAGED_PRIVATE_ACCESS_ACTIVE_STATES
)
_MANAGED_PRIVATE_ACCESS_STATES_SQL = ", ".join(
    repr(state) for state in MANAGED_PRIVATE_ACCESS_STATES
)


class S3Connection(Base):
    __tablename__ = "s3_connections"
    __table_args__ = (
        Index(
            "uq_s3_connections_private_creator_name",
            "created_by_user_id",
            "name",
            unique=True,
            sqlite_where=text("is_shared = 0"),
            postgresql_where=text("is_shared = false"),
        ),
        Index(
            "uq_s3_connections_shared_name",
            "name",
            unique=True,
            sqlite_where=text("is_shared = 1"),
            postgresql_where=text("is_shared = true"),
        ),
        CheckConstraint(
            (
                "(storage_endpoint_id IS NOT NULL "
                "AND custom_endpoint_url IS NULL "
                "AND custom_region IS NULL "
                "AND custom_force_path_style IS NULL "
                "AND custom_verify_tls IS NULL "
                "AND custom_provider IS NULL) "
                "OR "
                "(storage_endpoint_id IS NULL "
                "AND custom_endpoint_url IS NOT NULL "
                "AND custom_force_path_style IS NOT NULL "
                "AND custom_verify_tls IS NOT NULL)"
            ),
            name="ck_s3_connections_endpoint_source",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)

    # Immutable creator identity used for traceability.
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    # Friendly name (e.g. "AWS-prod-admin")
    name = Column(String, nullable=False)

    # Visibility
    is_shared = Column(Boolean, nullable=False, default=False, server_default="0")
    is_active = Column(Boolean, nullable=False, default=True, server_default="1")
    access_manager = Column(Boolean, nullable=False, default=False, server_default="0")
    access_browser = Column(Boolean, nullable=False, default=True, server_default="1")
    allow_activity_history = Column(Boolean, default=None, nullable=True)
    remediation_required = Column(Boolean, nullable=False, default=False, server_default="0")
    remediation_reason = Column(String, nullable=True)
    server_managed = Column(Boolean, nullable=False, default=False, server_default="0")
    rgw_user_uid = Column(String, nullable=True)
    rgw_tenant = Column(String, nullable=True)
    rgw_account_id = Column(String, nullable=True)

    # S3 target
    storage_endpoint_id = Column(Integer, ForeignKey("storage_endpoints.id"), nullable=True, index=True)
    custom_endpoint_url = Column(String, nullable=True)
    custom_region = Column(String, nullable=True)
    custom_force_path_style = Column(Boolean, nullable=True)
    custom_verify_tls = Column(Boolean, nullable=True)
    custom_provider = Column(String, nullable=True)

    # Credentials (session_token/expires_at support expiring STS credentials)
    access_key_id = Column(String, nullable=False)
    secret_access_key = Column(EncryptedString, nullable=False)
    session_token = Column(EncryptedString, nullable=True)
    expires_at = Column(UTCDateTime(), nullable=True)

    # Cached capability profile computed from probes.
    capabilities = Column(
        JSON(none_as_null=True),
        nullable=False,
        default=lambda: dict(DEFAULT_S3_CONNECTION_CAPABILITIES),
        server_default='{"can_manage_iam":false}',
    )
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    last_used_at = Column(UTCDateTime(), nullable=True)

    created_by = relationship("User", back_populates="s3_connections")
    storage_endpoint = relationship("StorageEndpoint")

    user_links = relationship(
        "UserS3Connection",
        back_populates="connection",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    tag_links = relationship(
        "S3ConnectionTag",
        back_populates="connection",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    managed_private_access = relationship(
        "ManagedPrivateAccess",
        back_populates="connection",
        uselist=False,
        passive_deletes=True,
    )


class UserS3Connection(Base):
    __tablename__ = "user_s3_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "s3_connection_id", name="uq_user_s3_connection"),
        Index("ix_user_s3_connections_connection_user", "s3_connection_id", "user_id"),
        CheckConstraint("manager_access OR browser_access", name="ck_user_s3_connections_has_access"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    s3_connection_id = Column(
        Integer,
        ForeignKey("s3_connections.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, nullable=False)

    manager_access = Column(Boolean, nullable=False, default=True, server_default="1")
    browser_access = Column(Boolean, nullable=False, default=False, server_default="0")

    user = relationship(
        "User",
        back_populates="s3_connection_links",
    )
    connection = relationship(
        "S3Connection",
        back_populates="user_links",
    )


class ManagedPrivateAccess(Base):
    """Durable saga state for server-provisioned private credentials."""

    __tablename__ = "managed_private_accesses"
    __table_args__ = (
        CheckConstraint(
            "source_context_type IN ('account', 'connection', 's3_user')",
            name="ck_managed_private_access_source_type",
        ),
        CheckConstraint(
            "remote_principal_type IN ('iam_user', 'rgw_user')",
            name="ck_managed_private_access_principal_type",
        ),
        CheckConstraint(
            f"state IN ({_MANAGED_PRIVATE_ACCESS_STATES_SQL})",
            name="ck_managed_private_access_state",
        ),
        Index(
            "uq_managed_private_access_active_source",
            "owner_user_id",
            "source_context_type",
            "source_context_id",
            unique=True,
            sqlite_where=text(f"state IN ({_MANAGED_PRIVATE_ACCESS_ACTIVE_STATES_SQL})"),
            postgresql_where=text(f"state IN ({_MANAGED_PRIVATE_ACCESS_ACTIVE_STATES_SQL})"),
        ),
        UniqueConstraint("s3_connection_id", name="uq_managed_private_access_connection"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    source_context_type = Column(String, nullable=False)
    source_context_id = Column(Integer, nullable=False)
    remote_principal_type = Column(String, nullable=False)
    remote_principal_identifier = Column(String, nullable=False)
    iam_username = Column(String, nullable=True)
    access_key_id = Column(String, nullable=True)
    s3_connection_id = Column(
        Integer,
        ForeignKey("s3_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    state = Column(String, nullable=False, default="provisioning", server_default="provisioning")
    cleanup_error = Column(Text, nullable=True)
    iam_groups = Column(JSON, nullable=False, default=list, server_default="[]")
    iam_managed_policies = Column(JSON, nullable=False, default=list, server_default="[]")
    iam_inline_policy_names = Column(JSON, nullable=False, default=list, server_default="[]")
    created_remote_principal = Column(Boolean, nullable=False, default=False, server_default="0")
    created_access_key = Column(Boolean, nullable=False, default=False, server_default="0")
    # Native keys can be retired and reissued while the principal stays active.
    # NULL is the ordinary provisioning / usable-key lifecycle.
    key_state = Column(String, nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    owner = relationship("User")
    connection = relationship("S3Connection", back_populates="managed_private_access")


def private_connection_inventory_predicates():
    """Owner-visible private inventory, including retained connection-sourced legacy access."""
    return (
        S3Connection.is_shared.is_(False),
        ~S3Connection.managed_private_access.has(
            ManagedPrivateAccess.source_context_type.in_(("account", "s3_user"))
        ),
    )
