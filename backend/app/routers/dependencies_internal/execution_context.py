# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Annotated, Optional

from fastapi import Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.config import API_PREFIX
from app.core.database import get_db
from app.core.domain_errors import S3ConnectionNotFoundError, S3UserNotFoundError
from app.services.access_context_contracts import (
    AccountCapabilities,
    EffectiveAccountLink,
    ManagerActor,
    ManagerSessionPrincipal,
)

from app.db import User, UserS3Account

from app.services import app_settings_service, effective_access_service
from app.services.effective_access_service import EffectiveAccessService
from app.services.execution_destination_service import (
    ExecutionDestinationError,
    ExecutionDestinationService,
)
from app.services.s3_connection_query_service import S3ConnectionQueryService
from app.services.s3_connections_service import S3ConnectionsService
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_query_service import S3UserQueryService
from app.utils.http_errors import raise_http_error_from_value_error
from app.utils.request_paths import path_matches_prefix
from app.utils.s3_connection_capabilities import s3_connection_can_manage_iam
from app.utils.s3_connection_endpoint import resolve_connection_details
from app.utils.s3_endpoint import (
    normalize_s3_endpoint,
    validate_user_supplied_s3_endpoint,
)

from .auth_session import get_current_actor
from .ceph_admin_context import resolve_ceph_admin_browser_context
from .execution_surface import ResolvedExecutionSurface, resolve_execution_surface
from .portal_access import resolve_portal_browser_context
from .session_execution_context import (
    resolve_manager_session_execution_context,
    resolve_requested_session_endpoint,
)
from .workspace_context import resolve_account_by_id, resolve_user_account_link


def _parse_execution_context_selector(
    context_ref: Optional[str],
) -> tuple[Optional[int], Optional[int], Optional[int], Optional[int]]:
    if context_ref is None or context_ref == "":
        return None, None, None, None
    if isinstance(context_ref, str) and context_ref.startswith("conn-"):
        suffix = context_ref.split("conn-", 1)[1]
        if not suffix.isdigit():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid connection identifier")
        return None, None, int(suffix), None
    if isinstance(context_ref, str) and context_ref.startswith("s3u-"):
        suffix = context_ref.split("s3u-", 1)[1]
        if not suffix.isdigit():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid S3 user identifier")
        return None, int(suffix), None, None
    if isinstance(context_ref, str) and context_ref.startswith("ceph-admin-"):
        suffix = context_ref.split("ceph-admin-", 1)[1]
        if not suffix.isdigit():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Ceph Admin endpoint identifier")
        return None, None, None, int(suffix)
    try:
        value = int(context_ref)
        if value <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid account identifier")
        return value, None, None, None
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid account identifier")


