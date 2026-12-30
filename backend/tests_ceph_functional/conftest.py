# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Generator

import pytest
import requests

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from .clients import BackendAPIError, BackendAuthenticator, BackendSession, CephVerifier  # noqa: E402
from .config import CephTestSettings, load_settings  # noqa: E402
from .resources import ResourceTracker  # noqa: E402
from .summary import RunSummary  # noqa: E402


@dataclass
class S3AccountTestContext:
    account_id: int
    account_name: str
    rgw_account_id: str | None
    root_user_uid: str | None
    manager_session: BackendSession
    manager_user_id: int
    manager_email: str


@dataclass(frozen=True)
class CephAdminEndpointTestContext:
    endpoint_id: int
    name: str
    is_default: bool
    can_admin: bool
    can_accounts: bool
    can_metrics: bool
    admin_warning: str | None


def pytest_configure(config: pytest.Config) -> None:
    config._ceph_summary = RunSummary()  # type: ignore[attr-defined]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    summary: RunSummary | None = getattr(item.config, "_ceph_summary", None)  # type: ignore[attr-defined]
    if not summary:
        return
    rep = outcome.get_result()
    if rep.when == "setup" and rep.failed:
        summary.record(item.nodeid, "setup_error", rep.duration)
    elif rep.when == "call":
        status = "failed" if rep.failed else "skipped" if rep.skipped else "passed"
        summary.record(item.nodeid, status, rep.duration)
    elif rep.when == "teardown" and rep.failed:
        summary.record(item.nodeid, "teardown_error", rep.duration)


def pytest_terminal_summary(terminalreporter, exitstatus: int) -> None:  # type: ignore[override]
    summary: RunSummary | None = getattr(terminalreporter.config, "_ceph_summary", None)  # type: ignore[attr-defined]
    if not summary:
        return
    table = summary.as_table()
    terminalreporter.write_sep("=", "Ceph functional summary")
    if table:
        terminalreporter.write_line(table)
    else:
        terminalreporter.write_line("No scenarios were executed.")
    if summary.cleanup_errors:
        terminalreporter.write_sep("-", "Cleanup issues")
        for err in summary.cleanup_errors:
            terminalreporter.write_line(f"- {err}")


@pytest.fixture(scope="session")
def ceph_test_settings() -> CephTestSettings:
    return load_settings()


@pytest.fixture(scope="session")
def backend_authenticator(ceph_test_settings: CephTestSettings) -> BackendAuthenticator:
    return BackendAuthenticator(ceph_test_settings)


@pytest.fixture(scope="session")
def backend_preflight(ceph_test_settings: CephTestSettings) -> None:
    verify: bool | str = ceph_test_settings.backend_ca_bundle or ceph_test_settings.verify_tls
    try:
        response = requests.get(
            ceph_test_settings.health_url,
            timeout=ceph_test_settings.request_timeout,
            verify=verify,
        )
    except requests.RequestException as exc:
        pytest.fail(
            "Ceph functional tests require a reachable backend API. "
            f"Unable to reach {ceph_test_settings.health_url}: {exc}"
        )
    if response.status_code >= 400:
        pytest.fail(
            "Ceph functional tests require a healthy backend API. "
            f"{ceph_test_settings.health_url} returned {response.status_code}: {response.text[:200]}"
        )


@pytest.fixture(scope="session")
def super_admin_session(
    backend_authenticator: BackendAuthenticator,
    ceph_test_settings: CephTestSettings,
    backend_preflight: None,
) -> BackendSession:
    try:
        return backend_authenticator.login(
            ceph_test_settings.super_admin_email,
            ceph_test_settings.super_admin_password,
        )
    except Exception as exc:  # noqa: BLE001
        pytest.fail(
            "Ceph functional tests require a valid super-admin login. "
            "Adjust CEPH_TEST_SUPERADMIN_EMAIL/CEPH_TEST_SUPERADMIN_PASSWORD. "
            f"Configured login '{ceph_test_settings.super_admin_email}' failed: {exc}"
        )


