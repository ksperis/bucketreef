# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow
from typing import Optional

from sqlalchemy import (
    Boolean,
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.core.security import EncryptedString
from .base import Base


class S3Account(Base):
    __tablename__ = "s3_accounts"
    __table_args__ = (
        UniqueConstraint(
            "storage_endpoint_id",
            "rgw_tenant",
            "name",
            name="uq_s3_accounts_endpoint_tenant_name",
        ),
        Index("ix_s3_accounts_storage_endpoint", "storage_endpoint_id"),
        CheckConstraint(
            "rgw_account_id = TRIM(rgw_account_id) AND LENGTH(rgw_account_id) > 0",
            name="ck_s3_accounts_rgw_account_id_canonical",
        ),
        CheckConstraint(
            "rgw_user_uid = TRIM(rgw_user_uid) AND LENGTH(rgw_user_uid) > 0",
            name="ck_s3_accounts_rgw_user_uid_canonical",
        ),
        CheckConstraint(
            "(storage_allocation_id IS NULL AND allocated_quota_bytes IS NULL) OR "
            "(storage_allocation_id IS NOT NULL AND allocated_quota_bytes IS NOT NULL AND allocated_quota_bytes > 0)",
            name="ck_s3_accounts_allocation_quota",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(String(2000), nullable=True)
    rgw_account_id = Column(String, unique=True, nullable=False)
    rgw_tenant = Column(String, nullable=False, default="", server_default="")
    email = Column(String, nullable=True)
    rgw_access_key = Column(String, nullable=True)
    rgw_secret_key = Column(EncryptedString, nullable=True)
    rgw_user_uid = Column(String, nullable=False)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)
    storage_endpoint_id = Column(Integer, ForeignKey("storage_endpoints.id"), nullable=False)
    storage_allocation_id = Column(
        Integer, ForeignKey("storage_allocations.id", name="fk_s3_accounts_storage_allocation_id", ondelete="RESTRICT"),
        nullable=True, index=True,
    )
    allocated_quota_bytes = Column(BigInteger, nullable=True)
    portal_settings_override = Column(JSON(none_as_null=True), nullable=True)
    portal_settings_delegated = Column(Boolean, default=False, nullable=False, server_default="0")
    portal_collaborator_role_management_delegated = Column(
        Boolean,
        default=False,
        nullable=False,
        server_default="0",
    )
    portal_collaborator_addition_delegated = Column(
        Boolean,
        default=False,
        nullable=False,
        server_default="0",
    )
    allow_bucket_quota_management = Column(Boolean, default=None, nullable=True)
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

    storage_endpoint = relationship("StorageEndpoint", lazy="joined")

    user_links = relationship(
        "UserS3Account",
        back_populates="account",
        passive_deletes=True,
    )
    tag_links = relationship(
        "S3AccountTag",
        back_populates="account",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    deletion = relationship(
        "S3AccountDeletion",
        back_populates="account",
        cascade="all, delete-orphan",
        passive_deletes=True,
        uselist=False,
    )

    def effective_rgw_credentials(self) -> tuple[Optional[str], Optional[str]]:
        return self.rgw_access_key, self.rgw_secret_key

    def session_token(self) -> Optional[str]:
        return None


class S3AccountImportIntent(Base):
    """Durable intent for importing one existing RGW account."""

    __tablename__ = "s3_account_import_intents"
    __table_args__ = (
        UniqueConstraint(
            "rgw_account_id",
            name="uq_s3_account_import_intents_rgw_account",
        ),
        CheckConstraint(
            "credential_action IN ('reuse', 'create_root', 'create_key')",
            name="ck_s3_account_import_intents_credential_action",
        ),
        CheckConstraint(
            "phase IN ('prepared', 'creating', 'remote_created')",
            name="ck_s3_account_import_intents_phase",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    storage_endpoint_id = Column(
        Integer,
        ForeignKey("storage_endpoints.id"),
        nullable=False,
    )
    rgw_account_id = Column(String, nullable=False)
    rgw_tenant = Column(String, nullable=False, default="", server_default="")
    root_uid = Column(String, nullable=False)
    account_name = Column(String, nullable=False)
    requested_name = Column(String, nullable=True)
    requested_email = Column(String, nullable=True)
    credential_action = Column(String, nullable=False)
    access_key_id = Column(String, nullable=False)
    secret_access_key = Column(EncryptedString, nullable=False)
    phase = Column(String, nullable=False, default="prepared", server_default="prepared")
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)


class S3AccountDeletion(Base):
    """Durable checkpoints for destructive RGW account deletion."""

    __tablename__ = "s3_account_deletions"
    __table_args__ = (
        UniqueConstraint("account_id", name="uq_s3_account_deletions_account"),
    )

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(
        Integer,
        ForeignKey("s3_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    rgw_account_id = Column(String, nullable=False)
    rgw_user_uid = Column(String, nullable=False)
    rgw_tenant = Column(String, nullable=False, default="", server_default="")
    storage_endpoint_id = Column(Integer, nullable=False)
    iam_cleanup_completed = Column(Boolean, nullable=False, default=False, server_default="0")
    root_user_deleted = Column(Boolean, nullable=False, default=False, server_default="0")
    remote_account_deleted = Column(Boolean, nullable=False, default=False, server_default="0")
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    account = relationship("S3Account", back_populates="deletion")


class UserS3Account(Base):
    __tablename__ = "user_s3_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "account_id", name="uq_user_s3_account"),
        Index("ix_user_s3_accounts_account_user", "account_id", "user_id"),
        CheckConstraint(
            "manager_role IS NULL OR manager_role = 'account_administrator'",
            name="ck_user_s3_accounts_manager_role",
        ),
        CheckConstraint(
            "portal_role IS NULL OR portal_role IN ('portal_user', 'portal_manager')",
            name="ck_user_s3_accounts_portal_role",
        ),
        CheckConstraint(
            "manager_role IS NOT NULL OR portal_role IS NOT NULL OR browser_mode IS NOT NULL",
            name="ck_user_s3_accounts_has_role",
        ),
        CheckConstraint(
            "browser_mode IN ('portal', 'personal_iam', 'account_root')",
            name="ck_user_s3_accounts_browser_mode",
        ),
        CheckConstraint(
            "allow_manager_browser_data_access IS FALSE "
            "OR (manager_role IS NOT NULL AND manager_role = 'account_administrator')",
            name="ck_user_s3_accounts_manager_browser_role",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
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
    updated_at = Column(UTCDateTime(), default=utcnow, nullable=False)

    user = relationship(
        "User",
        back_populates="account_links",
    )
    account = relationship(
        "S3Account",
        back_populates="user_links",
    )


class AccountIAMUser(Base):
    __tablename__ = "account_iam_users"
    __table_args__ = (
        UniqueConstraint("user_id", "account_id", name="uq_account_iam_user"),
        UniqueConstraint("iam_user_id", name="uq_account_iam_user_id"),
        Index("ix_account_iam_users_account_user", "account_id", "user_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    account_id = Column(Integer, ForeignKey("s3_accounts.id"), nullable=False)
    iam_user_id = Column(String, nullable=False)
    iam_username = Column(String, nullable=True)
    active_access_key = Column(String, nullable=True)
    active_secret_key = Column(EncryptedString, nullable=True)
    storage_space_bucket_policies_synced = Column(
        Boolean,
        default=True,
        server_default="1",
        nullable=False,
    )
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
