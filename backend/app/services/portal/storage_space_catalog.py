# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.db import PortalStorageSpaceMetadata, S3Account, User
from app.core.domain_enums import PortalAccountRole
from app.models.bucket import Bucket
from app.models.portal_storage_spaces import (
    PortalStorageSpaceAccountMemberRole,
    PortalStorageSpaceCatalogEntry,
    PortalStorageSpaceCollaboratorPreview,
    PortalStorageSpaceRole,
    PortalStorageSpaceShareScope,
    PortalStorageSpaceSort,
    PortalStorageSpaceStatus,
    PortalStorageSpaceVisibility,
)
from app.services.managed_resource_naming import portal_storage_space_bucket_name
from app.services.portal.exceptions import PortalBadRequestError, PortalConflictError
from app.utils.resource_names import validate_s3_bucket_name
from app.utils.time import normalize_utc

if TYPE_CHECKING:
    from app.services.access_context_contracts import AccountAccess


class PortalStorageSpaceCatalogMixin:
    def _validate_storage_space_sharing(
        self,
        visibility: PortalStorageSpaceVisibility,
        share_scope: PortalStorageSpaceShareScope,
        account_member_role: Optional[PortalStorageSpaceAccountMemberRole],
    ) -> tuple[PortalStorageSpaceShareScope, Optional[PortalStorageSpaceAccountMemberRole]]:
        if visibility == "private":
            if share_scope != "restricted" or account_member_role is not None:
                raise PortalBadRequestError(
                    "Private Storage Spaces require restricted scope without an account member role."
                )
            return share_scope, None
        if share_scope == "restricted":
            if account_member_role is not None:
                raise PortalBadRequestError(
                    "Restricted shared Storage Spaces cannot define an account member role."
                )
            return share_scope, None
        if account_member_role not in {"Viewer", "Editor"}:
            raise PortalBadRequestError(
                "Account-wide shared Storage Spaces require a Viewer or Editor account member role."
            )
        return share_scope, account_member_role

    def _storage_space_owner_label(
        self,
        account: S3Account,
        metadata: PortalStorageSpaceMetadata | None,
    ) -> str:
        if metadata and metadata.owner_user_id:
            owner = metadata.owner_user
            if owner and owner.email:
                return owner.email
        return account.name if self._metadata_visibility(metadata) == "private" else ""

    def _storage_space_label(self, bucket_name: str) -> str:
        cleaned = " ".join(bucket_name.replace("_", " ").replace("-", " ").split())
        if not cleaned:
            return bucket_name
        return " ".join(part[:1].upper() + part[1:] for part in cleaned.split())

    def _storage_space_metadata_map(self, account: S3Account) -> dict[str, PortalStorageSpaceMetadata]:
        return {
            item.bucket_name: item
            for item in self.db.scalars(
                select(PortalStorageSpaceMetadata)
                .options(joinedload(PortalStorageSpaceMetadata.owner_user))
                .where(PortalStorageSpaceMetadata.account_id == account.id)
            ).all()
        }

    def _storage_space_metadata(self, account: S3Account, bucket_name: str) -> PortalStorageSpaceMetadata | None:
        return self.db.scalar(
            select(PortalStorageSpaceMetadata)
            .options(joinedload(PortalStorageSpaceMetadata.owner_user))
            .where(
                PortalStorageSpaceMetadata.account_id == account.id,
                PortalStorageSpaceMetadata.bucket_name == bucket_name,
            )
        )

    def _display_storage_space_name(self, bucket_name: str, metadata: PortalStorageSpaceMetadata | None = None) -> str:
        if metadata and metadata.display_name:
            return metadata.display_name
        return self._storage_space_label(bucket_name)

    def _default_storage_space_description(self, name: str, metadata: PortalStorageSpaceMetadata | None = None) -> str:
        if metadata and metadata.description:
            return metadata.description
        return f"{name} storage space"

    def _normalize_storage_space_datetime(self, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return normalize_utc(value, name="Storage space timestamp")

    def _unique_storage_space_bucket_name(self, base_name: str, existing: set[str]) -> str:
        try:
            validate_s3_bucket_name(base_name)
        except ValueError as exc:
            raise PortalBadRequestError(str(exc)) from exc
        if base_name in existing:
            raise PortalConflictError("A Storage Space with this bucket name already exists.")
        return base_name

    def _unique_uuid_storage_space_bucket_name(self, existing: set[str]) -> str:
        candidate = portal_storage_space_bucket_name()
        while candidate in existing:
            candidate = portal_storage_space_bucket_name()
        return candidate

    def _storage_space_role(self, access: "AccountAccess") -> PortalStorageSpaceRole:
        if access.portal_role == PortalAccountRole.PORTAL_MANAGER.value:
            return "Manager"
        if access.portal_role == PortalAccountRole.PORTAL_USER.value:
            return "Editor"
        return "Viewer"

    def _storage_space_status(
        self,
        bucket: Bucket,
        metadata: PortalStorageSpaceMetadata | None = None,
    ) -> str:
        if metadata and metadata.archived_at:
            return "Archived"
        used = bucket.used_bytes
        quota = bucket.quota_max_size_bytes
        if used is not None and quota is not None and quota > 0 and used / quota >= 0.85:
            return "Attention"
        return "Active"

    def _bucket_to_storage_space_summary(
        self,
        bucket: Bucket,
        access: "AccountAccess",
        role: Optional[PortalStorageSpaceRole] = None,
        can_delete: bool = False,
        metadata: PortalStorageSpaceMetadata | None = None,
        collaborators: Optional[list[PortalStorageSpaceCollaboratorPreview]] = None,
        collaborator_count: int = 0,
    ) -> PortalStorageSpaceCatalogEntry:
        role = role or self._storage_space_role(access)
        endpoint = access.account.storage_endpoint
        region = endpoint.region
        name = self._display_storage_space_name(bucket.name, metadata)
        return PortalStorageSpaceCatalogEntry(
            id=bucket.name,
            name=name,
            role=role,
            can_browse=metadata is None or metadata.archived_at is None,
            can_take_ownership=bool(
                metadata
                and self._metadata_visibility(metadata) == "private"
                and role == "Manager"
                and metadata.owner_user_id != access.actor.id
            ),
            can_delete=can_delete,
            status=self._storage_space_status(bucket, metadata),
            description=self._default_storage_space_description(name, metadata),
            owner_label=self._storage_space_owner_label(access.account, metadata),
            owner_user_id=metadata.owner_user_id if metadata else None,
            collaborators=collaborators or [],
            collaborator_count=collaborator_count,
            visibility=self._metadata_visibility(metadata),
            share_scope=self._metadata_share_scope(metadata),
            account_member_role=self._metadata_account_member_role(metadata),
            project_key=metadata.project_key if metadata else None,
            dataset_label=metadata.dataset_label if metadata else None,
            region=region,
            created_at=bucket.creation_date,
            used_bytes=bucket.used_bytes,
            object_count=bucket.object_count,
            quota_max_size_bytes=bucket.quota_max_size_bytes,
            quota_max_objects=bucket.quota_max_objects,
            internal_bucket_name=bucket.name,
            archived_at=metadata.archived_at if metadata else None,
            name_editable=bool(metadata and metadata.name_editable),
            icon=self._storage_space_icon_descriptor(metadata),
        )

    def _storage_space_summary_from_metadata(
        self,
        user: User,
        access: "AccountAccess",
        metadata: PortalStorageSpaceMetadata,
        role_by_bucket: dict[str, PortalStorageSpaceRole],
        collaborator_previews: dict[
            str,
            tuple[list[PortalStorageSpaceCollaboratorPreview], int],
        ],
        *,
        include_archived: bool,
    ) -> PortalStorageSpaceCatalogEntry | None:
        direct_role = role_by_bucket.get(metadata.bucket_name)
        role_for_bucket = self._storage_space_effective_role(
            user,
            access,
            metadata,
            direct_role,
            include_archived=include_archived,
        )
        if role_for_bucket is None:
            return None
        collaborators, collaborator_count = collaborator_previews.get(
            metadata.bucket_name,
            ([], 0),
        )
        return self._bucket_to_storage_space_summary(
            Bucket(
                name=metadata.bucket_name,
                creation_date=metadata.created_at,
                used_bytes=None,
                object_count=None,
                quota_max_size_bytes=None,
                quota_max_objects=None,
            ),
            access,
            role=role_for_bucket,
            can_delete=direct_role in {"Owner", "Manager"},
            metadata=metadata,
            collaborators=collaborators,
            collaborator_count=collaborator_count,
        )

    @staticmethod
    def _storage_space_matches_search(
        space: PortalStorageSpaceCatalogEntry,
        term: str,
    ) -> bool:
        values = (
            space.name,
            space.id,
            space.description,
            space.owner_label,
            space.visibility,
            space.project_key,
            space.dataset_label,
            space.internal_bucket_name,
        )
        return any(term in (value or "").lower() for value in values)

    def _filter_storage_space_summaries(
        self,
        spaces: list[PortalStorageSpaceCatalogEntry],
        *,
        search: str | None,
        role: PortalStorageSpaceRole | None,
        status: PortalStorageSpaceStatus | None,
    ) -> list[PortalStorageSpaceCatalogEntry]:
        search_term = (search or "").strip().lower()
        if search_term:
            spaces = [
                space
                for space in spaces
                if self._storage_space_matches_search(space, search_term)
            ]
        if role:
            spaces = [space for space in spaces if space.role == role]
        if status:
            spaces = [space for space in spaces if space.status == status]
        return spaces

    @staticmethod
    def _sort_storage_space_summaries(
        spaces: list[PortalStorageSpaceCatalogEntry],
        sort: PortalStorageSpaceSort,
    ) -> list[PortalStorageSpaceCatalogEntry]:
        reverse = sort.startswith("-")
        sort_key = sort[1:] if reverse else sort
        sorters = {
            "name": lambda item: (item.name or "").lower(),
            "created_at": lambda item: item.created_at or datetime.min,
            "used_bytes": lambda item: item.used_bytes if item.used_bytes is not None else -1,
            "object_count": lambda item: item.object_count if item.object_count is not None else -1,
            "role": lambda item: item.role,
            "status": lambda item: item.status,
        }
        return sorted(
            spaces,
            key=sorters[sort_key],
            reverse=reverse,
        )

    def list_visible_storage_space_names(
        self,
        user: User,
        access: "AccountAccess",
        bucket_names: set[str],
    ) -> dict[str, str]:
        names: dict[str, str] = {}
        for metadata, role in self._storage_spaces_with_roles(
            user, access.account, access.data_role, include_archived=True
        ):
            bucket_name = metadata.bucket_name
            if bucket_name in bucket_names and self._storage_space_effective_role(
                user, access, metadata, role, include_archived=True
            ):
                names[bucket_name] = self._display_storage_space_name(bucket_name, metadata)
        return names

    def list_storage_spaces(
        self,
        user: User,
        access: "AccountAccess",
        search: Optional[str] = None,
        role: Optional[PortalStorageSpaceRole] = None,
        status: Optional[PortalStorageSpaceStatus] = None,
        sort: PortalStorageSpaceSort = "name",
        include_archived: bool = False,
    ) -> list[PortalStorageSpaceCatalogEntry]:
        role_by_bucket = self._storage_space_roles_by_bucket(
            user,
            access.account,
            access.data_role,
            include_archived=include_archived,
        )
        metadata_by_bucket = self._storage_space_metadata_map(access.account)
        collaborator_previews = self._storage_space_collaborator_previews(
            access.account,
            list(metadata_by_bucket.values()),
        )
        spaces = [
            summary
            for metadata in metadata_by_bucket.values()
            if (
                summary := self._storage_space_summary_from_metadata(
                    user,
                    access,
                    metadata,
                    role_by_bucket,
                    collaborator_previews,
                    include_archived=include_archived,
                )
            )
            is not None
        ]
        filtered = self._filter_storage_space_summaries(
            spaces,
            search=search,
            role=role,
            status=status,
        )
        return self._sort_storage_space_summaries(filtered, sort)

    def _visible_storage_space_summary(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
        *,
        include_archived: bool = False,
    ) -> PortalStorageSpaceCatalogEntry | None:
        if not space_id:
            return None
        return next(
            (
                space
                for space in self.list_storage_spaces(
                    user,
                    access,
                    include_archived=include_archived,
                )
                if space.id == space_id or space.internal_bucket_name == space_id
            ),
            None,
        )

    def get_storage_space(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
    ) -> Optional[PortalStorageSpaceCatalogEntry]:
        summary = self._visible_storage_space_summary(
            user,
            access,
            space_id,
            include_archived=True,
        )
        if summary is None or not summary.internal_bucket_name:
            return None
        stats = self.get_bucket_stats(user, access, summary.internal_bucket_name)
        metadata = self._storage_space_metadata(access.account, summary.internal_bucket_name)
        merged = self._bucket_to_storage_space_summary(
            Bucket(
                name=summary.internal_bucket_name,
                creation_date=stats.creation_date or summary.created_at,
                used_bytes=stats.used_bytes if stats.used_bytes is not None else summary.used_bytes,
                object_count=stats.object_count if stats.object_count is not None else summary.object_count,
                quota_max_size_bytes=(
                    stats.quota_max_size_bytes
                    if stats.quota_max_size_bytes is not None
                    else summary.quota_max_size_bytes
                ),
                quota_max_objects=(
                    stats.quota_max_objects
                    if stats.quota_max_objects is not None
                    else summary.quota_max_objects
                ),
            ),
            access,
            role=summary.role,
            can_delete=summary.can_delete,
            metadata=metadata,
        )
        return PortalStorageSpaceCatalogEntry(**merged.model_dump())
