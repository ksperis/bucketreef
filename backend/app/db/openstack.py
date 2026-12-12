# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""OpenStack references are durable; delegated secrets belong to one UI session."""
from __future__ import annotations

from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Integer, String, Table, UniqueConstraint
from sqlalchemy.orm import relationship

from app.core.security import EncryptedString
from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow
from .base import Base


cloud_users = Table(
    "openstack_cloud_users", Base.metadata,
    Column("cloud_id", Integer, ForeignKey("openstack_clouds.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)
cloud_groups = Table(
    "openstack_cloud_groups", Base.metadata,
    Column("cloud_id", Integer, ForeignKey("openstack_clouds.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", Integer, ForeignKey("ui_groups.id", ondelete="CASCADE"), primary_key=True),
)


def new_id() -> str:
    return str(uuid4())


class OpenStackCloud(Base):
    __tablename__ = "openstack_clouds"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False, unique=True)
    auth_url = Column(String, nullable=False)
    config_version = Column(Integer, nullable=False, default=1, server_default="1")
    enabled = Column(Boolean, nullable=False, default=False, server_default="0")
    allow_password = Column(Boolean, nullable=False, default=True, server_default="1")
    allow_token = Column(Boolean, nullable=False, default=True, server_default="1")
    managed_endpoints_only = Column(Boolean, nullable=False, default=False, server_default="0")
    default_domain = Column(String, nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    users = relationship("User", secondary=cloud_users, passive_deletes=True)
    groups = relationship("UiGroup", secondary=cloud_groups, passive_deletes=True)
    connections = relationship(
        "OpenStackConnection",
        cascade="all, delete-orphan",
        back_populates="cloud",
        passive_deletes=True,
    )


class OpenStackConnection(Base):
    __tablename__ = "openstack_connections"
    __table_args__ = (UniqueConstraint("user_id", "cloud_id", "keystone_user_id", name="uq_openstack_connection_identity"),)
    id = Column(String, primary_key=True, default=new_id)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    cloud_id = Column(Integer, ForeignKey("openstack_clouds.id", ondelete="CASCADE"), nullable=False, index=True)
    keystone_user_id = Column(String, nullable=False)
    display_name = Column(String, nullable=False)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    cloud = relationship("OpenStackCloud", back_populates="connections")
    sessions = relationship(
        "OpenStackSession",
        cascade="all, delete-orphan",
        back_populates="connection",
        passive_deletes=True,
    )


class OpenStackSession(Base):
    __tablename__ = "openstack_sessions"
    __table_args__ = (UniqueConstraint("connection_id", "auth_session_id", name="uq_openstack_ui_session"),)
    id = Column(String, primary_key=True, default=new_id)
    connection_id = Column(String, ForeignKey("openstack_connections.id", ondelete="CASCADE"), nullable=False, index=True)
    auth_session_id = Column(String, ForeignKey("auth_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(EncryptedString, nullable=True)
    cloud_version = Column(Integer, nullable=False, default=1, server_default="1")
    expires_at = Column(UTCDateTime(), nullable=False)
    connection = relationship("OpenStackConnection", back_populates="sessions")
    credentials = relationship(
        "OpenStackProjectCredential",
        cascade="all, delete-orphan",
        back_populates="session",
        passive_deletes=True,
    )


class OpenStackProjectContext(Base):
    __tablename__ = "openstack_project_contexts"
    __table_args__ = (
        UniqueConstraint("connection_id", "project_id", "target_id", name="uq_openstack_project_target"),
        CheckConstraint(
            "target_id != '' AND region_id != '' AND endpoint_url != '' "
            "AND endpoint_interface IN ('public', 'internal')",
            name="ck_openstack_project_catalog_target",
        ),
    )
    id = Column(String, primary_key=True, default=new_id)
    connection_id = Column(String, ForeignKey("openstack_connections.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(String, nullable=False)
    project_name = Column(String, nullable=False)
    target_id = Column(String, nullable=False)
    region_id = Column(String, nullable=False)
    endpoint_url = Column(String, nullable=False)
    endpoint_name = Column(String, nullable=False)
    endpoint_interface = Column(String, nullable=False)
    service_type = Column(String, nullable=False)
    connection = relationship("OpenStackConnection")
    credentials = relationship(
        "OpenStackProjectCredential",
        cascade="all, delete-orphan",
        back_populates="context",
        passive_deletes=True,
    )


class OpenStackProjectCredential(Base):
    __tablename__ = "openstack_project_credentials"
    __table_args__ = (UniqueConstraint("session_id", "context_id", name="uq_openstack_project_credential"),)
    id = Column(String, primary_key=True, default=new_id)
    session_id = Column(String, ForeignKey("openstack_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    context_id = Column(String, ForeignKey("openstack_project_contexts.id", ondelete="CASCADE"), nullable=False, index=True)
    access_key = Column(String, nullable=False)
    secret_key = Column(EncryptedString, nullable=True)
    validated_at = Column(UTCDateTime(), nullable=False, default=utcnow)
    expires_at = Column(UTCDateTime(), nullable=False)
    can_manage_iam = Column(Boolean, nullable=False, default=False, server_default="0")
    session = relationship("OpenStackSession", back_populates="credentials")
    context = relationship("OpenStackProjectContext", back_populates="credentials")