def _resolve_s3_user_context(
    db: Session,
    user: User,
    s3_user_id: int,
    *,
    surface: str,
    metadata_only: bool = False,
) -> S3ExecutionContext:
    if not app_settings_service.load_app_settings_for_db(
        db
    ).general.managed_rgw_users_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Managed RGW Users feature is disabled",
        )
    effective = effective_access_service.EffectiveAccessService(db).resolve_user(user)
    browser_mode = effective.browser_mode("s3_user", s3_user_id) if surface == "browser" else None
    if surface == "browser" and browser_mode is None:
        raise HTTPException(status_code=403, detail="Browser access is not authorized for this RGW User")
    if surface != "browser" and not effective.has_s3_user(s3_user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this S3 user")
    if surface == "manager-browser" and not effective.can_browse_s3_user(s3_user_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Manager Browser data access is not allowed for this S3 user",
        )

    try:
        s3_user = S3UserQueryService(db).get_user_record(s3_user_id)
    except S3UserNotFoundError as exc:
        raise_http_error_from_value_error(exc)

    if metadata_only:
        context = S3ExecutionContext.from_s3_user(s3_user, metadata_only=True)
        context.browser_mode = browser_mode
        return context
    context = S3ExecutionContext.from_s3_user(
        s3_user,
        metadata_only=browser_mode == "personal_key",
        manager_capabilities=AccountCapabilities(
            can_manage_buckets=True,
            can_manage_iam=False,
            can_view_root_key=False,
            using_root_key=False,
        ),
    )
    if browser_mode == "personal_key":
        context.access_key, context.secret_key = _browser_managed_credentials(db, user, s3_user)
        context.source_s3_user = s3_user
        context.s3_user_id = s3_user.id
        context.rgw_user_uid = s3_user.rgw_user_uid
        context.rgw_tenant = s3_user.rgw_tenant
    context.browser_mode = browser_mode
    if browser_mode and not (context.access_key and context.secret_key):
        raise HTTPException(status_code=503, detail="Browser credentials are unavailable")
    return context


def _browser_managed_credentials(db: Session, user: User, resource) -> tuple[str, str]:
    from app.services.managed_private_access_errors import (
        ManagedPrivateAccessError, ManagedPrivateAccessForbidden,
    )
    from app.services.managed_private_access_service import ManagedPrivateAccessService

    try:
        return ManagedPrivateAccessService(db).browser_credentials(user, resource)
    except ManagedPrivateAccessForbidden as exc:
        raise HTTPException(status_code=403, detail="Managed Browser access is not allowed") from exc
    except ManagedPrivateAccessError as exc:
        raise HTTPException(
            status_code=503, detail="Managed Browser access is unavailable. Retry or check the access in your profile.",
        ) from exc

def _resolve_connection_context(
    db: Session,
    user: User,
    connection_id: int,
    *,
    surface: str,
    touch_usage: bool = True,
    metadata_only: bool = False,
) -> S3ExecutionContext:
    """Resolve a connection through the same policy used by the catalogue."""
    if user.organization_id is not None:
        raise HTTPException(status_code=403, detail="Connection is not authorized in this workspace")
    try:
        conn = S3ConnectionQueryService(db).get_record(connection_id)
    except S3ConnectionNotFoundError as exc:
        raise_http_error_from_value_error(exc)
    general = app_settings_service.load_app_settings_for_db(db).general
    if conn.is_shared and not general.shared_s3_connections_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Shared S3 Connections feature is disabled",
        )
    if not conn.is_shared and not general.private_s3_connections_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Private S3 Connections feature is disabled",
        )
    service = effective_access_service.EffectiveAccessService(db)
    effective = service.resolve_user(user)
    allowed = (
        service.manager_browser_connection_is_allowed(user, conn)
        if surface == "manager-browser"
        else service.connection_is_allowed(user, conn, workspace=surface, resolved=effective)
    )
    if not allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Connection is not authorized in this workspace")

    user_supplied_manual_endpoint = (
        not conn.is_shared
        and not conn.server_managed
        and conn.storage_endpoint_id is None
    )
    if user_supplied_manual_endpoint:
        try:
            details = resolve_connection_details(conn)
            validate_user_supplied_s3_endpoint(details.endpoint_url or "", field_name="Endpoint URL")
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Custom S3 endpoint is not allowed by outbound policy",
            ) from exc

    # Keep a minimal usage signal for UX (recently used sorting / hints).
    if metadata_only:
        context = S3ExecutionContext.from_connection(conn, metadata_only=True)
        context.browser_mode = "connection" if surface == "browser" and conn.is_shared else None
        return context
    if touch_usage:
        S3ConnectionsService(db).touch_usage_best_effort(conn)
    can_manage_iam = s3_connection_can_manage_iam(conn.capabilities)
    context = S3ExecutionContext.from_connection(
        conn,
        manager_capabilities=AccountCapabilities(
            can_manage_buckets=True,
            can_manage_iam=can_manage_iam if surface != "browser" else False,
            can_view_root_key=False,
            using_root_key=False,
        ),
    )
    context.browser_mode = "connection" if surface == "browser" and conn.is_shared else None
    return context

def manager_membership_capabilities(
    link: UserS3Account | EffectiveAccountLink,
) -> AccountCapabilities:
    is_account_admin = EffectiveAccessService.manager_account_allowed(link)
    if not is_account_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this account")
    return AccountCapabilities(
        can_manage_buckets=True,
        can_manage_iam=True,
        can_view_root_key=True,
        using_root_key=True,
    )


