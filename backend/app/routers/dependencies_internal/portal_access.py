# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Optional
from urllib.parse import unquote

from fastapi import Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.db import S3Account, User, UserS3Account
from app.core.domain_enums import PortalAccountRole, StorageProvider
from app.models.portal_storage_spaces import PortalStorageSpaceSummary
from app.services.access_context_contracts import AccountAccess, EffectiveAccountLink, AccountCapabilities

from app.services import app_settings_service
from app.routers.portal_common import PORTAL_EXPECTED_ERRORS
from app.services.portal_access_service import portal_membership_capabilities
from app.services.portal_service import PortalService
from app.services.s3_execution_context import S3ExecutionContext
from app.utils.http_errors import raise_http_exception_from_exception
from app.utils.request_paths import relative_path_from_prefix
from app.utils.storage_endpoint_features import resolve_feature_flags

from .auth_session import get_current_account_user
from .workspace_context import browser_workspace_header, resolve_user_account_link, resolve_workspace_surface


settings = get_settings()

_PORTAL_BROWSER_TOP_LEVEL_ROUTES = frozenset(
    {
        ("GET", ("settings",)),
        ("GET", ("direct-transfer-policy",)),
        ("GET", ("buckets", "search")),
        ("GET", ("usage-summary",)),
    }
)
_PORTAL_BROWSER_BUCKET_OPERATIONS = frozenset(
    {
        ("GET", "objects"),
        ("GET", "cors"),
        ("GET", "download"),
        ("GET", "versioning"),
        ("GET", "versions"),
        ("POST", "presign"),
        ("POST", "delete"),
        ("POST", "folders"),
        ("POST", "proxy-upload"),
        ("POST", "copy"),
    }
)
_PORTAL_BROWSER_MULTIPART_UPLOAD_OPERATIONS = frozenset({"presign", "complete"})


def _portal_membership_capabilities(
    link: Optional[UserS3Account | EffectiveAccountLink],
) -> tuple[Optional[str], AccountCapabilities]:
    return portal_membership_capabilities(link)


def _validate_portal_account_surface(account: S3Account) -> None:
    endpoint = account.storage_endpoint
    if endpoint is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Portal requires a storage endpoint")
    if endpoint.provider != StorageProvider.CEPH.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Portal requires a Ceph RGW account")
    if not resolve_feature_flags(endpoint).iam_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Portal is disabled for this endpoint")


def _parse_portal_account_id(account_ref: Optional[str]) -> Optional[int]:
    if account_ref is None or account_ref == "":
        return None
    try:
        account_id = int(account_ref)
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid account identifier")
    if account_id <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid account identifier")
    return account_id


def is_portal_browser_request(request: Optional[Request], surface: str) -> bool:
    if surface != "browser" or request is None:
        return False
    return browser_workspace_header(request) == "portal"


def _portal_browser_relative_segments(request: Request) -> list[str]:
    browser_prefix = f"{settings.api_prefix}/browser"
    relative = relative_path_from_prefix(str(request.url.path), browser_prefix)
    if relative is None:
        return []
    return [segment for segment in relative.strip("/").split("/") if segment]


def _is_portal_browser_basic_route_allowed(request: Request) -> bool:
    method = request.method.upper()
    if method in {"HEAD", "OPTIONS"}:
        return True
    segments = _portal_browser_relative_segments(request)
    if (method, tuple(segments)) in _PORTAL_BROWSER_TOP_LEVEL_ROUTES:
        return True
    if len(segments) < 3 or segments[0] != "buckets":
        return False

    operation = segments[2]
    if len(segments) == 3:
        return (method, operation) in _PORTAL_BROWSER_BUCKET_OPERATIONS

    if operation != "multipart":
        return False
    multipart_segments = segments[3:]
    if len(multipart_segments) == 1:
        return (
            method == "POST" and multipart_segments[0] == "initiate"
        ) or method == "DELETE"
    return (
        method == "POST"
        and len(multipart_segments) == 2
        and multipart_segments[1] in _PORTAL_BROWSER_MULTIPART_UPLOAD_OPERATIONS
    )


def _portal_browser_target_bucket(request: Request) -> Optional[str]:
    segments = _portal_browser_relative_segments(request)
    if len(segments) >= 2 and segments[0] == "buckets" and segments[1] != "search":
        return unquote(segments[1])
    return None


def require_portal_browser_basic_route(request: Request) -> None:
    if not is_portal_browser_request(request, resolve_workspace_surface(request)):
        return
    _require_portal_browser_operation(request)


