# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional

from app.db import S3Account, S3Connection, S3User, StorageEndpoint
from app.services.access_context_contracts import AccountCapabilities
from app.models.portal_storage_spaces import PortalStorageSpaceSummary
from app.core.domain_enums import BrowserAccessMode
from app.services.rgw_bucket_target import RgwBucketTarget
from app.utils.s3_connection_endpoint import resolve_connection_endpoint

if TYPE_CHECKING:
    from app.services.ceph_admin_context import CephAdminContext


S3ExecutionContextKind = Literal[
    "openstack_project",
    "account",
    "connection",
    "s3_user",
    "portal_account",
    "ceph_admin",
    "session",
]


@dataclass(slots=True)
class S3ExecutionContext:
    """Explicit, non-persistent identity used for S3 data-plane execution."""

    context_id: str
    context_kind: S3ExecutionContextKind
    name: str
    access_key: Optional[str] = field(repr=False)
    secret_key: Optional[str] = field(repr=False)
    execution_auth_session_id: Optional[str] = None
    openstack_session_id: Optional[str] = None
    credential_expires_at: Optional[datetime] = None
    access_validator: Optional[Callable[[], None]] = field(default=None, repr=False, compare=False)
    id: Optional[int] = None
    rgw_account_id: Optional[str] = None
    email: Optional[str] = None
    rgw_user_uid: Optional[str] = None
    rgw_tenant: Optional[str] = None
    storage_endpoint_id: Optional[int] = None
    storage_endpoint: Optional[StorageEndpoint] = None
    session_token_value: Optional[str] = None
    session_endpoint: Optional[str] = None
    session_region: Optional[str] = None
    session_force_path_style: Optional[bool] = None
    session_verify_tls: Optional[bool] = None
    s3_connection_id: Optional[int] = None
    s3_user_id: Optional[int] = None
    ceph_admin_endpoint_id: Optional[int] = None
    source_account: Optional[S3Account] = None
    source_connection: Optional[S3Connection] = None
    source_s3_user: Optional[S3User] = None
    manager_capabilities: AccountCapabilities = field(default_factory=AccountCapabilities)
    portal_browser_role: Optional[str] = None
    portal_browser_access: Any = None
    portal_allowed_buckets: Optional[set[str]] = None
    portal_storage_spaces: Optional[list[PortalStorageSpaceSummary]] = None
    browser_mode: BrowserAccessMode | None = None

    @classmethod
    def from_account(
        cls,
        account: S3Account,
        *,
        context_kind: Literal["account", "portal_account"] = "account",
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        manager_capabilities: Optional[AccountCapabilities] = None,
    ) -> S3ExecutionContext:
        return cls(
            context_id=str(account.id),
            context_kind=context_kind,
            id=account.id,
            name=account.name,
            rgw_account_id=account.rgw_account_id,
            email=account.email,
            rgw_user_uid=account.rgw_user_uid,
            rgw_tenant=account.rgw_tenant,
            access_key=access_key,
            secret_key=secret_key,
            storage_endpoint_id=account.storage_endpoint_id,
            storage_endpoint=account.storage_endpoint,
            source_account=account,
            manager_capabilities=manager_capabilities or AccountCapabilities(),
        )

    @classmethod
    def from_account_root_credentials(
        cls,
        account: S3Account,
        *,
        manager_capabilities: Optional[AccountCapabilities] = None,
    ) -> S3ExecutionContext:
        """Select account root credentials explicitly after caller authorization."""
        access_key, secret_key = account.effective_rgw_credentials()
        return cls.from_account(
            account,
            access_key=access_key,
            secret_key=secret_key,
            manager_capabilities=manager_capabilities,
        )

    @classmethod
    def from_connection(
        cls,
        connection: S3Connection,
        *,
        manager_capabilities: Optional[AccountCapabilities] = None,
        metadata_only: bool = False,
    ) -> S3ExecutionContext:
        endpoint, region, force_path_style, verify_tls = resolve_connection_endpoint(connection)
        return cls(
            context_id=f"conn-{connection.id}",
            context_kind="connection",
            name=connection.name,
            access_key=None if metadata_only else connection.access_key_id,
            secret_key=None if metadata_only else connection.secret_access_key,
            rgw_account_id=None if metadata_only else connection.rgw_account_id,
            rgw_user_uid=None if metadata_only else connection.rgw_user_uid,
            rgw_tenant=None if metadata_only else connection.rgw_tenant,
            storage_endpoint_id=connection.storage_endpoint_id,
            storage_endpoint=connection.storage_endpoint,
            session_token_value=None if metadata_only else connection.session_token,
            session_endpoint=endpoint,
            session_region=region,
            session_force_path_style=force_path_style,
            session_verify_tls=verify_tls,
            s3_connection_id=connection.id,
            source_connection=None if metadata_only else connection,
            manager_capabilities=manager_capabilities or AccountCapabilities(),
        )

    @classmethod
    def from_s3_user(
        cls,
        user: S3User,
        *,
        manager_capabilities: Optional[AccountCapabilities] = None,
        metadata_only: bool = False,
    ) -> S3ExecutionContext:
        return cls(
            context_id=f"s3u-{user.id}",
            context_kind="s3_user",
            name=user.name,
            access_key=None if metadata_only else user.rgw_access_key,
            secret_key=None if metadata_only else user.rgw_secret_key,
            email=None if metadata_only else user.email,
            rgw_user_uid=None if metadata_only else user.rgw_user_uid,
            rgw_tenant=None if metadata_only else user.rgw_tenant,
            storage_endpoint_id=user.storage_endpoint_id,
            storage_endpoint=user.storage_endpoint,
            s3_user_id=None if metadata_only else user.id,
            source_s3_user=None if metadata_only else user,
            manager_capabilities=manager_capabilities or AccountCapabilities(),
        )

    @classmethod
    def from_ceph_admin_endpoint(
        cls,
        endpoint: StorageEndpoint,
        *,
        access_key: Optional[str],
        secret_key: Optional[str],
        manager_capabilities: Optional[AccountCapabilities] = None,
    ) -> S3ExecutionContext:
        return cls(
            context_id=f"ceph-admin-{endpoint.id}",
            context_kind="ceph_admin",
            name=f"ceph-admin:{endpoint.id}",
            access_key=access_key,
            secret_key=secret_key,
            storage_endpoint_id=endpoint.id,
            storage_endpoint=endpoint,
            ceph_admin_endpoint_id=endpoint.id,
            manager_capabilities=manager_capabilities or AccountCapabilities(),
        )

    def effective_rgw_credentials(self) -> tuple[Optional[str], Optional[str]]:
        return self.access_key, self.secret_key

    def session_token(self) -> Optional[str]:
        return self.session_token_value


