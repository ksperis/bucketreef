# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from .base import Base

ALL_USERS_SYSTEM_KEY = "all_users"
ALL_USERS_NAME = "All users"
ALL_USERS_DESCRIPTION = "Built-in group containing every active BucketReef UI user."


class UiGroup(Base):
    __tablename__ = "ui_groups"
    __table_args__ = (
        UniqueConstraint("name", name="uq_ui_groups_name"),
        UniqueConstraint("system_key", name="uq_ui_groups_system_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, index=True)
    system_key = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    avatar_source = Column(String, nullable=False, default="initials", server_default="initials")
    avatar_icon = Column(String, nullable=True)
    avatar_image = Column(LargeBinary, nullable=True)
    avatar_content_type = Column(String, nullable=True)
    avatar_updated_at = Column(UTCDateTime(), nullable=True)
    can_access_ceph_admin = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_storage_ops = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_bucket_compare = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_bucket_integrity_check = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_bucket_migration = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_feature_rules = Column(Boolean, default=False, nullable=False, server_default="0")
    can_access_manager_bucket_purge = Column(Boolean, default=False, nullable=False, server_default="0")
    can_create_manual_private_connections = Column(Boolean, default=False, nullable=False, server_default="0")
    can_provision_managed_private_connections = Column(Boolean, default=False, nullable=False, server_default="0")
    allow_multisite_endpoint_switching = Column(Boolean, default=False, nullable=False, server_default="0")
    browser_advanced_features_enabled = Column(Boolean, default=False, nullable=False, server_default="0")
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    user_links = relationship(
        "UserUiGroup",
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    account_links = relationship(
        "UiGroupS3Account",
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    s3_user_links = relationship(
        "UiGroupS3User",
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    s3_connection_links = relationship(
        "UiGroupS3Connection",
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class UserUiGroup(Base):
    __tablename__ = "user_ui_groups"
    __table_args__ = (
        UniqueConstraint("user_id", "group_id", name="uq_user_ui_group"),
        Index("ix_user_ui_groups_group_user", "group_id", "user_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    group_id = Column(Integer, ForeignKey("ui_groups.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)

    user = relationship("User", back_populates="ui_group_links")
    group = relationship("UiGroup", back_populates="user_links")


class UiGroupS3Account(Base):
    __tablename__ = "ui_group_s3_accounts"
    __table_args__ = (
        UniqueConstraint("group_id", "account_id", name="uq_ui_group_s3_account"),
        Index("ix_ui_group_s3_accounts_account_group", "account_id", "group_id"),
        CheckConstraint(
            "manager_role IS NULL OR manager_role = 'account_administrator'",
            name="ck_ui_group_s3_accounts_manager_role",
        ),
        CheckConstraint(
            "portal_role IS NULL OR portal_role IN ('portal_user', 'portal_manager')",
            name="ck_ui_group_s3_accounts_portal_role",
        ),
        CheckConstraint(
            "manager_role IS NOT NULL OR portal_role IS NOT NULL OR browser_mode IS NOT NULL",
            name="ck_ui_group_s3_accounts_has_role",
        ),
        CheckConstraint(
            "browser_mode IN ('portal', 'personal_iam', 'account_root')",
            name="ck_ui_group_s3_accounts_browser_mode",
        ),
        CheckConstraint(
            "allow_manager_browser_data_access IS FALSE "
            "OR (manager_role IS NOT NULL AND manager_role = 'account_administrator')",
            name="ck_ui_group_s3_accounts_manager_browser_role",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    group_id = Column(Integer, ForeignKey("ui_groups.id", ondelete="CASCADE"), nullable=False)
    account_id = Column(
        Integer,
        ForeignKey("s3_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    manager_role = Column(String, nullable=True)
    portal_role = Column(String, nullable=True)
    browser_mode = Column(String, nullable=True)
    allow_manager_browser_data_access = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    group = relationship("UiGroup", back_populates="account_links")
    account = relationship("S3Account")


class UiGroupS3User(Base):
    __tablename__ = "ui_group_s3_users"
    __table_args__ = (
        UniqueConstraint("group_id", "s3_user_id", name="uq_ui_group_s3_user"),
        Index("ix_ui_group_s3_users_s3_user_group", "s3_user_id", "group_id"),
        CheckConstraint("manager_access OR browser_mode IS NOT NULL", name="ck_ui_group_s3_users_has_access"),
        CheckConstraint("browser_mode IN ('personal_key', 'shared_key')", name="ck_ui_group_s3_users_browser_mode"),
        CheckConstraint(
            "NOT allow_manager_browser_data_access OR manager_access",
            name="ck_ui_group_s3_users_manager_browser_role",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    group_id = Column(Integer, ForeignKey("ui_groups.id", ondelete="CASCADE"), nullable=False)
    s3_user_id = Column(
        Integer,
        ForeignKey("s3_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    allow_manager_browser_data_access = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
    )

    manager_access = Column(Boolean, nullable=False, default=True, server_default="1")
    browser_mode = Column(String, nullable=True)

    group = relationship("UiGroup", back_populates="s3_user_links")
    s3_user = relationship("S3User")


class UiGroupS3Connection(Base):
    __tablename__ = "ui_group_s3_connections"
    __table_args__ = (
        UniqueConstraint("group_id", "s3_connection_id", name="uq_ui_group_s3_connection"),
        Index("ix_ui_group_s3_connections_connection_group", "s3_connection_id", "group_id"),
        CheckConstraint("manager_access OR browser_access", name="ck_ui_group_s3_connections_has_access"),
    )

    id = Column(Integer, primary_key=True, index=True)
    group_id = Column(Integer, ForeignKey("ui_groups.id", ondelete="CASCADE"), nullable=False)
    s3_connection_id = Column(
        Integer,
        ForeignKey("s3_connections.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    manager_access = Column(Boolean, nullable=False, default=True, server_default="1")
    browser_access = Column(Boolean, nullable=False, default=False, server_default="0")

    group = relationship("UiGroup", back_populates="s3_connection_links")
    connection = relationship("S3Connection")
