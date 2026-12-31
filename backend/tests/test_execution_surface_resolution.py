# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Parity tests for the typed execution surface contract.

These tests guard the migration from the historical path inference to the
surface declared by each route group: the declared resolution must stay
identical to the inference for every reachable request shape, the explicit
direct-transfer-policy workspace must keep priority, and the resolution must
be computed once per request.
"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.routers.dependencies_internal.execution_surface import (
    BROWSER_WORKSPACE_MANAGER,
    BROWSER_WORKSPACE_PORTAL,
    BROWSER_WORKSPACE_STANDALONE,
    ExecutionSurface,
    ResolvedExecutionSurface,
    declare_execution_surface,
    resolve_execution_surface,
    validated_browser_workspace,
)


def _request(path: str, *, workspace: str | None = None):
    headers = {"X-S3-Workspace": workspace} if workspace is not None else {}
    return SimpleNamespace(
        url=SimpleNamespace(path=path),
        headers=headers,
        method="GET",
        state=SimpleNamespace(),
    )


def _declare(request, surface: ExecutionSurface, *, storage_ops: bool = False):
    declare_execution_surface(surface, storage_ops=storage_ops)(request)


_LEGACY_MATRIX = [
    # (path, workspace header, expected resolution)
    ("/api/browser/buckets/search", None, ResolvedExecutionSurface(ExecutionSurface.BROWSER, False, False)),
    ("/api/browser/buckets/search", BROWSER_WORKSPACE_STANDALONE, ResolvedExecutionSurface(ExecutionSurface.BROWSER, False, False)),
    ("/api/browser/buckets/search", BROWSER_WORKSPACE_MANAGER, ResolvedExecutionSurface(ExecutionSurface.MANAGER_BROWSER, False, False)),
    ("/api/browser/buckets/search", BROWSER_WORKSPACE_PORTAL, ResolvedExecutionSurface(ExecutionSurface.BROWSER, True, False)),
    ("/api/browser-legacy/buckets/search", BROWSER_WORKSPACE_MANAGER, ResolvedExecutionSurface(ExecutionSurface.MANAGER, False, False)),
    ("/api/manager/buckets", BROWSER_WORKSPACE_MANAGER, ResolvedExecutionSurface(ExecutionSurface.MANAGER, False, False)),
    ("/api/storage-ops/buckets", None, ResolvedExecutionSurface(ExecutionSurface.MANAGER, False, True)),
    ("/api/storage-ops/buckets", BROWSER_WORKSPACE_PORTAL, ResolvedExecutionSurface(ExecutionSurface.MANAGER, False, True)),
    ("/api/me/execution-contexts", None, ResolvedExecutionSurface(ExecutionSurface.MANAGER, False, False)),
]


@pytest.mark.parametrize(("path", "workspace", "expected"), _LEGACY_MATRIX)
def test_legacy_inference_matrix(path, workspace, expected):
    # Without a declaration the historical inference is unchanged.
    assert resolve_execution_surface(_request(path, workspace=workspace)) == expected


@pytest.mark.parametrize(("path", "workspace", "expected"), _LEGACY_MATRIX)
def test_declared_surface_matches_the_legacy_inference(path, workspace, expected):
    # Each route group declares its surface; the resolution must stay
    # identical to the inference it replaces for every reachable shape.
    declared = {
        "/api/browser": (ExecutionSurface.BROWSER, False),
        "/api/browser-legacy": (ExecutionSurface.MANAGER, False),
        "/api/manager": (ExecutionSurface.MANAGER, False),
        "/api/storage-ops": (ExecutionSurface.MANAGER, True),
        "/api/me": (ExecutionSurface.MANAGER, False),
    }
    matches = [
        (prefix, value)
        for prefix, value in declared.items()
        if path.startswith(prefix)
    ]
    _prefix, (surface, storage_ops) = max(matches, key=lambda item: len(item[0]))
    request = _request(path, workspace=workspace)
    _declare(request, surface, storage_ops=storage_ops)
    assert resolve_execution_surface(request) == expected


@pytest.mark.parametrize(
    ("workspace", "expected"),
    [
        ("manager", ResolvedExecutionSurface(ExecutionSurface.MANAGER_BROWSER, False, False)),
        ("browser", ResolvedExecutionSurface(ExecutionSurface.BROWSER, False, False)),
        ("ceph-admin", ResolvedExecutionSurface(ExecutionSurface.BROWSER, False, False)),
        ("portal", ResolvedExecutionSurface(ExecutionSurface.BROWSER, True, False)),
    ],
)
def test_transfer_policy_workspace_overrides_the_declared_surface(workspace, expected):
    request = _request("/api/browser/direct-transfer-policy")
    _declare(request, ExecutionSurface.BROWSER)
    assert resolve_execution_surface(request, workspace=workspace) == expected


def test_resolution_is_memoized_and_rejects_invalid_workspaces():
    request = _request("/api/browser/buckets/search", workspace="bogus-workspace")
    _declare(request, ExecutionSurface.BROWSER)

    with pytest.raises(HTTPException) as exc:
        resolve_execution_surface(request)
    assert exc.value.status_code == 403
    assert exc.value.detail == "Browser workspace surface is not authorized"

    valid = _request("/api/browser/buckets/search", workspace=BROWSER_WORKSPACE_MANAGER)
    _declare(valid, ExecutionSurface.BROWSER)
    first = resolve_execution_surface(valid)
    assert resolve_execution_surface(valid) is first
    assert first == ResolvedExecutionSurface(ExecutionSurface.MANAGER_BROWSER, False, False)


def test_explicit_workspace_is_not_shadowed_by_the_memoized_header_resolution():
    # The router-level Portal allow-list resolves the declared surface first;
    # the direct-transfer-policy contract then names its workspace explicitly
    # and must not receive the memoized header-based resolution.
    request = _request("/api/browser/direct-transfer-policy")
    _declare(request, ExecutionSurface.BROWSER)
    assert resolve_execution_surface(request) == ResolvedExecutionSurface(
        ExecutionSurface.BROWSER, False, False
    )
    assert resolve_execution_surface(request, workspace="portal") == ResolvedExecutionSurface(
        ExecutionSurface.BROWSER, True, False
    )


def test_validated_browser_workspace_accepts_only_the_canonical_values():
    for workspace in (BROWSER_WORKSPACE_STANDALONE, BROWSER_WORKSPACE_MANAGER, BROWSER_WORKSPACE_PORTAL):
        assert validated_browser_workspace(_request("/api/browser/settings", workspace=workspace)) == workspace
    with pytest.raises(HTTPException) as exc:
        validated_browser_workspace(_request("/api/browser/settings", workspace="storage-ops"))
    assert exc.value.status_code == 403