def _require_portal_browser_operation(request: Request) -> None:
    if _is_portal_browser_basic_route_allowed(request):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Endpoint is not available in Portal browser profile",
    )


def _resolve_portal_account_access(
    user: User,
    account: S3Account,
    link: UserS3Account | EffectiveAccountLink,
) -> AccountAccess:
    _validate_portal_account_surface(account)
    portal_role, portal_capabilities = _portal_membership_capabilities(link)
    if portal_role is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this account")
    return AccountAccess(
        account=account,
        actor=user,
        membership=link,
        capabilities=portal_capabilities,
        portal_role=portal_role,
    )


def _portal_browser_credentials(
    portal_service: PortalService,
    user: User,
    access: AccountAccess,
) -> tuple[str, str]:
    try:
        access_key, secret_key = portal_service.get_portal_credentials(
            user,
            access.account,
            access.data_role,
        )
    except PORTAL_EXPECTED_ERRORS as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)
    if not access_key or not secret_key:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Portal credentials are not configured for this account",
        )
    return access_key, secret_key


def _portal_browser_storage_spaces(
    portal_service: PortalService,
    user: User,
    access: AccountAccess,
    request: Request,
) -> tuple[set[str], list[PortalStorageSpaceSummary]]:
    try:
        visible_spaces = portal_service.list_storage_spaces(user, access)
    except PORTAL_EXPECTED_ERRORS as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)
    browse_spaces = [space for space in visible_spaces if space.can_browse]
    allowed_buckets = {
        space.internal_bucket_name or space.id
        for space in browse_spaces
        if (space.internal_bucket_name or space.id)
    }
    target_bucket = _portal_browser_target_bucket(request)
    if target_bucket and target_bucket not in allowed_buckets:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Storage Space is not available in Portal")
    return allowed_buckets, browse_spaces


def resolve_portal_browser_context(
    db: Session,
    user: User,
    account: S3Account,
    link: UserS3Account | EffectiveAccountLink | None,
    *,
    request: Request,
    metadata_only: bool = False,
    standalone: bool = False,
) -> S3ExecutionContext:
    app_settings = app_settings_service.load_app_settings_for_db(db)
    if not app_settings.general.portal_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Portal feature is disabled")
    if not app_settings.general.browser_portal_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Browser is disabled for Portal workspace")

    if standalone:
        _require_portal_browser_operation(request)
        _validate_portal_account_surface(account)
        role, _ = _portal_membership_capabilities(link)
        portal_access = AccountAccess(account, user, link, AccountCapabilities(), role, browser_portal=True)
    else:
        portal_access = _resolve_portal_account_access(user, account, link)
    portal_service = PortalService(db)
    if metadata_only:
        context = S3ExecutionContext.from_account(account, context_kind="portal_account")
        context.portal_browser_role = portal_access.portal_role
        context.portal_browser_access = portal_access
        context.browser_mode = "portal" if standalone else None
        return context
    access_key, secret_key = _portal_browser_credentials(portal_service, user, portal_access)
    allowed_buckets, browse_spaces = _portal_browser_storage_spaces(
        portal_service,
        user,
        portal_access,
        request,
    )

    context = S3ExecutionContext.from_account(
        account,
        context_kind="portal_account",
        access_key=access_key,
        secret_key=secret_key,
        manager_capabilities=AccountCapabilities(
            can_manage_buckets=True,
            can_manage_portal_users=portal_access.capabilities.can_manage_portal_users,
            can_manage_iam=False,
            can_view_root_key=False,
            using_root_key=False,
        ),
    )
    context.portal_browser_role = portal_access.portal_role
    context.portal_browser_access = portal_access
    context.portal_allowed_buckets = allowed_buckets
    context.portal_storage_spaces = browse_spaces
    context.browser_mode = "portal" if standalone else None
    return context


def get_portal_account_access(
    account_ref: Optional[str] = Query(default=None, alias="account_id"),
    user: User = Depends(get_current_account_user),
    db: Session = Depends(get_db),
) -> AccountAccess:
    account_id = _parse_portal_account_id(account_ref)

    account, link = resolve_user_account_link(db, user, account_id, allow_default=False)
    return _resolve_portal_account_access(user, account, link)


def require_portal_manager(access: AccountAccess = Depends(get_portal_account_access)) -> AccountAccess:
    if access.portal_role != PortalAccountRole.PORTAL_MANAGER.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Manager rights required for this account")
    return access
