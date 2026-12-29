# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.domain_enums import PortalAccountRole
from app.db import PortalStorageSpaceMetadata, User
from app.models.portal_storage_spaces import (
    PortalStorageSpaceIcon,
    PortalStorageSpaceIconPreset,
    PortalStorageSpaceIconSource,
)
from app.services.asset_service import STORAGE_SPACE_ICON_PRESETS, AssetService
from app.services.portal.exceptions import PortalForbiddenError, PortalNotFoundError

if TYPE_CHECKING:
    from app.services.access_context_contracts import AccountAccess


class PortalStorageSpaceIconsMixin:
    """Portal authorization around the unified storage space icon assets.

    Role checks and space visibility stay in the Portal service; the asset
    itself is read and written through :class:`AssetService`.
    """

    def _storage_space_icon_descriptor(
        self,
        metadata: PortalStorageSpaceMetadata | None,
    ) -> PortalStorageSpaceIcon:
        return AssetService(self.db).storage_space_icon_descriptor(metadata)

    def _visible_storage_space_icon_metadata(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
    ) -> PortalStorageSpaceMetadata:
        metadata = self._storage_space_metadata(access.account, space_id)
        if metadata is None:
            raise PortalNotFoundError("Storage space icon not found or not allowed.")
        visible = self._storage_space_roles_by_bucket(
            user,
            access.account,
            access.portal_role,
            include_archived=True,
        )
        if metadata.bucket_name not in visible:
            raise PortalNotFoundError("Storage space icon not found or not allowed.")
        return metadata

    def set_storage_space_icon_choice(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
        *,
        source: PortalStorageSpaceIconSource,
        preset: PortalStorageSpaceIconPreset | None = None,
    ) -> PortalStorageSpaceIcon:
        if access.portal_role != PortalAccountRole.PORTAL_MANAGER.value:
            raise PortalForbiddenError("Only project managers can configure Storage Space icons.")
        metadata = self._visible_storage_space_icon_metadata(user, access, space_id)
        if source != "uploaded" and preset not in STORAGE_SPACE_ICON_PRESETS:
            raise ValueError("Select a valid Storage Space pictogram.")
        return AssetService(self.db).set_storage_space_icon_choice(
            metadata.id,
            source=source,
            preset=preset,
        )

    def store_storage_space_icon_image(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
        payload: bytes,
        content_type: str | None,
    ) -> PortalStorageSpaceIcon:
        if access.portal_role != PortalAccountRole.PORTAL_MANAGER.value:
            raise PortalForbiddenError("Only project managers can configure Storage Space icons.")
        metadata = self._visible_storage_space_icon_metadata(user, access, space_id)
        return AssetService(self.db).store_storage_space_icon_image(
            metadata.id,
            payload,
            content_type,
        )

    def remove_storage_space_icon_image(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
    ) -> PortalStorageSpaceIcon:
        if access.portal_role != PortalAccountRole.PORTAL_MANAGER.value:
            raise PortalForbiddenError("Only project managers can configure Storage Space icons.")
        metadata = self._visible_storage_space_icon_metadata(user, access, space_id)
        return AssetService(self.db).remove_storage_space_icon_image(metadata.id)

    def storage_space_icon_image(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
    ) -> tuple[bytes, str, str]:
        metadata = self._visible_storage_space_icon_metadata(user, access, space_id)
        return AssetService(self.db).storage_space_icon_image(metadata.id)