def _resolve_selected_execution_context(
    db: Session,
    user: User,
    *,
    s3_user_id: Optional[int],
    connection_id: Optional[int],
    ceph_admin_endpoint_id: Optional[int],
    surface: str,
    metadata_only: bool,
    is_storage_ops_surface: bool,
) -> S3ExecutionContext | None:
    if ceph_admin_endpoint_id is not None:
        if surface == "manager-browser":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Ceph Admin contexts are not available in Manager Browser",
            )
        return resolve_ceph_admin_browser_context(
            db,
            user,
            ceph_admin_endpoint_id,
            surface=surface,
            metadata_only=metadata_only,
        )
    if connection_id is not None:
        return _resolve_connection_context(
            db,
            user,
            connection_id,
            surface=surface,
            touch_usage=not is_storage_ops_surface,
            metadata_only=metadata_only,
        )
    if s3_user_id is not None:
        return _resolve_s3_user_context(
            db,
            user,
            s3_user_id,
            surface=surface,
            metadata_only=metadata_only,
        )
    return None


def _resolve_account_execution_context(
    db: Session,
    user: User,
    *,
    request: Request,
    account_id: Optional[int],
    surface: str,
    portal_browser: bool,
    metadata_only: bool,
) -> S3ExecutionContext:
    if surface == "browser" and not portal_browser:
        return _resolve_standalone_browser_account(db, user, request, account_id, metadata_only=metadata_only)

    if (
        not portal_browser
        and not app_settings_service.load_app_settings_for_db(
            db
        ).general.managed_rgw_accounts_enabled
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Managed RGW Accounts feature is disabled",
        )

    account, link = resolve_user_account_link(db, user, account_id, allow_default=False)
    if portal_browser:
        return resolve_portal_browser_context(
            db,
            user,
            account,
            link,
            request=request,
            metadata_only=metadata_only,
        )
    if surface == "manager-browser" and not (
        isinstance(link, EffectiveAccountLink) and link.manager_browser_allowed
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Manager Browser data access requires automatic access for this account "
                "or an explicit data-access grant on an Account administrator association"
            ),
        )

    capabilities = manager_membership_capabilities(link)
    if metadata_only:
        return S3ExecutionContext.from_account(account, manager_capabilities=capabilities)

    context = S3ExecutionContext.from_account_root_credentials(
        account, manager_capabilities=capabilities,
    )
    if not (context.access_key and context.secret_key):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Admin credentials are not configured for this account",
        )
    return context


def _resolve_standalone_browser_account(
    db: Session, user: User, request: Request, account_id: int | None, *, metadata_only: bool,
) -> S3ExecutionContext:
    effective = effective_access_service.EffectiveAccessService(db).resolve_user(user)
    mode = effective.browser_mode("account", account_id) if account_id is not None else None
    if mode is None:
        raise HTTPException(status_code=403, detail="Browser access is not authorized for this account")
    account = resolve_account_by_id(db, account_id)
    if mode == "portal":
        return resolve_portal_browser_context(
            db, user, account, effective.account_link_for(account_id),
            request=request, metadata_only=metadata_only, standalone=True,
        )
    capabilities = AccountCapabilities(can_manage_buckets=True)
    if metadata_only:
        context = S3ExecutionContext.from_account(account, manager_capabilities=capabilities)
    elif mode == "personal_iam":
        access_key, secret_key = _browser_managed_credentials(db, user, account)
        context = S3ExecutionContext.from_account(
            account, access_key=access_key, secret_key=secret_key,
            manager_capabilities=capabilities,
        )
    else:
        context = S3ExecutionContext.from_account_root_credentials(
            account, manager_capabilities=capabilities,
        )
    context.browser_mode = mode
    if not metadata_only and not (context.access_key and context.secret_key):
        raise HTTPException(status_code=503, detail="Browser credentials are unavailable")
    return context


