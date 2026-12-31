# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple
from urllib.parse import quote, urlparse

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import PortalAccountRole, is_admin_ui_role
from app.core.domain_errors import AvatarNotFoundError
from app.db import (
    PortalStorageSpaceMetadata,
    UiAsset,
    UiGroup,
    UiGroupS3Account,
    User,
    UserS3Account,
    UserUiGroup,
)
from app.models.portal_storage_spaces import (
    PortalStorageSpaceIcon,
    PortalStorageSpaceIconPreset,
    PortalStorageSpaceIconSource,
)
from app.models.ui_group import UiGroupAvatar, UiGroupAvatarIcon, UiGroupAvatarSource
from app.models.user import UserAvatar, UserAvatarPreference
from app.services.avatar_image_service import (
    ALLOWED_AVATAR_CONTENT_TYPES,
    validate_avatar_image,
)
from app.services.portal.exceptions import PortalNotFoundError
from app.utils.time import utcnow


PORTAL_ACCOUNT_ROLES = {
    PortalAccountRole.PORTAL_USER.value,
    PortalAccountRole.PORTAL_MANAGER.value,
}

GROUP_AVATAR_ICONS = {"users", "building", "shield", "briefcase", "academic"}
STORAGE_SPACE_ICON_PRESETS = {"bucket", "folder", "archive", "database", "media"}

OWNER_USER = "user"
OWNER_UI_GROUP = "ui_group"
OWNER_STORAGE_SPACE = "storage_space"
ASSET_AVATAR = "avatar"
ASSET_ICON = "icon"

# Each historical owner_kind maps 1:1 to its exclusive concrete owner column.
_OWNER_ID_COLUMNS = {
    OWNER_USER: UiAsset.owner_user_id,
    OWNER_UI_GROUP: UiAsset.owner_ui_group_id,
    OWNER_STORAGE_SPACE: UiAsset.owner_storage_space_id,
}


def _remote_picture_url(value: object) -> str | None:
    candidate = str(value or "").strip()
    if not candidate:
        return None
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return candidate


def _avatar_initials(user: User) -> str:
    label = str(user.full_name or "").strip()
    if label:
        parts = [part for part in re.split(r"[^\w]+", label, flags=re.UNICODE) if part]
        if len(parts) >= 2:
            return f"{parts[0][0]}{parts[-1][0]}".upper()
        if parts:
            return parts[0][:2].upper()
    local_part = str(user.email or "user").split("@", 1)[0]
    email_parts = [part for part in re.split(r"[^\w]+", local_part, flags=re.UNICODE) if part]
    if len(email_parts) >= 2:
        return f"{email_parts[0][0]}{email_parts[-1][0]}".upper()
    return (email_parts[0][:2] if email_parts else "U").upper()


def _group_initials(name: str) -> str:
    parts = [part for part in re.split(r"[^\w]+", str(name or "").strip(), flags=re.UNICODE) if part]
    if len(parts) >= 2:
        return f"{parts[0][0]}{parts[-1][0]}".upper()
    if parts:
        return parts[0][:2].upper()
    return "GR"


def _gravatar_url(email: str) -> str:
    normalized = str(email or "").strip().lower().encode("utf-8")
    digest = hashlib.sha256(normalized).hexdigest()
    return f"https://gravatar.com/avatar/{digest}?s=160&d=404&r=g"


def _asset_query(owner_kind: str, owner_id: int, asset_kind: str):
    return select(UiAsset).where(
        _OWNER_ID_COLUMNS[owner_kind] == owner_id,
        UiAsset.asset_kind == asset_kind,
    )


class _AssetMeta(NamedTuple):
    """Descriptor projection of an asset row without its image bytes."""

    owner_id: int
    source: str
    preset: str | None
    content_type: str | None
    updated_at: datetime | None
    has_content: bool


def _asset_meta_select(owner_kind: str, asset_kind: str, owner_filter):
    """Project the descriptor fields; the usable-image presence is computed in
    SQL so listing queries never transfer the stored image bytes."""
    column = _OWNER_ID_COLUMNS[owner_kind]
    return select(
        column.label("owner_id"),
        UiAsset.source,
        UiAsset.preset,
        UiAsset.content_type,
        UiAsset.updated_at,
        (UiAsset.content.isnot(None) & (func.length(UiAsset.content) > 0)).label(
            "has_content"
        ),
    ).where(owner_filter, UiAsset.asset_kind == asset_kind)


