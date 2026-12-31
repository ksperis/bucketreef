# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from .base import Base


class PortalStorageSpaceMetadata(Base):
    __tablename__ = "portal_storage_space_metadata"
    __table_args__ = (
        UniqueConstraint("account_id", "bucket_name", name="uq_portal_storage_space_metadata_account_bucket"),
        CheckConstraint(
            "(visibility = 'private' AND share_scope = 'restricted' AND account_member_role IS NULL) OR "
            "(visibility = 'shared' AND ("
            "(share_scope = 'restricted' AND account_member_role IS NULL) OR "
            "(share_scope = 'account' AND account_member_role IS NOT NULL "
            "AND account_member_role IN ('Viewer', 'Editor'))"
            "))",
            name="ck_portal_storage_space_metadata_canonical_sharing",
        ),
        CheckConstraint(
            "origin IN ('portal_generic', 'portal_named', 'imported')",
            name="ck_portal_storage_space_metadata_origin",
        ),
        CheckConstraint(
            "(visibility = 'private' AND owner_user_id IS NOT NULL) OR "
            "(visibility = 'shared' AND owner_user_id IS NULL)",
            name="ck_portal_storage_space_metadata_private_owner",
        ),
        Index("ix_portal_storage_space_metadata_account", "account_id"),
        Index("ix_portal_storage_space_metadata_owner_user", "owner_user_id"),
    )

    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("s3_accounts.id", ondelete="CASCADE"), nullable=False)
    bucket_name = Column(String, nullable=False)
    display_name = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    visibility = Column(String, nullable=False, default="private")
    share_scope = Column(String, nullable=False, default="restricted")
    account_member_role = Column(String, nullable=True)
    project_key = Column(String, nullable=True)
    dataset_label = Column(String, nullable=True)
    origin = Column(String, nullable=False, default="imported")
    name_editable = Column(Boolean, nullable=False, default=False)
    archived_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    account = relationship("S3Account")
    owner_user = relationship("User")
    grants = relationship(
        "PortalStorageSpaceGrant",
        back_populates="storage_space",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class PortalStorageSpaceGrant(Base):
    __tablename__ = "portal_storage_space_grants"
    __table_args__ = (
        UniqueConstraint(
            "storage_space_metadata_id",
            "user_id",
            name="uq_portal_storage_space_grants_space_user",
        ),
        CheckConstraint(
            "role IN ('Viewer', 'Editor')",
            name="ck_portal_storage_space_grants_role",
        ),
        Index("ix_portal_storage_space_grants_space", "storage_space_metadata_id"),
        Index("ix_portal_storage_space_grants_user", "user_id"),
    )

    id = Column(Integer, primary_key=True)
    storage_space_metadata_id = Column(
        Integer,
        ForeignKey("portal_storage_space_metadata.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role = Column(String, nullable=False)
    created_by_user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    storage_space = relationship("PortalStorageSpaceMetadata", back_populates="grants")
    user = relationship("User", foreign_keys=[user_id])


class PortalStorageSpaceCreationIntent(Base):
    """Durable recovery journal for an interrupted Storage Space creation.

    The intent is written before the first remote effect and each step is
    confirmed afterwards, so a crash can never leave an untraceable bucket:
    the next creation attempt for the account recovers the pending intents
    first. No credential is ever stored here; the remote identity is rebuilt
    from the account at recovery time. ``created_by_user_id`` intentionally
    carries no foreign key so recovery survives UI-user deletion, like
    ``portal_iam_revocations``.
    """

    __tablename__ = "portal_storage_space_creation_intents"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "bucket_name",
            name="uq_portal_storage_space_creation_intent_account_bucket",
        ),
    )

    id = Column(Integer, primary_key=True)
    account_id = Column(
        Integer,
        ForeignKey("s3_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_by_user_id = Column(Integer, nullable=False)
    bucket_name = Column(String, nullable=False)
    # Secret-free snapshot of the creation request, for operator visibility.
    request = Column(JSON, nullable=False)
    # Confirmed steps: bucket_created, metadata_id, projection_confirmed.
    steps = Column(JSON, nullable=False)
    cleanup_error = Column(Text, nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)


class PortalPublicLink(Base):
    __tablename__ = "portal_public_links"
    __table_args__ = (
        UniqueConstraint("token", name="uq_portal_public_links_token"),
        Index("ix_portal_public_links_account_bucket", "account_id", "bucket_name"),
        Index("ix_portal_public_links_storage_space", "storage_space_metadata_id"),
        Index("ix_portal_public_links_expires", "expires_at"),
    )

    id = Column(Integer, primary_key=True)
    token = Column(String, nullable=False)
    account_id = Column(Integer, ForeignKey("s3_accounts.id", ondelete="CASCADE"), nullable=False)
    bucket_name = Column(String, nullable=False)
    # Persisted Storage Space identity anchoring this grant. Publication derives
    # every identifier from the referenced metadata row, so a link can never be
    # anchored to a space that vanished, got archived, or diverges from the
    # published target. Historical rows whose reference cannot be verified keep
    # NULL and stay permanently inactive, even when a re-imported bucket matches
    # the stored name again. SET NULL keeps the revoked receipt after the space
    # is deleted.
    storage_space_metadata_id = Column(
        Integer,
        ForeignKey("portal_storage_space_metadata.id", ondelete="SET NULL"),
        nullable=True,
    )
    object_key = Column(Text, nullable=False)
    label = Column(String, nullable=True)
    created_by_user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_email = Column(String, nullable=True)
    expires_at = Column(UTCDateTime(), nullable=True)
    revoked_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)

    account = relationship("S3Account")


class PortalExternalAccessCredential(Base):
    __tablename__ = "portal_external_access_credentials"
    __table_args__ = (
        UniqueConstraint("iam_username", name="uq_portal_external_access_credentials_iam_username"),
        UniqueConstraint("access_key_id", name="uq_portal_external_access_credentials_access_key"),
        CheckConstraint(
            "permission IN ('read_only', 'read_write')",
            name="ck_portal_external_access_credentials_permission",
        ),
        CheckConstraint(
            "status IN ('Active', 'Inactive', 'RevocationPending')",
            name="ck_portal_external_access_credentials_status",
        ),
        Index("ix_portal_external_access_credentials_account", "account_id"),
        Index("ix_portal_external_access_credentials_space", "storage_space_metadata_id"),
        Index("ix_portal_external_access_credentials_creator", "created_by_user_id"),
        Index("ix_portal_external_access_credentials_revoked", "revoked_at"),
    )

    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("s3_accounts.id", ondelete="CASCADE"), nullable=False)
    storage_space_metadata_id = Column(
        Integer,
        ForeignKey("portal_storage_space_metadata.id", ondelete="CASCADE"),
        nullable=False,
    )
    bucket_name = Column(String, nullable=False)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    external_email = Column(String, nullable=False)
    permission = Column(String, nullable=False)
    iam_user_id = Column(String, nullable=True)
    iam_username = Column(String, nullable=False)
    access_key_id = Column(String, nullable=False)
    status = Column(String, nullable=False, default="Active", server_default="Active")
    revoked_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)

    account = relationship("S3Account")
    storage_space = relationship("PortalStorageSpaceMetadata")


