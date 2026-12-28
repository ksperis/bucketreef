# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Integer, JSON, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import relationship

from .base import Base
from .ui_principal_access import UiPrincipalAccessMixin
from app.core.domain_enums import UserRole


class User(UiPrincipalAccessMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint(
            "role IN ('ui_superadmin', 'ui_admin', 'ui_user', 'ui_none')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "avatar_preference IN ('auto', 'uploaded', 'gravatar', 'initials')",
            name="ck_users_avatar_preference",
        ),
        CheckConstraint(
            "role IN ('ui_superadmin', 'ui_admin') OR can_access_ceph_admin IS FALSE",
            name="ck_users_ceph_admin_role",
        ),
        CheckConstraint(
            "role != 'ui_none' OR ("
            "can_access_storage_ops IS FALSE AND "
            "can_create_manual_private_connections IS FALSE AND "
            "allow_multisite_endpoint_switching IS FALSE AND "
            "can_access_manager_bucket_compare IS FALSE AND "
            "can_access_manager_bucket_integrity_check IS FALSE AND "
            "can_access_manager_bucket_migration IS FALSE AND "
            "can_access_manager_feature_rules IS FALSE AND "
            "can_access_manager_bucket_purge IS FALSE)",
            name="ck_users_manager_access_role",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(
        Integer, ForeignKey("organizations.id", name="fk_users_organization_id", ondelete="RESTRICT"),
        nullable=True, index=True,
    )
    email = Column(String, nullable=False)
    full_name = Column(String, nullable=True)
    picture_url = Column(String, nullable=True)
    avatar_preference = Column(String, nullable=False, default="auto", server_default="auto")
    avatar_image = Column(LargeBinary, nullable=True)
    avatar_content_type = Column(String, nullable=True)
    avatar_updated_at = Column(UTCDateTime(), nullable=True)
    hashed_password = Column(String, nullable=True)
    auth_version = Column(Integer, nullable=False, default=1, server_default="1")
    is_active = Column(Boolean, nullable=False, default=True)
    role = Column(
        String,
        nullable=False,
        default=UserRole.UI_USER.value,
        server_default=UserRole.UI_USER.value,
    )
    created_at = Column(UTCDateTime(), default=utcnow)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)
    last_login_at = Column(UTCDateTime(), nullable=True)
    ui_language = Column(String, nullable=True)
    quota_alerts_enabled = Column(Boolean, default=True, nullable=False, server_default="1")
    quota_alerts_global_watch = Column(Boolean, default=False, nullable=False, server_default="0")
    ui_preferences = Column(JSON, nullable=False, default=dict, server_default="{}")

    account_links = relationship(
        "UserS3Account",
        back_populates="user",
        passive_deletes=True,
    )
    s3_user_links = relationship(
        "UserS3User",
        back_populates="user",
        passive_deletes=True,
    )
    # User-scoped S3 connections (credential-first).
    s3_connections = relationship(
        "S3Connection",
        back_populates="created_by",
        cascade="all, delete-orphan",
    )

    s3_connection_links = relationship(
        "UserS3Connection",
        back_populates="user",
        passive_deletes=True,
    )
    ui_group_links = relationship(
        "UserUiGroup",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