class AssetService:
    """Single persistence mechanism for user, group and storage-space assets.

    User avatars, UI group avatars and Portal storage space icons used to live
    in three parallel column sets with three services. They now share the
    ``ui_assets`` table, keyed by one exclusive concrete owner column and the
    ``asset_kind`` bound to that owner.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def _asset(
        self,
        owner_kind: str,
        owner_id: int,
        asset_kind: str,
    ) -> UiAsset | None:
        return self.db.scalars(_asset_query(owner_kind, owner_id, asset_kind)).first()

    @staticmethod
    def _to_asset_meta(row) -> _AssetMeta:
        return _AssetMeta(
            owner_id=int(row.owner_id),
            source=str(row.source),
            preset=row.preset,
            content_type=row.content_type,
            updated_at=row.updated_at,
            has_content=bool(row.has_content),
        )

    def _asset_meta(
        self,
        owner_kind: str,
        owner_id: int,
        asset_kind: str,
    ) -> _AssetMeta | None:
        row = self.db.execute(
            _asset_meta_select(
                owner_kind,
                asset_kind,
                _OWNER_ID_COLUMNS[owner_kind] == owner_id,
            )
        ).first()
        return self._to_asset_meta(row) if row is not None else None

    def _assets_meta_by_owner(
        self,
        owner_kind: str,
        asset_kind: str,
        owner_ids: Sequence[int],
    ) -> dict[int, _AssetMeta]:
        if not owner_ids:
            return {}
        rows = self.db.execute(
            _asset_meta_select(
                owner_kind,
                asset_kind,
                _OWNER_ID_COLUMNS[owner_kind].in_(owner_ids),
            )
        ).all()
        return {meta.owner_id: meta for meta in map(self._to_asset_meta, rows)}

    # ------------------------------------------------------------------
    # User avatars
    # ------------------------------------------------------------------

    def user_avatar_descriptor(self, user: User) -> UserAvatar:
        meta = self._asset_meta(OWNER_USER, int(user.id), ASSET_AVATAR)
        return self._build_user_avatar_descriptor(user, meta)

    def user_avatar_descriptors(self, users: Sequence[User]) -> dict[int, UserAvatar]:
        owners = [(int(user.id), user) for user in users if user.id is not None]
        metas = self._assets_meta_by_owner(
            OWNER_USER, ASSET_AVATAR, [owner_id for owner_id, _ in owners]
        )
        return {
            owner_id: self._build_user_avatar_descriptor(user, metas.get(owner_id))
            for owner_id, user in owners
        }

    def _build_user_avatar_descriptor(self, user: User, meta: _AssetMeta | None) -> UserAvatar:
        preference = meta.source if meta is not None else "auto"
        updated_at = meta.updated_at if meta is not None else None
        initials = _avatar_initials(user)
        uploaded_available = bool(
            meta is not None
            and meta.has_content
            and meta.content_type in ALLOWED_AVATAR_CONTENT_TYPES
        )
        provider_url = _remote_picture_url(user.picture_url)

        if preference == "initials":
            return UserAvatar(
                preference="initials",
                source="initials",
                url=None,
                initials=initials,
                updated_at=updated_at,
            )
        if preference == "gravatar":
            return UserAvatar(
                preference="gravatar",
                source="gravatar",
                url=_gravatar_url(user.email),
                initials=initials,
                updated_at=updated_at,
            )
        if preference == "uploaded" and uploaded_available:
            return self._uploaded_user_descriptor(
                user,
                preference="uploaded",
                initials=initials,
                meta=meta,
            )
        if preference == "auto" and uploaded_available:
            return self._uploaded_user_descriptor(
                user,
                preference="auto",
                initials=initials,
                meta=meta,
            )
        if preference == "auto" and provider_url:
            return UserAvatar(
                preference="auto",
                source="provider",
                url=provider_url,
                initials=initials,
                updated_at=updated_at,
            )
        return UserAvatar(
            preference="auto" if preference == "uploaded" else preference,
            source="gravatar",
            url=_gravatar_url(user.email),
            initials=initials,
            updated_at=updated_at,
        )

    def _uploaded_user_descriptor(
        self,
        user: User,
        *,
        preference: UserAvatarPreference,
        initials: str,
        meta: _AssetMeta | None,
    ) -> UserAvatar:
        version = int(meta.updated_at.timestamp()) if meta is not None and meta.updated_at else 0
        return UserAvatar(
            preference=preference,
            source="uploaded",
            url=f"/users/{user.id}/avatar?v={version}",
            initials=initials,
            updated_at=meta.updated_at if meta is not None else None,
        )

    def set_user_avatar_preference(self, user: User, preference: UserAvatarPreference) -> None:
        user_id = int(user.id)
        asset = self._asset(OWNER_USER, user_id, ASSET_AVATAR)
        if preference == "uploaded" and not (asset is not None and asset.content):
            raise ValueError("Upload a profile image before selecting it.")
        if asset is None:
            asset = UiAsset(owner_user_id=user_id, asset_kind=ASSET_AVATAR)
            self.db.add(asset)
        asset.source = preference

    def store_user_avatar_image(self, user: User, payload: bytes, content_type: str | None) -> str:
        user_id = int(user.id)
        normalized_content_type = validate_avatar_image(payload, content_type)
        updated_at = utcnow()

        def persist(write_db: Session) -> None:
            target = write_db.get(User, user_id)
            if target is None:
                raise ValueError("User does not exist")
            asset = write_db.scalars(
                _asset_query(OWNER_USER, user_id, ASSET_AVATAR)
            ).first()
            if asset is None:
                asset = UiAsset(owner_user_id=user_id, asset_kind=ASSET_AVATAR)
                write_db.add(asset)
            asset.content = payload
            asset.content_type = normalized_content_type
            asset.updated_at = updated_at
            asset.source = "uploaded"

        run_replayable_db_unit(self.db, persist)
        self.db.get(User, user_id, populate_existing=True)
        return normalized_content_type

    def remove_user_avatar_image(self, user: User) -> None:
        user_id = int(user.id)
        updated_at = utcnow()

        def persist(write_db: Session) -> None:
            target = write_db.get(User, user_id)
            if target is None:
                raise ValueError("User does not exist")
            asset = write_db.scalars(
                _asset_query(OWNER_USER, user_id, ASSET_AVATAR)
            ).first()
            if asset is None:
                asset = UiAsset(owner_user_id=user_id, asset_kind=ASSET_AVATAR)
                write_db.add(asset)
            asset.content = None
            asset.content_type = None
            asset.updated_at = updated_at
            if asset.source == "uploaded":
                asset.source = "auto"

        run_replayable_db_unit(self.db, persist)
        self.db.get(User, user_id, populate_existing=True)

    def user_avatar_image_for_viewer(self, viewer: User, target_user_id: int) -> tuple[bytes, str, str]:
        target = self.db.scalars(
            select(User).where(User.id == target_user_id, User.is_active.is_(True))
        ).first()
        asset = (
            self._asset(OWNER_USER, int(target.id), ASSET_AVATAR)
            if target is not None
            else None
        )
        if (
            asset is None
            or not asset.content
            or asset.content_type not in ALLOWED_AVATAR_CONTENT_TYPES
        ):
            raise AvatarNotFoundError("Avatar not found.")
        if not self._can_view(viewer, target):
            raise AvatarNotFoundError("Avatar not found.")
        version = str(int(asset.updated_at.timestamp()) if asset.updated_at else 0)
        return bytes(asset.content), str(asset.content_type), version

    def _can_view(self, viewer: User, target: User) -> bool:
        if viewer.id == target.id or is_admin_ui_role(viewer.role):
            return True
        return bool(self._portal_account_ids(viewer.id) & self._portal_account_ids(target.id))

    def _portal_account_ids(self, user_id: int) -> set[int]:
        direct_account_ids = self.db.scalars(
            select(UserS3Account.account_id).where(
                UserS3Account.user_id == user_id,
                UserS3Account.portal_role.in_(PORTAL_ACCOUNT_ROLES),
            )
        ).all()
        group_account_ids = self.db.scalars(
            select(UiGroupS3Account.account_id)
            .join(UserUiGroup, UserUiGroup.group_id == UiGroupS3Account.group_id)
            .where(
                UserUiGroup.user_id == user_id,
                UiGroupS3Account.portal_role.in_(PORTAL_ACCOUNT_ROLES),
            )
        ).all()
        return {*direct_account_ids, *group_account_ids}

    # ------------------------------------------------------------------
    # UI group avatars
    # ------------------------------------------------------------------

    def group_avatar_descriptor(self, group: UiGroup) -> UiGroupAvatar:
        meta = self._asset_meta(OWNER_UI_GROUP, int(group.id), ASSET_AVATAR)
        return self._build_group_avatar_descriptor(group, meta)

    def group_avatar_descriptors(self, groups: Sequence[UiGroup]) -> dict[int, UiGroupAvatar]:
        owners = [(int(group.id), group) for group in groups if group.id is not None]
        metas = self._assets_meta_by_owner(
            OWNER_UI_GROUP, ASSET_AVATAR, [owner_id for owner_id, _ in owners]
        )
        return {
            owner_id: self._build_group_avatar_descriptor(group, metas.get(owner_id))
            for owner_id, group in owners
        }

    def _build_group_avatar_descriptor(self, group: UiGroup, meta: _AssetMeta | None) -> UiGroupAvatar:
        source = meta.source if meta is not None else "initials"
        updated_at = meta.updated_at if meta is not None else None
        initials = _group_initials(group.name)
        if (
            source == "uploaded"
            and meta is not None
            and meta.has_content
            and meta.content_type in ALLOWED_AVATAR_CONTENT_TYPES
        ):
            version = int(updated_at.timestamp()) if updated_at else 0
            return UiGroupAvatar(
                source="uploaded",
                initials=initials,
                icon=None,
                url=f"/admin/groups/{group.id}/avatar?v={version}",
                updated_at=updated_at,
            )
        icon = str((meta.preset if meta is not None else None) or "")
        if source == "preset" and icon in GROUP_AVATAR_ICONS:
            return UiGroupAvatar(
                source="preset",
                initials=initials,
                icon=icon,
                url=None,
                updated_at=updated_at,
            )
        return UiGroupAvatar(
            source="initials",
            initials=initials,
            icon=None,
            url=None,
            updated_at=updated_at,
        )

    def group_avatar_choice(
        self,
        group: UiGroup,
    ) -> tuple[UiGroupAvatarSource, UiGroupAvatarIcon | None]:
        meta = self._asset_meta(OWNER_UI_GROUP, int(group.id), ASSET_AVATAR)
        if meta is None:
            return "initials", None
        preset = str(meta.preset) if meta.preset else None
        return meta.source, preset  # type: ignore[return-value]

    def set_group_avatar_choice(
        self,
        group: UiGroup,
        source: UiGroupAvatarSource,
        icon: UiGroupAvatarIcon | None,
    ) -> None:
        group_id = int(group.id)
        asset = self._asset(OWNER_UI_GROUP, group_id, ASSET_AVATAR)
        if source == "uploaded" and not (asset is not None and asset.content):
            raise ValueError("Upload a group image before selecting it.")
        if source == "preset" and icon not in GROUP_AVATAR_ICONS:
            raise ValueError("Select a valid group pictogram.")
        if asset is None:
            asset = UiAsset(owner_ui_group_id=group_id, asset_kind=ASSET_AVATAR)
            self.db.add(asset)
        asset.preset = icon if source == "preset" else None
        asset.source = source
        asset.updated_at = utcnow()

    def store_group_avatar_image(self, group: UiGroup, payload: bytes, content_type: str | None) -> str:
        group_id = int(group.id)
        normalized_content_type = validate_avatar_image(payload, content_type)
        updated_at = utcnow()

        def persist(write_db: Session) -> None:
            target = write_db.get(UiGroup, group_id)
            if target is None:
                raise ValueError("UI group does not exist")
            asset = write_db.scalars(
                _asset_query(OWNER_UI_GROUP, group_id, ASSET_AVATAR)
            ).first()
            if asset is None:
                asset = UiAsset(owner_ui_group_id=group_id, asset_kind=ASSET_AVATAR)
                write_db.add(asset)
            asset.content = payload
            asset.content_type = normalized_content_type
            asset.updated_at = updated_at
            asset.source = "uploaded"

        run_replayable_db_unit(self.db, persist)
        self.db.get(UiGroup, group_id, populate_existing=True)
        return normalized_content_type

    def remove_group_avatar_image(self, group: UiGroup) -> None:
        group_id = int(group.id)
        updated_at = utcnow()

        def persist(write_db: Session) -> None:
            target = write_db.get(UiGroup, group_id)
            if target is None:
                raise ValueError("UI group does not exist")
            asset = write_db.scalars(
                _asset_query(OWNER_UI_GROUP, group_id, ASSET_AVATAR)
            ).first()
            if asset is None:
                asset = UiAsset(owner_ui_group_id=group_id, asset_kind=ASSET_AVATAR)
                write_db.add(asset)
            asset.content = None
            asset.content_type = None
            asset.updated_at = updated_at
            if asset.source == "uploaded":
                asset.source = "initials"

        run_replayable_db_unit(self.db, persist)
        self.db.get(UiGroup, group_id, populate_existing=True)

    def group_avatar_image(self, group_id: int) -> tuple[bytes, str, str]:
        asset = self._asset(OWNER_UI_GROUP, int(group_id), ASSET_AVATAR)
        if (
            asset is None
            or not asset.content
            or asset.content_type not in ALLOWED_AVATAR_CONTENT_TYPES
        ):
            raise AvatarNotFoundError("Group avatar not found.")
        version = str(int(asset.updated_at.timestamp()) if asset.updated_at else 0)
        return bytes(asset.content), str(asset.content_type), version

    # ------------------------------------------------------------------
    # Storage space icons
    # ------------------------------------------------------------------

    def storage_space_icon_descriptor(
        self,
        metadata: PortalStorageSpaceMetadata | None,
    ) -> PortalStorageSpaceIcon:
        if metadata is None:
            return self._build_storage_space_icon_descriptor(None, None)
        meta = self._asset_meta(OWNER_STORAGE_SPACE, int(metadata.id), ASSET_ICON)
        return self._build_storage_space_icon_descriptor(metadata, meta)

    def storage_space_icon_descriptors(
        self,
        metadata_rows: Sequence[PortalStorageSpaceMetadata],
    ) -> dict[int, PortalStorageSpaceIcon]:
        owners = [
            (int(row.id), row) for row in metadata_rows if getattr(row, "id", None) is not None
        ]
        metas = self._assets_meta_by_owner(
            OWNER_STORAGE_SPACE, ASSET_ICON, [owner_id for owner_id, _ in owners]
        )
        return {
            owner_id: self._build_storage_space_icon_descriptor(row, metas.get(owner_id))
            for owner_id, row in owners
        }

    def _build_storage_space_icon_descriptor(
        self,
        metadata: PortalStorageSpaceMetadata | None,
        meta: _AssetMeta | None,
    ) -> PortalStorageSpaceIcon:
        if metadata is None:
            return PortalStorageSpaceIcon(
                source="preset",
                preset="bucket",
                url=None,
                updated_at=None,
            )
        updated_at = meta.updated_at if meta is not None else None
        source = meta.source if meta is not None else "preset"
        if (
            source == "uploaded"
            and meta is not None
            and meta.has_content
            and meta.content_type in ALLOWED_AVATAR_CONTENT_TYPES
        ):
            version = int(updated_at.timestamp() * 1_000_000) if updated_at else 0
            encoded_space_id = quote(metadata.bucket_name, safe="")
            return PortalStorageSpaceIcon(
                source="uploaded",
                preset=None,
                url=(
                    f"/portal/storage-spaces/{encoded_space_id}/icon/image"
                    f"?account_id={metadata.account_id}&v={version}"
                ),
                updated_at=updated_at,
            )
        preset = str(meta.preset) if meta is not None and meta.preset else "bucket"
        return PortalStorageSpaceIcon(
            source="preset",
            preset=preset,
            url=None,
            updated_at=updated_at,
        )

    def set_storage_space_icon_choice(
        self,
        metadata_id: int,
        *,
        source: PortalStorageSpaceIconSource,
        preset: PortalStorageSpaceIconPreset | None = None,
    ) -> PortalStorageSpaceIcon:
        updated_at = utcnow()

        def persist_choice(write_db: Session) -> None:
            current_metadata = write_db.get(PortalStorageSpaceMetadata, metadata_id)
            if current_metadata is None:
                raise PortalNotFoundError("Storage space icon not found or not allowed.")
            asset = write_db.scalars(
                _asset_query(OWNER_STORAGE_SPACE, metadata_id, ASSET_ICON)
            ).first()
            if source == "uploaded":
                if asset is None or not asset.content:
                    raise ValueError("Upload a Storage Space image before selecting it.")
            else:
                if asset is None:
                    asset = UiAsset(
                        owner_storage_space_id=metadata_id,
                        asset_kind=ASSET_ICON,
                    )
                    write_db.add(asset)
                asset.preset = preset
            asset.source = source
            asset.updated_at = updated_at

        run_replayable_db_unit(self.db, persist_choice)
        metadata = self.db.get(PortalStorageSpaceMetadata, metadata_id)
        if metadata is None:
            raise PortalNotFoundError("Storage space icon not found or not allowed.")
        return self.storage_space_icon_descriptor(metadata)

    def store_storage_space_icon_image(
        self,
        metadata_id: int,
        payload: bytes,
        content_type: str | None,
    ) -> PortalStorageSpaceIcon:
        detected_type = validate_avatar_image(payload, content_type)
        updated_at = utcnow()

        def persist_image(write_db: Session) -> None:
            current_metadata = write_db.get(PortalStorageSpaceMetadata, metadata_id)
            if current_metadata is None:
                raise PortalNotFoundError("Storage space icon not found or not allowed.")
            asset = write_db.scalars(
                _asset_query(OWNER_STORAGE_SPACE, metadata_id, ASSET_ICON)
            ).first()
            if asset is None:
                asset = UiAsset(
                    owner_storage_space_id=metadata_id,
                    asset_kind=ASSET_ICON,
                )
                write_db.add(asset)
            asset.content = payload
            asset.content_type = detected_type
            asset.source = "uploaded"
            asset.updated_at = updated_at

        run_replayable_db_unit(self.db, persist_image)
        metadata = self.db.get(PortalStorageSpaceMetadata, metadata_id)
        if metadata is None:
            raise PortalNotFoundError("Storage space icon not found or not allowed.")
        return self.storage_space_icon_descriptor(metadata)

    def remove_storage_space_icon_image(self, metadata_id: int) -> PortalStorageSpaceIcon:
        updated_at = utcnow()

        def remove_image(write_db: Session) -> None:
            current_metadata = write_db.get(PortalStorageSpaceMetadata, metadata_id)
            if current_metadata is None:
                raise PortalNotFoundError("Storage space icon not found or not allowed.")
            asset = write_db.scalars(
                _asset_query(OWNER_STORAGE_SPACE, metadata_id, ASSET_ICON)
            ).first()
            if asset is None:
                asset = UiAsset(
                    owner_storage_space_id=metadata_id,
                    asset_kind=ASSET_ICON,
                )
                write_db.add(asset)
            asset.content = None
            asset.content_type = None
            asset.source = "preset"
            asset.updated_at = updated_at

        run_replayable_db_unit(self.db, remove_image)
        metadata = self.db.get(PortalStorageSpaceMetadata, metadata_id)
        if metadata is None:
            raise PortalNotFoundError("Storage space icon not found or not allowed.")
        return self.storage_space_icon_descriptor(metadata)

    def storage_space_icon_image(self, metadata_id: int) -> tuple[bytes, str, str]:
        asset = self._asset(OWNER_STORAGE_SPACE, int(metadata_id), ASSET_ICON)
        if (
            asset is None
            or not asset.content
            or asset.content_type not in ALLOWED_AVATAR_CONTENT_TYPES
        ):
            raise PortalNotFoundError("Storage space icon not found or not allowed.")
        version = str(
            int(asset.updated_at.timestamp() * 1_000_000) if asset.updated_at else 0
        )
        return bytes(asset.content), str(asset.content_type), version