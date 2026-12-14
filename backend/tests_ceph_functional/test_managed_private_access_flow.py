# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import uuid

import pytest

from .clients import BackendSession
from .config import CephTestSettings
from .resources import ResourceTracker


def _bucket_name(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}-private-access"


@pytest.mark.ceph_functional
def test_standalone_browser_personal_iam_preserves_managed_identity(
    ceph_test_settings: CephTestSettings,
    super_admin_session: BackendSession,
    provisioned_account,
    resource_tracker: ResourceTracker,
) -> None:
    account_id = provisioned_account.account_id
    manager_session: BackendSession = provisioned_account.manager_session
    manager_user_id = provisioned_account.manager_user_id
    audit_path = f"/admin/access-audit/managed-access/{manager_user_id}"

    def set_browser_mode(mode: str | None) -> None:
        super_admin_session.patch(
            f"/admin/users/{manager_user_id}",
            json={
                "account_links": [{
                    "account_id": account_id,
                    "manager_role": "account_administrator",
                    "portal_role": None,
                    "allow_manager_browser_data_access": True,
                    "browser_mode": mode,
                }]
            },
            expected_status=200,
        )

    def native_access() -> list[dict]:
        return [
            item for item in super_admin_session.get(audit_path)
            if item["resource_kind"] == "account"
            and int(item["resource_id"]) == account_id
        ]

    account_context = manager_session.get(
        "/manager/context",
        params={"context_id": account_id, "include_limits": "true"},
    )
    assert "manager_private_access_enabled" not in account_context
    assert "manager_private_access_state" not in account_context

    bucket_name = _bucket_name(ceph_test_settings.test_prefix)
    manager_session.post(
        "/manager/buckets",
        params={"context_id": account_id},
        json={"name": bucket_name, "versioning": False},
        expected_status=201,
    )
    resource_tracker.track_bucket(account_id, bucket_name)

    set_browser_mode("personal_iam")
    try:
        pending, = native_access()
        assert pending["id"] is None
        assert pending["state"] == "pending"
        assert pending["mode"] == "personal_iam"
        assert pending["browser_available"] is True

        access_id = None
        for _ in range(2):
            buckets = manager_session.get(
                "/browser/buckets/search",
                params={"context_id": account_id, "search": bucket_name, "exact": True},
                headers={"X-S3-Workspace": ""},
            )
            assert any(item["name"] == bucket_name for item in buckets["items"])
            active, = native_access()
            assert active["state"] == "active"
            assert active["mode"] == "personal_iam"
            assert active["browser_available"] is True
            assert active["id"] is not None
            if access_id is None:
                access_id = active["id"]
            assert active["id"] == access_id
            assert "self_service" not in active
            assert "secret_access_key" not in active

        profile = manager_session.get("/connections/managed-access")
        assert any(item == active for item in profile)
        connections = manager_session.get("/connections")
        assert not any(item.get("server_managed") for item in connections)
    finally:
        # Grant removal and native cleanup are explicit, and scoped to the test account.
        set_browser_mode(None)
        for record in native_access():
            if record["id"] is not None:
                assert record["state"] == "retained"
                assert record["browser_available"] is False
                super_admin_session.delete(
                    f"{audit_path}/{record['id']}",
                    expected_status=204,
                )
    assert native_access() == []
