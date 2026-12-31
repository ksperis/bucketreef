# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Typed execution surface declared by route groups.

Each route group declares the surface its routes execute on; the declared
surface plus the validated embedded Browser workspace header resolve once per
request and are reused by every consumer (execution contexts, OpenStack
resolution, Portal route allow-list and the direct-transfer policy). The
historical path inference is kept as a fallback until every route group
declares its surface, guarded by parity tests.
"""
from __future__ import annotations

from enum import Enum
from typing import NamedTuple, Optional

from fastapi import HTTPException, Request, status

from app.core.config import API_PREFIX
from app.utils.request_paths import path_matches_prefix

from .workspace_context import browser_workspace_header


class ExecutionSurface(str, Enum):
    """Execution surface of a route group.

    Values match the surface strings consumed by the access services
    (EffectiveAccessService, ExecutionDestinationService, session and Ceph
    Admin context resolvers).
    """

    MANAGER = "manager"
    BROWSER = "browser"
    MANAGER_BROWSER = "manager-browser"


# Accepted X-S3-Workspace values inside the Browser surface; any other value
# is rejected before an embedded mode is resolved.
BROWSER_WORKSPACE_STANDALONE = ""
BROWSER_WORKSPACE_MANAGER = "manager-browser"
BROWSER_WORKSPACE_PORTAL = "portal"
_ALLOWED_BROWSER_WORKSPACES = frozenset(
    {
        BROWSER_WORKSPACE_STANDALONE,
        BROWSER_WORKSPACE_MANAGER,
        BROWSER_WORKSPACE_PORTAL,
    }
)


class DeclaredExecutionSurface(NamedTuple):
    """Surface declared by a route group at its mount point."""

    surface: ExecutionSurface
    storage_ops: bool = False


class ResolvedExecutionSurface(NamedTuple):
    """The single per-request surface resolution reused by every consumer."""

    surface: ExecutionSurface
    portal_browser: bool
    storage_ops: bool


def declare_execution_surface(
    surface: ExecutionSurface,
    *,
    storage_ops: bool = False,
):
    """Router-group dependency stamping the surface declared by the group."""

    def _declare(request: Request) -> None:
        request.state.declared_execution_surface = DeclaredExecutionSurface(
            surface, storage_ops
        )

    return _declare


def validated_browser_workspace(request: Optional[Request]) -> str:
    """Single validation of the embedded Browser workspace header."""
    workspace = browser_workspace_header(request)
    if workspace not in _ALLOWED_BROWSER_WORKSPACES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Browser workspace surface is not authorized",
        )
    return workspace


def resolve_execution_surface(
    request: Request,
    *,
    workspace: Optional[str] = None,
) -> ResolvedExecutionSurface:
    """Resolve the execution surface once per request and memoize it.

    Priority: the explicit workspace of the direct-transfer policy contract,
    then the surface declared by the route group, then the historical path
    inference kept until every route group declares its surface. Only the
    header-based resolution is memoized: an explicit workspace names the
    contract of the direct-transfer policy route and is always recomputed so
    it can never be shadowed by the router-level header resolution.
    """
    if workspace is None:
        cached = getattr(request.state, "resolved_execution_surface", None)
        if cached is not None:
            return cached
    resolved = _resolve_execution_surface(request, workspace=workspace)
    if workspace is None:
        request.state.resolved_execution_surface = resolved
    return resolved


def _resolve_execution_surface(
    request: Request,
    *,
    workspace: Optional[str],
) -> ResolvedExecutionSurface:
    if workspace is not None:
        # The direct-transfer policy names its workspace explicitly; the
        # Manager workspace embeds the Browser surface.
        surface = (
            ExecutionSurface.MANAGER_BROWSER
            if workspace == "manager"
            else ExecutionSurface.BROWSER
        )
        return ResolvedExecutionSurface(
            surface,
            portal_browser=workspace == "portal",
            storage_ops=False,
        )
    declared = getattr(request.state, "declared_execution_surface", None)
    if declared is not None:
        if declared.surface is ExecutionSurface.BROWSER:
            embedded = validated_browser_workspace(request)
            return ResolvedExecutionSurface(
                ExecutionSurface.MANAGER_BROWSER
                if embedded == BROWSER_WORKSPACE_MANAGER
                else ExecutionSurface.BROWSER,
                portal_browser=embedded == BROWSER_WORKSPACE_PORTAL,
                storage_ops=declared.storage_ops,
            )
        return ResolvedExecutionSurface(
            declared.surface,
            portal_browser=False,
            storage_ops=declared.storage_ops,
        )
    return _legacy_inferred_execution_surface(request)


def _legacy_inferred_execution_surface(
    request: Request,
) -> ResolvedExecutionSurface:
    """Historical inference, kept for route groups without a declaration.

    Mirrors the former resolve_workspace_surface/is_portal_browser_request
    pair plus the Storage Ops path check, without the router-level header
    validation (which only ever ran inside the Browser route group).
    """
    path = str(request.url.path)
    storage_ops = path_matches_prefix(path, f"{API_PREFIX}/storage-ops")
    if path_matches_prefix(path, f"{API_PREFIX}/browser"):
        workspace = browser_workspace_header(request)
        if workspace == BROWSER_WORKSPACE_MANAGER:
            return ResolvedExecutionSurface(
                ExecutionSurface.MANAGER_BROWSER, False, storage_ops
            )
        return ResolvedExecutionSurface(
            ExecutionSurface.BROWSER,
            workspace == BROWSER_WORKSPACE_PORTAL,
            storage_ops,
        )
    return ResolvedExecutionSurface(ExecutionSurface.MANAGER, False, storage_ops)