class PortalExternalAccessCredentialIntent(Base):
    """Durable recovery journal for an interrupted external credential creation.

    The intent is written before the first remote IAM effect and each step is
    confirmed afterwards, so a crash can never leave an untraceable IAM
    identity or access key: the next external credential creation for the
    account reconciles the pending intents first. The journal stores non-secret
    identifiers only — the one-time secret is never persisted here, and a
    staged-but-unpublished credential (whose secret was lost with the
    interrupted response) is cleaned up before a new issuance.
    ``created_by_user_id`` intentionally carries no foreign key so recovery
    survives UI-user deletion, like ``portal_iam_revocations``.
    """

    __tablename__ = "portal_external_access_credential_intents"
    __table_args__ = (
        Index("ix_portal_external_access_credential_intents_account", "account_id"),
    )

    id = Column(Integer, primary_key=True)
    account_id = Column(
        Integer,
        ForeignKey("s3_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Plain identifiers, never foreign keys: the journal must outlive the
    # storage space and the creating user so recovery can clean the remote
    # state the interrupted attempt left behind.
    storage_space_metadata_id = Column(Integer, nullable=False)
    created_by_user_id = Column(Integer, nullable=False)
    external_email = Column(String, nullable=False)
    permission = Column(String, nullable=False)
    iam_username = Column(String, nullable=False)
    # Confirmed steps: identity_created, policy_applied, access_key_id,
    # credential_id, projection_confirmed.
    steps = Column(JSON, nullable=False)
    cleanup_error = Column(Text, nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at = Column(UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False)


class PortalIAMRevocation(Base):
    """Durable cleanup intent for a removed Portal IAM identity."""

    __tablename__ = "portal_iam_revocations"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "account_id",
            name="uq_portal_iam_revocations_user_account",
        ),
        Index("ix_portal_iam_revocations_account", "account_id"),
        Index("ix_portal_iam_revocations_user", "user_id"),
    )

    id = Column(Integer, primary_key=True)
    # Intentionally no FK to users: revocation cleanup must survive UI-user deletion.
    user_id = Column(Integer, nullable=False)
    account_id = Column(
        Integer,
        ForeignKey("s3_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    iam_user_id = Column(String, nullable=False)
    iam_username = Column(String, nullable=True)
    created_at = Column(UTCDateTime(), default=utcnow, nullable=False)

    account = relationship("S3Account")
