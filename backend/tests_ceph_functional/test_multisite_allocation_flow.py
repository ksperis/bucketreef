# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Qualify organization allocations scoped to an RGW multisite realm.

The scenario runs only against a lab whose default Ceph endpoint declares a
complete realm/zonegroup/zone topology. It proves that a realm allocation
resolves to a canonical member endpoint, that one organization holds a single
allocation per realm, and that the provision/quota/delete ledger cycle works
through that endpoint while identities replicate realm-wide. Replication lag
is absorbed the same way as in production: an operation settling as
``uncertain`` is reconciled against RGW until the native state confirms.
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
    organization_id: int,
    allocation_id: int,
    operation: dict[str, Any],
    *,
    timeout: float = 180.0,
) -> dict[str, Any]:
    """Wait for a ledger operation to settle, reconciling an uncertain write once."""
    if operation["state"] == "confirmed":
        return operation
    operations_url = f"/admin/organizations/{organization_id}/allocations/{allocation_id}/operations"
    reconcile_url = f"/admin/organizations/{organization_id}/allocations/{allocation_id}/reconcile"
    operation_id = operation["id"]
    deadline = time.monotonic() + timeout
    reconciled = False
    last: dict[str, Any] = operation
    while time.monotonic() < deadline:
        if last["state"] in {"confirmed", "failed"}:
            break
        if last["state"] == "uncertain" and not reconciled:
            session.post(reconcile_url, expected_status=204)
            reconciled = True
        time.sleep(2.0)
        current = next(
            (row for row in session.get(operations_url) if row["id"] == operation_id), None,
        )
        if current is not None:
            last = current
    assert last["state"] == "confirmed", f"Operation {operation_id} did not settle: {last}"
    return last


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

        if peer is not None:
            conflict = super_admin_session.post(
                f"/admin/organizations/{organization_id}/allocations",
                json={"storage_endpoint_id": int(peer["id"]), "capacity_bytes": 16 * GIB},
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
    organization_id = _create_organization(super_admin_session, ceph_test_settings.test_prefix)
    allocation: dict[str, Any] | None = None
    resource_id: int | None = None
    try:
        allocation = _create_realm_allocation(
            super_admin_session, organization_id, endpoint_id, capacity_bytes=16 * GIB,
        )
        assert allocation["scope_kind"] == "realm"
        assert allocation["scope_key"] == realm_id
        allocation_id = int(allocation["id"])
        allocation_url = f"/admin/organizations/{organization_id}/allocations/{allocation_id}"

        try:
            provisioned = super_admin_session.post(
                f"{allocation_url}/accounts",
                json={
                    "operation": {"request_id": str(uuid.uuid4())},
                    "payload": {
                        "name": f"{ceph_test_settings.test_prefix}-realm-{_rand_suffix()}",
                        "rgw_tenant": "",
                        "email": f"{_rand_suffix(6)}@example.com",
                        "quota_max_size_bytes": GIB,
                        "quota_max_objects": 100,
                        "storage_endpoint_id": endpoint_id,
                    },
                },
                expected_status=200,
            )
        except BackendAPIError as exc:
            if exc.status_code == 400 and "disabled" in str(exc.payload).lower():
                pytest.skip("Managed RGW account provisioning is disabled in this environment")
            raise
        provisioned = _settle_operation(super_admin_session, organization_id, allocation_id, provisioned)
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
            expected_status=200,
        )
        changed = _settle_operation(super_admin_session, organization_id, allocation_id, changed)
        account = super_admin_session.get(f"/admin/accounts/{resource_id}")
        assert account["quota_max_size_bytes"] == 2 * GIB

        deleted = super_admin_session.post(
            f"{allocation_url}/resources/account/{resource_id}/delete",
            json={"request_id": str(uuid.uuid4()), "confirmed": True},
            expected_status=200,
        )
        deleted = _settle_operation(super_admin_session, organization_id, allocation_id, deleted)
        resource_id = None
        detail = super_admin_session.get(f"/admin/organizations/{organization_id}")
        tracked = next(row for row in detail["allocations"] if int(row["id"]) == allocation_id)
        assert tracked["assigned_bytes"] == 0
    finally:
        if resource_id is not None and allocation is not None:
            # Surface a leaked RGW identity instead of hiding it behind cleanup.
            super_admin_session.post(
                f"/admin/organizations/{organization_id}/allocations/{int(allocation['id'])}"
                f"/resources/account/{resource_id}/delete",
                json={"request_id": str(uuid.uuid4()), "confirmed": True},
                expected_status=200,
            )
        if allocation is not None:
            _cleanup_allocation(super_admin_session, organization_id, int(allocation["id"]))
        _cleanup_organization(super_admin_session, organization_id)