def _resolve_user_execution_context(
    db: Session,
    user: User,
    *,
    request: Request,
    account_id: Optional[int],
    s3_user_id: Optional[int],
    connection_id: Optional[int],
    ceph_admin_endpoint_id: Optional[int],
    surface: str,
    portal_browser: bool,
    metadata_only: bool,
    is_storage_ops_surface: bool,
) -> S3ExecutionContext:
    if portal_browser and account_id is None:
        raise HTTPException(status_code=403, detail="Portal Browser requires a Portal account")
    selected = _resolve_selected_execution_context(
        db,
        user,
        s3_user_id=s3_user_id,
        connection_id=connection_id,
        ceph_admin_endpoint_id=ceph_admin_endpoint_id,
        surface=surface,
        metadata_only=metadata_only,
        is_storage_ops_surface=is_storage_ops_surface,
    )
    if selected is not None:
        return selected
    return _resolve_account_execution_context(
        db,
        user,
        request=request,
        account_id=account_id,
        surface=surface,
        portal_browser=portal_browser,
        metadata_only=metadata_only,
    )


def _apply_user_execution_destination(
    db: Session,
    user: User,
    execution_context: S3ExecutionContext,
    execution_endpoint_id: int,
    *,
    surface: str,
    portal_browser: bool,
    is_storage_ops_surface: bool,
) -> S3ExecutionContext:
    try:
        return ExecutionDestinationService(db).apply_user_override(
            user,
            execution_context,
            execution_endpoint_id,
            surface=surface,
            portal_browser=portal_browser,
            is_storage_ops_surface=is_storage_ops_surface,
        )
    except ExecutionDestinationError as exc:
        error_by_reason = {
            "unavailable_context": (
                status.HTTP_403_FORBIDDEN,
                "Execution endpoint override is not available for this context",
            ),
            "missing_origin": (
                status.HTTP_400_BAD_REQUEST,
                "Selected context has no configured storage endpoint",
            ),
            "temporary_credentials": (
                status.HTTP_403_FORBIDDEN,
                "RGW multisite endpoint switching is not available for temporary connection credentials",
            ),
            "not_allowed": (
                status.HTTP_403_FORBIDDEN,
                "RGW multisite endpoint switching is not allowed for this user or context",
            ),
            "destination_not_found": (
                status.HTTP_404_NOT_FOUND,
                "Execution endpoint not found",
            ),
            "incompatible_destination": (
                status.HTTP_400_BAD_REQUEST,
                "Execution endpoint is not in the same RGW realm and zonegroup",
            ),
        }
        status_code, detail = error_by_reason[exc.reason]
        raise HTTPException(
            status_code=status_code,
            detail=detail,
        ) from exc


def get_s3_execution_context(
    request: Request,
    context_ref: Optional[str] = Query(default=None, alias="context_id"),
    execution_endpoint_id: Annotated[Optional[int], Query(gt=0)] = None,
    actor: ManagerActor = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> S3ExecutionContext:
    return resolve_s3_execution_context(
        request,
        context_ref,
        actor,
        db,
        execution_endpoint_id=execution_endpoint_id,
    )


_LEGACY_OPENSTACK_RESTRICTED_NAMESPACES = ("storage-ops", "ceph-admin", "portal", "admin")


def _legacy_openstack_namespace_blocked(request: Request) -> bool:
    if getattr(request.state, "declared_execution_surface", None) is not None:
        return False
    return any(
        path_matches_prefix(str(request.url.path), f"{API_PREFIX}/{prefix}")
        for prefix in _LEGACY_OPENSTACK_RESTRICTED_NAMESPACES
    )


def _resolve_openstack_execution_context(
    request: Request,
    context_ref: str,
    actor: ManagerActor,
    db: Session,
    *,
    metadata_only: bool,
    resolution: ResolvedExecutionSurface,
    requested_execution_endpoint_id: Optional[int],
) -> S3ExecutionContext:
    if requested_execution_endpoint_id is not None:
        raise HTTPException(403, "Execution endpoint override is not available for OpenStack contexts")

    from app.routers.dependencies_internal.auth_session import current_auth_session
    from app.services.openstack_service import OpenStackService

    if not isinstance(actor, User) or request.headers.get("authorization"):
        raise HTTPException(403, "OpenStack contexts require an interactive UI session")
    # The resolved surface carries the workspace restrictions: Portal Browser
    # requests and the Storage Ops surface never serve OpenStack contexts.
    if resolution.portal_browser or resolution.storage_ops:
        raise HTTPException(403, "OpenStack context is not available in this workspace")
    # Requests without a declared route group keep the historical namespace
    # guard: only the declared surfaces may resolve OpenStack contexts.
    if _legacy_openstack_namespace_blocked(request):
        raise HTTPException(403, "OpenStack context is not available in this workspace")
    auth = current_auth_session(request, db)
    return OpenStackService(db).resolve(
        actor,
        auth.id,
        context_ref,
        metadata_only=metadata_only,
    )


def _execution_surface_context(
    request: Request,
    workspace: Optional[str],
) -> ResolvedExecutionSurface:
    """Reuse the single memoized surface resolution for every consumer."""
    return resolve_execution_surface(request, workspace=workspace)


def _resolve_actor_requested_endpoint(
    request: Request,
    actor: ManagerActor,
    db: Session,
    requested_execution_endpoint_id: Optional[int],
) -> Optional[str]:
    requested_endpoint = normalize_s3_endpoint(request.headers.get("X-S3-Endpoint"))
    if not isinstance(actor, ManagerSessionPrincipal):
        return None
    if requested_execution_endpoint_id is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Execution endpoint override is not available for S3 sessions",
        )
    return resolve_requested_session_endpoint(db, actor, requested_endpoint)


