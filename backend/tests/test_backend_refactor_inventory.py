# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from pathlib import Path

from scripts.backend_refactor_inventory import _mounted_route_inventory, render_markdown


def test_backend_refactor_inventory_renders_core_sections():
    backend_root = Path(__file__).resolve().parents[1]

    report = render_markdown(backend_root, largest_limit=3)

    assert "# Backend refactor inventory" in report
    assert "## Top-level size" in report
    assert "## Refactor and hardening signals" in report
    assert "## Router mutation/audit matrix" in report
    assert "`services`" in report
    assert "`detail=str(exc)`" in report
    # Purely lexical counters must never pose as measurements.
    assert "indicative" in report
    assert "Admin sensitive-route contract" in report


def test_backend_refactor_inventory_mounted_counts_match_openapi():
    backend_root = Path(__file__).resolve().parents[1]

    mounted = _mounted_route_inventory(backend_root)
    assert mounted is not None, "the inventory must count the routes the app mounts"

    import app.main

    openapi = app.main.app.openapi()
    expected = sum(
        1
        for item in openapi["paths"].values()
        for method in item
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    )
    assert mounted["total"] == expected

    per_file = {label: routes for label, routes, _ in mounted["per_file"]}
    # Secondary routers mounted from the same modules must be attributed to
    # their source file instead of being missed by the lexical decorators.
    assert per_file.get("app/routers/auth_local.py", 0) > 0
    assert per_file.get("app/routers/execution_contexts.py", 0) > 0