@pytest.fixture(scope="session")
def ceph_verifier(ceph_test_settings: CephTestSettings) -> CephVerifier | None:
    try:
        return CephVerifier(ceph_test_settings)
    except RuntimeError:
        return None


@pytest.fixture(scope="session")
def ceph_admin_endpoint(
    super_admin_session: BackendSession,
    ceph_test_settings: CephTestSettings,
) -> CephAdminEndpointTestContext:
    try:
        endpoints = super_admin_session.get("/ceph-admin/endpoints")
    except BackendAPIError as exc:
        detail = ""
        if isinstance(exc.payload, dict):
            detail = str(exc.payload.get("detail") or "")
        elif exc.payload is not None:
            detail = str(exc.payload)
        if exc.status_code == 403 and "ceph admin feature is disabled" in detail.lower():
            pytest.skip("Ceph Admin tests skipped: ceph-admin feature is disabled in this environment")
        raise
    if not isinstance(endpoints, list) or not endpoints:
        pytest.skip("Ceph Admin tests skipped: no Ceph endpoint exposed by /ceph-admin/endpoints")

    selected: dict[str, Any] | None = None
    endpoint_name_filter = (ceph_test_settings.ceph_admin_endpoint_name or "").strip().lower()
    if endpoint_name_filter:
        for candidate in endpoints:
            if str(candidate.get("name") or "").strip().lower() == endpoint_name_filter:
                selected = candidate
                break
        if selected is None:
            pytest.skip(f"Ceph Admin tests skipped: endpoint '{ceph_test_settings.ceph_admin_endpoint_name}' not found")

    if selected is None and ceph_test_settings.ceph_admin_require_default_endpoint:
        selected = next((candidate for candidate in endpoints if bool(candidate.get("is_default"))), None)
        if selected is None:
            pytest.skip("Ceph Admin tests skipped: no endpoint marked as default")

    if selected is None:
        selected = endpoints[0]

    endpoint_id_raw = selected.get("id")
    if endpoint_id_raw is None:
        pytest.skip("Ceph Admin tests skipped: selected endpoint has no id")
    endpoint_id = int(endpoint_id_raw)
    access = super_admin_session.get(f"/ceph-admin/endpoints/{endpoint_id}/access")
    if not bool(access.get("can_admin")):
        warning = access.get("admin_warning")
        reason = f"{warning}" if warning else "missing or invalid ceph-admin credentials"
        pytest.skip(f"Ceph Admin tests skipped: endpoint '{selected.get('name')}' not usable ({reason})")

    return CephAdminEndpointTestContext(
        endpoint_id=endpoint_id,
        name=str(selected.get("name") or f"endpoint-{endpoint_id}"),
        is_default=bool(selected.get("is_default")),
        can_admin=bool(access.get("can_admin")),
        can_accounts=bool(access.get("can_accounts")),
        can_metrics=bool(access.get("can_metrics")),
        admin_warning=str(access.get("admin_warning")) if access.get("admin_warning") else None,
    )


@pytest.fixture(scope="session")
def summary_recorder(pytestconfig: pytest.Config) -> RunSummary:
    summary: RunSummary = pytestconfig._ceph_summary  # type: ignore[attr-defined]
    return summary


@pytest.fixture
def resource_tracker(
    super_admin_session: BackendSession,
    ceph_test_settings: CephTestSettings,
    ceph_verifier: CephVerifier | None,
    summary_recorder: RunSummary,
) -> Generator[ResourceTracker, None, None]:
    tracker = ResourceTracker(
        admin_session=super_admin_session,
        delete_rgw_by_default=ceph_test_settings.cleanup_delete_rgw,
        rgw_admin_client=ceph_verifier.client if ceph_verifier else None,
    )
    yield tracker
    errors = tracker.cleanup()
    summary_recorder.record_cleanup_errors(errors)