def resolve_s3_execution_context(
    request: Request,
    context_ref: Optional[str],
    actor: ManagerActor,
    db: Session,
    *,
    metadata_only: bool = False,
    workspace: Optional[str] = None,
    execution_endpoint_id: Optional[int] = None,
) -> S3ExecutionContext:
    """Share exact-context authorization with read-only transfer-policy resolution."""
    requested_execution_endpoint_id = execution_endpoint_id
    resolution = _execution_surface_context(request, workspace)
    surface = resolution.surface.value
    portal_browser = resolution.portal_browser
    is_storage_ops_surface = resolution.storage_ops
    if portal_browser and not isinstance(actor, User):
        raise HTTPException(status_code=403, detail="Portal Browser requires a Portal user session")
    if (
        surface == "browser" and not portal_browser
        and not str(context_ref or "").startswith("ceph-admin-")
        and not effective_access_service.standalone_browser_enabled(app_settings_service.load_app_settings_for_db(db).general)
    ):
        raise HTTPException(status_code=403, detail="Standalone Browser is disabled")
    if isinstance(context_ref, str) and context_ref.startswith("os-"):
        return _resolve_openstack_execution_context(
            request,
            context_ref,
            actor,
            db,
            metadata_only=metadata_only,
            resolution=resolution,
            requested_execution_endpoint_id=requested_execution_endpoint_id,
        )
    account_id, s3_user_id, connection_id, ceph_admin_endpoint_id = _parse_execution_context_selector(context_ref)
    requested_endpoint = _resolve_actor_requested_endpoint(
        request,
        actor,
        db,
        requested_execution_endpoint_id,
    )
    if isinstance(actor, User):
        execution_context = _resolve_user_execution_context(
            db,
            actor,
            request=request,
            account_id=account_id,
            s3_user_id=s3_user_id,
            connection_id=connection_id,
            ceph_admin_endpoint_id=ceph_admin_endpoint_id,
            surface=surface,
            portal_browser=portal_browser,
            metadata_only=metadata_only,
            is_storage_ops_surface=is_storage_ops_surface,
        )
        if requested_execution_endpoint_id is None:
            return execution_context
        return _apply_user_execution_destination(
            db,
            actor,
            execution_context,
            requested_execution_endpoint_id,
            surface=surface,
            portal_browser=portal_browser,
            is_storage_ops_surface=is_storage_ops_surface,
        )
    return resolve_manager_session_execution_context(
        db,
        actor,
        account_id=account_id,
        s3_user_id=s3_user_id,
        connection_id=connection_id,
        ceph_admin_endpoint_id=ceph_admin_endpoint_id,
        surface=surface,
        requested_endpoint=requested_endpoint,
        metadata_only=metadata_only,
    )
