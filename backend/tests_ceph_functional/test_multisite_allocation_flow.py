# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Qualify organization allocations scoped to an RGW multisite realm.

The scenario runs only against a lab whose default Ceph endpoint declares a
complete realm/zonegroup/zone topology. It proves that a realm allocation
resolves to a canonical member endpoint, that one organization holds a single
allocation per realm, and that the provision/quota/delete ledger cycle works
through that endpoint. Uncertain quota changes and deletions are reconciled
against RGW using the same workflow as in production.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

import pytest

from .clients import BackendAPIError, BackendSession
from .config import CephTestSettings


GIB = 1024**3


def _rand_suffix(length: int = 8) -> str:
    return uuid.uuid4().hex[:length]


def _realm_endpoint_pair(session: BackendSession) -> tuple[dict[str, Any], dict[str, Any] | None]:
    endpoints = session.get("/admin/storage-endpoints")
    origin = next(
        (
            endpoint
            for endpoint in endpoints
            if endpoint.get("is_default") and endpoint.get("provider") == "ceph"
        ),
        None,
    )
    if origin is None:
        pytest.skip("Realm allocations require a default Ceph endpoint")
    realm_id = str(origin.get("realm_id") or "").strip()
    zonegroup_id = str(origin.get("zonegroup_id") or "").strip()
    zone_id = str(origin.get("zone_id") or "").strip()
    if not (realm_id and zonegroup_id and zone_id):
        pytest.skip(
            "Default Ceph endpoint does not declare the realm/zonegroup/zone "
            "metadata required by a realm allocation"
        )
    peer = next(
        (
            endpoint
            for endpoint in endpoints
            if int(endpoint["id"]) != int(origin["id"])
            and endpoint.get("provider") == "ceph"
            and str(endpoint.get("realm_id") or "").strip() == realm_id
            and str(endpoint.get("zonegroup_id") or "").strip() == zonegroup_id
        ),
        None,
    )
    return origin, peer


def _create_organization(session: BackendSession, prefix: str) -> int:
    organization = session.post(
        "/admin/organizations",
        json={"name": f"{prefix}-realm-{_rand_suffix(6)}"},
        expected_status=201,
    )
    return int(organization["id"])


def _create_realm_allocation(
    session: BackendSession, organization_id: int, endpoint_id: int, *, capacity_bytes: int,
) -> dict[str, Any]:
    return session.post(
        f"/admin/organizations/{organization_id}/allocations",
        json={"storage_endpoint_id": endpoint_id, "capacity_bytes": capacity_bytes},
        expected_status=201,
    )


def _settle_operation(
    session: BackendSession,
    allocation_url: str,
    operation: dict[str, Any],
    *,
    timeout: float = 180.0,
) -> dict[str, Any]:
    """Wait for the delegate's operation receipt, including terminal states."""
    status_url = f"{allocation_url}/operations/{operation['id']}"
    reconcile_url = f"/admin{allocation_url}/reconcile"
    deadline = time.monotonic() + timeout
    while operation["state"] in {"reserved", "applying", "uncertain"} and time.monotonic() < deadline:
        if operation["state"] == "uncertain":
            # Provisioning needs explicit external recovery when the effect is ambiguous.
            if operation["action"] == "provision":
                break
            session.post(reconcile_url, expected_status=204)
        time.sleep(2.0)
        operation = session.get(status_url)
    assert operation["state"] == "confirmed", f"Allocation operation did not confirm: {operation}"
    return operation


def _cleanup_allocation(session: BackendSession, organization_id: int, allocation_id: int) -> None:
    session.delete(
        f"/admin/organizations/{organization_id}/allocations/{allocation_id}",
        expected_status=204,
    )


def _cleanup_organization(session: BackendSession, organization_id: int) -> None:
    session.delete(f"/admin/organizations/{organization_id}", expected_status=204)


@pytest.mark.ceph_functional
def test_realm_allocation_is_unique_per_realm(
    super_admin_session: BackendSession,
    ceph_test_settings: CephTestSettings,
) -> None:
    origin, peer = _realm_endpoint_pair(super_admin_session)
    realm_id = str(origin["realm_id"]).strip()
    organization_id = _create_organization(super_admin_session, ceph_test_settings.test_prefix)
    allocation: dict[str, Any] | None = None
    try:
        allocation = _create_realm_allocation(
            super_admin_session, organization_id, int(origin["id"]), capacity_bytes=16 * GIB,
        )
        assert allocation["scope_kind"] == "realm"
        assert allocation["scope_key"] == realm_id

        conflict = super_admin_session.post(
            f"/admin/organizations/{organization_id}/allocations",
            json={"storage_endpoint_id": int((peer or origin)["id"]), "capacity_bytes": 16 * GIB},
            expected_status=400,
        )
        assert "storage scope" in str(conflict.get("detail") or conflict)
    finally:
        if allocation is not None:
            _cleanup_allocation(super_admin_session, organization_id, int(allocation["id"]))
        _cleanup_organization(super_admin_session, organization_id)