def _rand_suffix(length: int = 8) -> str:
    return uuid.uuid4().hex[:length]


def _select_storage_endpoint(
    endpoints: list[dict[str, Any]],
    *,
    preferred_name: str | None,
) -> dict[str, Any] | None:
    normalized_name = (preferred_name or "").strip().lower()
    if normalized_name:
        return next(
            (
                endpoint
                for endpoint in endpoints
                if str(endpoint.get("name") or "").strip().lower() == normalized_name
            ),
            None,
        )
    return next(
        (endpoint for endpoint in endpoints if bool(endpoint.get("is_default"))),
        endpoints[0] if endpoints else None,
    )


def _writable_account_links(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project GET account memberships onto the PATCH input contract.

    The admin API adds server-managed display fields (``name``,
    ``rgw_account_id``) to each membership. The update payload forbids
    extra fields, so echoed memberships must keep writable fields only.
    """
    return [
        {
            "account_id": int(link["account_id"]),
            "manager_role": link.get("manager_role"),
            "portal_role": link.get("portal_role"),
            "allow_manager_browser_data_access": bool(link.get("allow_manager_browser_data_access")),
            "browser_mode": link.get("browser_mode"),
        }
        for link in links
    ]


def _writable_s3_user_links(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project GET S3 user memberships onto the PATCH input contract."""
    return [
        {
            "s3_user_id": int(link["s3_user_id"]),
            "manager_access": bool(link.get("manager_access")),
            "allow_manager_browser_data_access": bool(link.get("allow_manager_browser_data_access")),
            "browser_mode": link.get("browser_mode"),
        }
        for link in links
    ]


def _grant_account_access_to_user(
    super_admin_session: BackendSession,
    *,
    user_id: int,
    account_id: int,
) -> None:
    users = super_admin_session.get(
        "/admin/users",
        params={"page": 1, "page_size": 200},
    )
    user = next(
        (item for item in users.get("items", []) if int(item.get("id") or 0) == user_id),
        None,
    )
    if user is None:
        raise AssertionError(f"Unable to find UI user {user_id} while granting account access")
    account_links = [
        {
            "account_id": int(link["account_id"]),
            "manager_role": link.get("manager_role"),
            "portal_role": link.get("portal_role"),
            "allow_manager_browser_data_access": bool(link.get("allow_manager_browser_data_access")),
        }
        for link in user.get("account_links", [])
        if int(link["account_id"]) != account_id
    ]
    account_links.append(
        {
            "account_id": account_id,
            "manager_role": "account_administrator",
            "portal_role": None,
            "allow_manager_browser_data_access": True,
        }
    )
    super_admin_session.patch(
        f"/admin/users/{user_id}",
        json={"account_links": account_links},
        expected_status=200,
    )


@pytest.fixture(scope="session")
def storage_endpoint_id(
    super_admin_session: BackendSession,
    ceph_test_settings: CephTestSettings,
) -> int:
    endpoints = super_admin_session.get("/admin/storage-endpoints")
    if not isinstance(endpoints, list) or not endpoints:
        pytest.fail("Ceph functional tests require at least one configured storage endpoint")

    selected = _select_storage_endpoint(
        endpoints,
        preferred_name=ceph_test_settings.ceph_admin_endpoint_name,
    )
    if selected is None:
        pytest.fail(
            "Ceph functional tests could not find the configured storage endpoint "
            f"'{ceph_test_settings.ceph_admin_endpoint_name}'"
        )
    endpoint_id = selected.get("id")
    if endpoint_id is None:
        pytest.fail("Ceph functional tests selected a storage endpoint without an id")
    return int(endpoint_id)


def _provision_account(
    super_admin_session: BackendSession,
    backend_authenticator: BackendAuthenticator,
    ceph_test_settings: CephTestSettings,
    resource_tracker: ResourceTracker,
    storage_endpoint_id: int,
    *,
    account_payload: dict | None = None,
    portal_role: str | None = None,
) -> S3AccountTestContext:
    default_payload = {
        "name": f"{ceph_test_settings.test_prefix}-acct-{_rand_suffix()}",
        "rgw_tenant": "",
        "email": f"{_rand_suffix()}@example.com",
        "quota_max_size_bytes": 5 * 1024**3,
        "quota_max_objects": 5000,
        "storage_endpoint_id": storage_endpoint_id,
    }
    if account_payload:
        default_payload.update(account_payload)

    created_account = super_admin_session.post(
        "/admin/accounts",
        json=default_payload,
        expected_status=201,
    )
    account_id = int(created_account["id"])
    resource_tracker.track_account(account_id, rgw_account_id=created_account.get("rgw_account_id"))

    super_admin_users = super_admin_session.get(
        "/admin/users",
        params={"page": 1, "page_size": 200, "search": ceph_test_settings.super_admin_email},
    )
    super_admin_user = next(
        (
            item
            for item in super_admin_users.get("items", [])
            if str(item.get("email") or "").strip().lower()
            == ceph_test_settings.super_admin_email.strip().lower()
        ),
        None,
    )
    if super_admin_user is None:
        raise AssertionError("Unable to find the Ceph functional superadmin user")
    _grant_account_access_to_user(
        super_admin_session,
        user_id=int(super_admin_user["id"]),
        account_id=account_id,
    )

    manager_email = f"{ceph_test_settings.test_prefix}.manager.{_rand_suffix(6)}@example.com"
    manager_password = f"Test-{_rand_suffix(10)}"

    created_user = super_admin_session.post(
        "/admin/users",
        json={
            "email": manager_email,
            "password": manager_password,
            "full_name": "Ceph Functional Manager",
            "role": "ui_user",
            "can_access_ceph_admin": False,
            "can_access_storage_ops": False,
            "can_create_manual_private_connections": True,
            "allow_multisite_endpoint_switching": True,
            "browser_advanced_features_enabled": True,
            "manager_tool_access": {
                "bucket_compare": True,
                "bucket_integrity_check": True,
                "bucket_migration": True,
                "feature_rules": True,
            },
        },
        expected_status=201,
    )
    manager_user_id = created_user["id"]
    resource_tracker.track_user(manager_user_id)

    super_admin_session.patch(
        f"/admin/users/{manager_user_id}",
        json={
            "account_links": [
                {
                    "account_id": account_id,
                    "manager_role": "account_administrator",
                    "portal_role": portal_role,
                    "allow_manager_browser_data_access": True,
                }
            ]
        },
        expected_status=200,
    )

    manager_session = backend_authenticator.login(manager_email, manager_password)
    return S3AccountTestContext(
        account_id=account_id,
        account_name=default_payload["name"],
        rgw_account_id=created_account.get("rgw_account_id"),
        root_user_uid=created_account.get("rgw_user_uid") or created_account.get("root_user_email"),
        manager_session=manager_session,
        manager_user_id=manager_user_id,
        manager_email=manager_email,
    )


@pytest.fixture
def account_factory(
    super_admin_session: BackendSession,
    backend_authenticator: BackendAuthenticator,
    ceph_test_settings: CephTestSettings,
    resource_tracker: ResourceTracker,
    storage_endpoint_id: int,
) -> Callable[..., S3AccountTestContext]:
    def _factory(**kwargs) -> S3AccountTestContext:
        payload = kwargs.get("account_payload")
        return _provision_account(
            super_admin_session,
            backend_authenticator,
            ceph_test_settings,
            resource_tracker,
            storage_endpoint_id,
            account_payload=payload,
            portal_role=kwargs.get("portal_role"),
        )

    return _factory


@pytest.fixture
def provisioned_account(account_factory: Callable[..., S3AccountTestContext]) -> S3AccountTestContext:
    return account_factory()
