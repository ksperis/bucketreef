# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import secrets
from datetime import datetime
from typing import TYPE_CHECKING, Optional

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.core.config import API_PREFIX, get_settings
from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import PortalAccountRole
from app.db import (
    PortalPublicLink as DBPortalPublicLink,
    PortalStorageSpaceMetadata,
    S3Account,
    User,
)
from app.models.portal_storage_spaces import PortalStorageSpaceSummary
from app.models.portal_sharing import PortalPublicLink
from app.services.portal.exceptions import (
    PortalBadRequestError,
    PortalConflictError,
    PortalForbiddenError,
    PortalGoneError,
    PortalNotFoundError,
    PortalOperationError,
)
from app.services.s3_client import get_s3_client
from app.services.s3_object_download import S3ObjectDownload
from app.services.s3_client_options import resolve_s3_client_options
from app.utils.time import normalize_utc, utcnow

if TYPE_CHECKING:
    from app.services.access_context_contracts import AccountAccess


settings = get_settings()


class PortalPublicLinksMixin:
    def _public_link_status(
        self,
        link: DBPortalPublicLink,
        now: datetime | None = None,
        *,
        metadata: PortalStorageSpaceMetadata | None = None,
    ) -> str:
        now = now or utcnow()
        if link.revoked_at is not None:
            return "Revoked"
        if link.expires_at is not None and link.expires_at <= now:
            return "Expired"
        # The persisted Storage Space reference is the only anchor that can make
        # a link active: a historical row without one stays permanently inactive,
        # even when a re-imported bucket matches its stored name again, and a
        # reference that no longer designates the stored account and bucket is
        # not trusted as an active authorisation.
        if link.storage_space_metadata_id is None:
            return "Orphaned"
        if metadata is None or metadata.id != link.storage_space_metadata_id:
            metadata = self.db.scalar(
                select(PortalStorageSpaceMetadata).where(
                    PortalStorageSpaceMetadata.id == link.storage_space_metadata_id
                )
            )
        if metadata is None:
            return "Orphaned"
        if metadata.account_id != link.account_id or metadata.bucket_name != link.bucket_name:
            return "Orphaned"
        if metadata.archived_at is not None:
            return "Archived"
        return "Active"

    def _public_link_url(self, token: str) -> str:
        public_origin = settings.public_origin.rstrip("/")
        return f"{public_origin}{API_PREFIX}/portal/public-links/{token}/download"

    def _public_link_card(
        self,
        link: DBPortalPublicLink,
        storage_space: PortalStorageSpaceSummary,
        *,
        metadata: PortalStorageSpaceMetadata | None,
    ) -> PortalPublicLink:
        return PortalPublicLink(
            id=link.id,
            storage_space_id=storage_space.id,
            storage_space_name=storage_space.name,
            object_name=self._object_name(link.object_key),
            url=self._public_link_url(link.token),
            expires_at=link.expires_at,
            status=self._public_link_status(link, metadata=metadata),
        )

    def list_storage_space_public_links(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
        object_key: Optional[str] = None,
        include_revoked: bool = False,
    ) -> list[PortalPublicLink]:
        storage_space = self._visible_storage_space_summary(user, access, space_id)
        if storage_space is None or not storage_space.internal_bucket_name:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        bucket_name = storage_space.internal_bucket_name
        self._require_storage_space_manager(user, access, bucket_name)
        self._require_storage_space_full_content_access(user, access, bucket_name)
        metadata = self._require_storage_space_active(access.account, bucket_name)
        stmt = select(DBPortalPublicLink).where(
            DBPortalPublicLink.account_id == access.account.id,
            DBPortalPublicLink.bucket_name == bucket_name,
        )
        if object_key:
            stmt = stmt.where(DBPortalPublicLink.object_key == object_key)
        if not include_revoked:
            stmt = stmt.where(DBPortalPublicLink.revoked_at.is_(None))
        links = self.db.scalars(
            stmt.order_by(DBPortalPublicLink.created_at.desc(), DBPortalPublicLink.id.desc())
        ).all()
        return [
            self._public_link_card(
                link,
                storage_space,
                metadata=metadata,
            )
            for link in links
        ]

    def create_storage_space_public_link(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
        *,
        object_key: str,
        label: Optional[str] = None,
        expires_at: Optional[datetime] = None,
    ) -> PortalPublicLink:
        if not object_key:
            raise PortalBadRequestError("Object key is required.")
        if access.account.storage_allocation_id is not None:
            raise PortalForbiddenError("Public links are unavailable for allocated accounts.")
        storage_space = self._visible_storage_space_summary(user, access, space_id)
        if storage_space is None or not storage_space.internal_bucket_name:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        bucket_name = storage_space.internal_bucket_name
        self._require_storage_space_manager(user, access, bucket_name)
        self._require_storage_space_full_content_access(user, access, bucket_name)
        metadata = self._require_storage_space_active(access.account, bucket_name)
        if metadata is None:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        if access.portal_role == PortalAccountRole.PORTAL_MANAGER.value:
            if self._metadata_visibility(metadata) == "private":
                raise PortalForbiddenError("Private storage spaces cannot be shared.")
        elif not self._portal_user_can_create_external_sharing(user, access, bucket_name):
            raise PortalForbiddenError("External sharing is disabled for this Portal user.")
        if expires_at is not None:
            expires_at = normalize_utc(expires_at, name="Public link expiration")
            if expires_at <= utcnow():
                raise PortalBadRequestError("Public link expiration must be in the future.")
        # Capture every identifier the publish unit needs as plain scalars while
        # the metadata is still fresh. The unit rolls the caller session back,
        # which expires its ORM instances, so touching one inside the unit would
        # reopen a stale read transaction on the caller's connection; capturing
        # before the remote check also keeps a concurrent space removal a clean
        # publish-time conflict instead of a stale-object error.
        account_id = access.account.id
        created_by_user_id = user.id
        created_by_email = user.email
        metadata_id = int(metadata.id)
        client = self._portal_object_client(user, access.account)
        self._head_storage_space_object(client, bucket_name, space_id, object_key)
        token = secrets.token_urlsafe(32)

        def persist_link(write_db):
            account = write_db.scalar(
                select(S3Account).where(S3Account.id == account_id).with_for_update()
            )
            if account is None or account.storage_allocation_id is not None:
                raise PortalForbiddenError("Public links are unavailable for allocated accounts.")
            # The publish transaction re-verifies the persisted Storage Space and
            # derives every identifier from its canonical row, so a link can
            # never be published against a space that vanished or got archived
            # while the remote object check was in flight, nor anchored to a
            # divergent account or bucket name.
            space = write_db.scalar(
                select(PortalStorageSpaceMetadata)
                .where(PortalStorageSpaceMetadata.id == metadata_id)
                .with_for_update()
            )
            if space is None or space.archived_at is not None:
                raise PortalConflictError("Storage space is no longer available for public links.")
            if space.account_id != account.id or space.bucket_name != bucket_name:
                raise PortalConflictError(
                    "Storage space identity does not match the public link target."
                )
            link = DBPortalPublicLink(
                token=token,
                account_id=space.account_id,
                bucket_name=space.bucket_name,
                storage_space_metadata_id=space.id,
                object_key=object_key,
                label=label,
                created_by_user_id=created_by_user_id,
                created_by_email=created_by_email,
                expires_at=expires_at,
            )
            write_db.add(link)
            write_db.flush()
            return link.id

        link_id = run_replayable_db_unit(self.db, persist_link)
        link = self.db.get(DBPortalPublicLink, link_id)
        metadata = self.db.get(PortalStorageSpaceMetadata, metadata_id)
        if link is None or metadata is None:
            raise PortalNotFoundError("Public link storage space not found.")
        return self._public_link_card(
            link,
            storage_space,
            metadata=metadata,
        )

    def revoke_storage_space_public_link(
        self,
        user: User,
        access: "AccountAccess",
        space_id: str,
        link_id: int,
    ) -> list[PortalPublicLink]:
        bucket_name = self._resolve_storage_space_bucket_name(user, access, space_id)
        if not bucket_name:
            raise PortalNotFoundError("Storage space not found or not allowed.")
        self._require_storage_space_manager(user, access, bucket_name)
        self._require_storage_space_full_content_access(user, access, bucket_name)
        self._require_storage_space_active(access.account, bucket_name)
        link = self.db.scalar(
            select(DBPortalPublicLink).where(
                DBPortalPublicLink.id == link_id,
                DBPortalPublicLink.account_id == access.account.id,
                DBPortalPublicLink.bucket_name == bucket_name,
            )
        )
        if link is None:
            raise PortalNotFoundError("Public link not found.")
        account_id = access.account.id
        revoked_at = utcnow()

        def revoke_link(write_db):
            current_link = write_db.scalar(
                select(DBPortalPublicLink).where(
                    DBPortalPublicLink.id == link_id,
                    DBPortalPublicLink.account_id == account_id,
                    DBPortalPublicLink.bucket_name == bucket_name,
                )
            )
            if current_link is None:
                raise PortalNotFoundError("Public link not found.")
            current_link.revoked_at = revoked_at

        run_replayable_db_unit(self.db, revoke_link)
        return self.list_storage_space_public_links(user, access, space_id, include_revoked=True)

    def download_public_link(self, token: str) -> S3ObjectDownload:
        link = self.db.scalar(
            select(DBPortalPublicLink)
            .options(joinedload(DBPortalPublicLink.account))
            .where(DBPortalPublicLink.token == token)
        )
        if link is None:
            raise PortalNotFoundError("Public link not found.")
        account = link.account
        if account is None or account.storage_allocation_id is not None:
            raise PortalNotFoundError("Public link account not found.")
        link_status = self._public_link_status(link)
        if link_status != "Active":
            raise PortalGoneError(f"Public link is {link_status.lower()}.")
        access_key, secret_key = self._account_credentials(account)
        endpoint, region, force_path_style, verify_tls = resolve_s3_client_options(account)
        client = get_s3_client(
            access_key,
            secret_key,
            endpoint=endpoint,
            region=region,
            force_path_style=force_path_style,
            verify_tls=verify_tls,
            request_profile="long_running",
        )
        try:
            resp = client.get_object(Bucket=link.bucket_name, Key=link.object_key)
        except (ClientError, BotoCoreError) as exc:
            raise PortalOperationError("Unable to download this public link.") from exc
        body = resp.get("Body")
        if not body:
            raise PortalOperationError("Unable to download this public link.")
        filename = self._object_name(link.object_key) or "download"
        return S3ObjectDownload(body=body, content_type=resp.get("ContentType"), filename=filename)