def build_ceph_admin_s3_context(
    context: CephAdminContext,
) -> S3ExecutionContext:
    return S3ExecutionContext.from_ceph_admin_endpoint(
        context.endpoint,
        access_key=context.access_key,
        secret_key=context.secret_key,
    )


class ResolvedS3BucketNameMixin:
    bucket_name: str
    request_bucket_name: str | None

    @property
    def s3_bucket_name(self) -> str:
        return self.request_bucket_name or self.bucket_name


@dataclass(frozen=True)
class ResolvedS3BucketTarget(ResolvedS3BucketNameMixin):
    context: S3ExecutionContext
    bucket_name: str
    request_bucket_name: str | None = None
    context_id: str | None = None
    context_name: str | None = None

    @classmethod
    def from_context(
        cls,
        context: S3ExecutionContext,
        bucket_name: str,
    ) -> ResolvedS3BucketTarget:
        return cls(
            context=context,
            bucket_name=bucket_name,
            context_id=context.context_id,
            context_name=context.name,
        )

    @classmethod
    def from_ceph_admin(
        cls,
        source: CephAdminContext,
        *,
        tenant: object,
        bucket_name: object,
    ) -> ResolvedS3BucketTarget:
        context = build_ceph_admin_s3_context(source)
        target = RgwBucketTarget.create(source.endpoint.id, tenant, bucket_name)
        return cls(
            context=context,
            bucket_name=target.name,
            request_bucket_name=target.s3_name,
            context_id=context.context_id,
            context_name=source.endpoint.name,
        )


def is_ceph_admin_execution_context(
    execution_context: S3ExecutionContext,
) -> bool:
    return execution_context.context_kind == "ceph_admin"
