# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow

from sqlalchemy import CheckConstraint, Column, ForeignKey, Integer, LargeBinary, String, UniqueConstraint

from .base import Base


class UiAsset(Base):
    __tablename__ = "ui_assets"
    __table_args__ = (
        CheckConstraint(
            "asset_kind IN ('avatar', 'icon')",
            name="ck_ui_assets_asset_kind",
        ),
        CheckConstraint(
            "source IN ('auto', 'uploaded', 'gravatar', 'initials', 'preset')",
            name="ck_ui_assets_source",
        ),
        CheckConstraint(
            "preset IS NULL OR preset IN ("
            "'users', 'building', 'shield', 'briefcase', 'academic', "
            "'bucket', 'folder', 'archive', 'database', 'media'"
            ")",
            name="ck_ui_assets_preset",
        ),
        CheckConstraint(
            "content_type IS NULL OR content_type IN ('image/jpeg', 'image/png')",
            name="ck_ui_assets_content_type",
        ),
        CheckConstraint(
            "(CASE WHEN owner_user_id IS NOT NULL THEN 1 ELSE 0 END"
            " + CASE WHEN owner_ui_group_id IS NOT NULL THEN 1 ELSE 0 END"
            " + CASE WHEN owner_storage_space_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
            name="ck_ui_assets_owner_single",
        ),
        CheckConstraint(
            "((owner_user_id IS NOT NULL OR owner_ui_group_id IS NOT NULL)"
            " AND asset_kind = 'avatar')"
            " OR (owner_storage_space_id IS NOT NULL AND asset_kind = 'icon')",
            name="ck_ui_assets_owner_asset_pair",
        ),
        UniqueConstraint("owner_user_id", name="uq_ui_assets_owner_user"),
        UniqueConstraint("owner_ui_group_id", name="uq_ui_assets_owner_ui_group"),
        UniqueConstraint("owner_storage_space_id", name="uq_ui_assets_owner_storage_space"),
    )

    id = Column(Integer, primary_key=True)
    # Exactly one owner column is set; each cascades the asset with its owner
    # row. The historical owner_kind value maps 1:1 to the column suffix, and
    # the pair check binds each owner to its only asset kind.
    owner_user_id = Column(
        Integer,
        ForeignKey("users.id", name="fk_ui_assets_owner_user_id", ondelete="CASCADE"),
        nullable=True,
    )
    owner_ui_group_id = Column(
        Integer,
        ForeignKey("ui_groups.id", name="fk_ui_assets_owner_ui_group_id", ondelete="CASCADE"),
        nullable=True,
    )
    owner_storage_space_id = Column(
        Integer,
        ForeignKey(
            "portal_storage_space_metadata.id",
            name="fk_ui_assets_owner_storage_space_id",
            ondelete="CASCADE",
        ),
        nullable=True,
    )
    asset_kind = Column(String, nullable=False)
    source = Column(String, nullable=False, default="auto", server_default="auto")
    preset = Column(String, nullable=True)
    content = Column(LargeBinary, nullable=True)
    content_type = Column(String, nullable=True)
    updated_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)