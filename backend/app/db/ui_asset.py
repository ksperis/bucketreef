# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from app.db.utc_datetime import UTCDateTime
from app.utils.time import utcnow

from sqlalchemy import CheckConstraint, Column, Integer, LargeBinary, String, UniqueConstraint

from .base import Base


class UiAsset(Base):
    __tablename__ = "ui_assets"
    __table_args__ = (
        CheckConstraint(
            "owner_kind IN ('user', 'ui_group', 'storage_space')",
            name="ck_ui_assets_owner_kind",
        ),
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
        UniqueConstraint(
            "owner_kind",
            "owner_id",
            "asset_kind",
            name="uq_ui_assets_owner_asset",
        ),
    )

    id = Column(Integer, primary_key=True)
    owner_kind = Column(String, nullable=False)
    owner_id = Column(Integer, nullable=False)
    asset_kind = Column(String, nullable=False)
    source = Column(String, nullable=False, default="auto", server_default="auto")
    preset = Column(String, nullable=True)
    content = Column(LargeBinary, nullable=True)
    content_type = Column(String, nullable=True)
    updated_at = Column(UTCDateTime(), nullable=True)
    created_at = Column(UTCDateTime(), nullable=False, default=utcnow)