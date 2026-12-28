# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import relationship

from app.core.security import EncryptedString
from .base import Base


class S3User(Base):
    __tablename__ = "s3_users"
    __table_args__ = (
        UniqueConstraint("storage_endpoint_id", "rgw_tenant", "rgw_user_uid", name="uq_s3_users_endpoint_tenant_uid"),
        Index("ix_s3_users_storage_endpoint", "storage_endpoint_id"),
        CheckConstraint(
            "rgw_user_uid = TRIM(rgw_user_uid) AND LENGTH(rgw_user_uid) > 0",
            name="ck_s3_users_rgw_user_uid_canonical",
        ),
        CheckConstraint(
            "(storage_allocation_id IS NULL AND allocated_quota_bytes IS NULL) OR "
            "(storage_allocation_id IS NOT NULL AND allocated_quota_bytes IS NOT NULL AND allocated_quota_bytes > 0)",
            name="ck_s3_users_allocation_quota",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(String(2000), nullable=True)
    rgw_user_uid = Column(String, nullable=False)
    rgw_tenant = Column(String, nullable=False, default="", server_default="")
    email = Column(String, nullable=True)
    rgw_access_key = Column(String, nullable=False)
    rgw_secret_key = Column(EncryptedString, nullable=False)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)
    storage_endpoint_id = Column(Integer, ForeignKey("storage_endpoints.id"), nullable=False)
    storage_allocation_id = Column(
        Integer, ForeignKey("storage_allocations.id", name="fk_s3_users_storage_allocation_id", ondelete="RESTRICT"),
        nullable=True, index=True,
    )
    allocated_quota_bytes = Column(BigInteger, nullable=True)
    allow_bucket_quota_management = Column(Boolean, default=None, nullable=True)
    allow_access_key_management = Column(Boolean, default=None, nullable=True)
    allow_access_key_metadata = Column(Boolean, default=None, nullable=True)
    allow_access_key_expiration = Column(Boolean, default=None, nullable=True)
    allow_activity_history = Column(Boolean, default=None, nullable=True)
    allow_rgw_usage_metrics = Column(Boolean, default=None, nullable=True)
    allow_cost_estimation = Column(Boolean, default=None, nullable=True)
    allow_bucket_usage_stats = Column(Boolean, default=None, nullable=True)
    allow_bucket_usage_stats_collection = Column(Boolean, default=None, nullable=True)
    allow_multisite_endpoint_switching = Column(Boolean, default=None, nullable=True)
    allow_manager_browser_data_access_for_all_admins = Column(
        Boolean,
        default=None,
        nullable=True,
    )

    user_links = relationship(
        "UserS3User",
        back_populates="s3_user",
        passive_deletes=True,
    )
    storage_endpoint = relationship("StorageEndpoint", lazy="joined")
    tag_links = relationship(
        "S3UserTag",
        back_populates="s3_user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    deletion = relationship(
        "S3UserDeletion",
        back_populates="s3_user",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )


class S3UserImportIntent(Base):
    """Durable intent for importing one existing RGW user credential."""

    __tablename__ = "s3_user_import_intents"
    __table_args__ = (
        UniqueConstraint(
            "storage_endpoint_id",
            "rgw_tenant",
            "rgw_user_uid",
            name="uq_s3_user_import_intents_identity",
        ),
        CheckConstraint(
            "phase IN ('prepared', 'creating', 'remote_created')",
            name="ck_s3_user_import_intents_phase",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    storage_endpoint_id = Column(
        Integer,
        ForeignKey("storage_endpoints.id"),
        nullable=False,
    )
    rgw_user_uid = Column(String, nullable=False)
    rgw_tenant = Column(String, nullable=False, default="", server_default="")
    requested_name = Column(String, nullable=True)
    requested_email = Column(String, nullable=True)
    access_key_id = Column(String, nullable=False)
    secret_access_key = Column(EncryptedString, nullable=False)
    phase = Column(String, nullable=False, default="prepared", server_default="prepared")
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)


class S3UserDeletion(Base):
    """Durable intent for deleting a BucketReef-managed RGW user or access key."""

    __tablename__ = "s3_user_deletions"
    __table_args__ = (
        UniqueConstraint("s3_user_id", name="uq_s3_user_deletions_s3_user"),
        CheckConstraint(
            "mode IN ('access_key', 'remote_user')",
            name="ck_s3_user_deletions_mode",
        ),
        Index("ix_s3_user_deletions_remote_completed", "remote_completed"),
    )

    id = Column(Integer, primary_key=True, index=True)
    s3_user_id = Column(
        Integer,
        ForeignKey("s3_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    mode = Column(String, nullable=False)
    rgw_user_uid = Column(String, nullable=False)
    rgw_tenant = Column(String, nullable=False, default="", server_default="")
    access_key_id = Column(String, nullable=True)
    remote_completed = Column(Boolean, nullable=False, default=False, server_default="0")
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    s3_user = relationship("S3User", back_populates="deletion")

class UserS3User(Base):
    __tablename__ = "user_s3_users"
    __table_args__ = (
        UniqueConstraint("user_id", "s3_user_id", name="uq_user_s3_user"),
        Index("ix_user_s3_users_s3_user_user", "s3_user_id", "user_id"),
        CheckConstraint("manager_access OR browser_mode IS NOT NULL", name="ck_user_s3_users_has_access"),
        CheckConstraint("browser_mode IN ('personal_key', 'shared_key')", name="ck_user_s3_users_browser_mode"),
        CheckConstraint(
            "NOT allow_manager_browser_data_access OR manager_access",
            name="ck_user_s3_users_manager_browser_role",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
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

    user = relationship(
        "User",
        back_populates="s3_user_links",
    )
    s3_user = relationship(
        "S3User",
        back_populates="user_links",
    )