@pytest.mark.ceph_functional
def test_realm_allocation_runs_the_provision_quota_delete_cycle(
    super_admin_session: BackendSession,
    ceph_test_settings: CephTestSettings,
) -> None:
    origin, _peer = _realm_endpoint_pair(super_admin_session)
    realm_id = str(origin["realm_id"]).strip()
    endpoint_id = int(origin["id"])
    actor_id = int(super_admin_session.get("/users/me")["id"])
    organization_id = _create_organization(super_admin_session, ceph_test_settings.test_prefix)
    grant_url = f"/admin/organizations/{organization_id}/administrators/user/{actor_id}"
    allocation: dict[str, Any] | None = None
    grant_created = False
    resource_id: int | None = None
    delete_payload = {"request_id": str(uuid.uuid4()), "confirmed": True}
    try:
        super_admin_session.put(grant_url, expected_status=204)
        grant_created = True
        allocation = _create_realm_allocation(
            super_admin_session, organization_id, endpoint_id, capacity_bytes=16 * GIB,
        )
        assert allocation["scope_kind"] == "realm"
        assert allocation["scope_key"] == realm_id
        allocation_id = int(allocation["id"])
        allocation_url = f"/organizations/{organization_id}/allocations/{allocation_id}"

        try:
            provisioned = super_admin_session.post(
                f"{allocation_url}/accounts",
                json={
                    "request_id": str(uuid.uuid4()),
                    "name": f"{ceph_test_settings.test_prefix}-realm-{_rand_suffix()}",
                    "email": f"{_rand_suffix(6)}@example.com",
                    "quota_bytes": GIB,
                    "quota_max_objects": 100,
                },
                expected_status=(200, 202),
            )
        except BackendAPIError as exc:
            if exc.status_code == 400 and "qualified umbrella release" in str(exc.payload):
                pytest.skip("The allocation account lifecycle requires Ceph Umbrella")
            raise
        provisioned = _settle_operation(super_admin_session, allocation_url, provisioned)
        assert provisioned["action"] == "provision"
        assert provisioned["target_bytes"] == GIB
        resource_id = int(provisioned["resource_id"])
        assert provisioned["rgw_identifier"]

        detail = super_admin_session.get(f"/admin/organizations/{organization_id}")
        tracked = next(row for row in detail["allocations"] if int(row["id"]) == allocation_id)
        assert tracked["assigned_bytes"] == GIB
        assert tracked["available_bytes"] == 15 * GIB

        changed = super_admin_session.put(
            f"{allocation_url}/resources/account/{resource_id}/quota",
            json={"request_id": str(uuid.uuid4()), "quota_bytes": 2 * GIB},
            expected_status=(200, 202),
        )
        assert _settle_operation(super_admin_session, allocation_url, changed)["target_bytes"] == 2 * GIB
        account = super_admin_session.get(f"/admin/accounts/{resource_id}")
        assert account["quota_max_size_bytes"] == 2 * GIB

        delete_url = f"{allocation_url}/resources/account/{resource_id}/delete"
        deleted = super_admin_session.post(
            delete_url, json=delete_payload, expected_status=(200, 202),
        )
        deleted = _settle_operation(super_admin_session, allocation_url, deleted)
        resource_id = None
        assert super_admin_session.post(delete_url, json=delete_payload) == deleted
        detail = super_admin_session.get(f"/admin/organizations/{organization_id}")
        tracked = next(row for row in detail["allocations"] if int(row["id"]) == allocation_id)
        assert tracked["assigned_bytes"] == 0
    finally:
        if resource_id is not None and allocation is not None:
            # Surface a leaked RGW identity instead of hiding it behind cleanup.
            deleted = super_admin_session.post(
                f"{allocation_url}/resources/account/{resource_id}/delete",
                json=delete_payload, expected_status=(200, 202),
            )
            _settle_operation(super_admin_session, allocation_url, deleted)
        if allocation is not None:
            _cleanup_allocation(super_admin_session, organization_id, int(allocation["id"]))
        if grant_created:
            super_admin_session.delete(grant_url, expected_status=204)
        _cleanup_organization(super_admin_session, organization_id)
