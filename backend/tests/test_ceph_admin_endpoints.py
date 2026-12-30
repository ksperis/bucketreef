# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from types import SimpleNamespace

import pytest

from app.core.domain_enums import StorageProvider
from app.routers.ceph_admin import endpoints as endpoints_router
from app.services import ceph_admin_endpoint_service
from tests.storage_endpoint_features import persisted_endpoint_features


class _FakeScalarResult:
    def __init__(self, endpoints):
        self._endpoints = sorted(
            endpoints,
            key=lambda endpoint: (
                str(getattr(endpoint, "name", "")).lower(),
                str(getattr(endpoint, "name", "")),
                int(getattr(endpoint, "id", 0)),
            ),
        )

    def all(self):
        return self._endpoints

    def __iter__(self):
        return iter(self._endpoints)


class _FakeSession:
    def __init__(self, endpoints):
        self._endpoints = endpoints

    def scalars(self, statement):
        return _FakeScalarResult(self._endpoints)


def _build_endpoint(
    endpoint_id: int,
    *,
    admin_enabled: bool = True,
    usage_enabled: bool = True,
    metrics_enabled: bool = True,
    has_supervision_credentials: bool = True,
):
    supervision = SimpleNamespace(
        mode="managed",
        status="ready" if has_supervision_credentials else "missing",
        access_key="METRICS-AK" if has_supervision_credentials else None,
        secret_key="METRICS-SK" if has_supervision_credentials else None,
    )
    ceph_admin = SimpleNamespace(
        mode="external",
        status="ready",
        access_key="ADMIN-AK",
        secret_key="ADMIN-SK",
    )
    features_yaml = (
        "features:\n"
        "  admin:\n"
        f"    enabled: {'true' if admin_enabled else 'false'}\n"
        "  usage:\n"
        f"    enabled: {'true' if usage_enabled else 'false'}\n"
        "  metrics:\n"
        f"    enabled: {'true' if metrics_enabled else 'false'}\n"
    )
    return SimpleNamespace(
        id=endpoint_id,
        name=f"ceph-{endpoint_id}",
        provider=StorageProvider.CEPH.value,
        endpoint_url="https://s3.example.test",
        region="",
        verify_tls=True,
        is_default=False,
        features=persisted_endpoint_features(features_yaml),
        ceph_admin_allowed=True,
        service_identity=lambda kind: ceph_admin if kind == "ceph_admin" else supervision,
        tag_links=[
            SimpleNamespace(
                id=1,
                position=0,
                tag_definition=SimpleNamespace(id=1, label="prod", color_key="neutral", scope="standard"),
            ),
            SimpleNamespace(
                id=2,
                position=1,
                tag_definition=SimpleNamespace(id=2, label="rgw-a", color_key="neutral", scope="standard"),
            ),
        ],
    )


def test_list_ceph_admin_endpoints_does_not_validate_identity(monkeypatch):
    endpoint = _build_endpoint(1)

    def _unexpected_validate(_endpoint):
        raise AssertionError("validate_ceph_admin_service_identity should not be called from list")

    monkeypatch.setattr(ceph_admin_endpoint_service, "probe_ceph_admin_service_identity", _unexpected_validate)

    payload = endpoints_router.list_ceph_admin_endpoints(db=_FakeSession([endpoint]), _=SimpleNamespace())

    assert len(payload) == 1
    assert payload[0].id == 1


@pytest.mark.parametrize("field,value", [
    ("allowed", False), ("mode", "managed"), ("status", "error"),
    ("status", "missing"), ("access_key", None), ("secret_key", None),
])
def test_context_catalog_excludes_inactive_ceph_admin(field, value):
    endpoint = _build_endpoint(1)
    if field == "allowed":
        endpoint.ceph_admin_allowed = value
    else:
        setattr(endpoint.service_identity("ceph_admin"), field, value)
    assert endpoints_router.list_ceph_admin_endpoints(db=_FakeSession([endpoint]), _=SimpleNamespace()) == []


def test_list_ceph_admin_endpoints_includes_ceph_even_when_admin_feature_disabled(monkeypatch):
    endpoint = _build_endpoint(2, admin_enabled=False)

    def _unexpected_validate(_endpoint):
        raise AssertionError("validate_ceph_admin_service_identity should not be called from list")

    monkeypatch.setattr(ceph_admin_endpoint_service, "probe_ceph_admin_service_identity", _unexpected_validate)

    payload = endpoints_router.list_ceph_admin_endpoints(db=_FakeSession([endpoint]), _=SimpleNamespace())

    assert len(payload) == 1
    assert payload[0].id == 2
    assert [tag.label for tag in payload[0].tags] == ["prod", "rgw-a"]
    assert [tag.color_key for tag in payload[0].tags] == ["neutral", "neutral"]


def test_list_ceph_admin_endpoints_are_sorted_by_name_case_insensitive(monkeypatch):
    endpoint_default = _build_endpoint(10)
    endpoint_default.name = "Zulu"
    endpoint_default.is_default = True
    endpoint_alpha = _build_endpoint(11)
    endpoint_alpha.name = "alpha"
    endpoint_beta = _build_endpoint(12)
    endpoint_beta.name = "Beta"

    def _unexpected_validate(_endpoint):
        raise AssertionError("validate_ceph_admin_service_identity should not be called from list")

    monkeypatch.setattr(ceph_admin_endpoint_service, "probe_ceph_admin_service_identity", _unexpected_validate)

    payload = endpoints_router.list_ceph_admin_endpoints(
        db=_FakeSession([endpoint_default, endpoint_alpha, endpoint_beta]),
        _=SimpleNamespace(),
    )

    assert [entry.name for entry in payload] == ["alpha", "Beta", "Zulu"]
    assert payload[0].is_default is False


def test_get_ceph_admin_endpoint_access_reports_warning_and_metrics_capability(monkeypatch):
    endpoint = _build_endpoint(11, usage_enabled=False, metrics_enabled=True, has_supervision_credentials=True)

    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "probe_ceph_admin_service_identity",
        lambda _endpoint: SimpleNamespace(
            status="denied",
            warning="Ceph Admin workspace is unavailable for this endpoint",
            user_payload=None,
        ),
    )

    payload = endpoints_router.get_ceph_admin_endpoint_access(endpoint=endpoint, probe=True)

    assert payload.endpoint_id == endpoint.id
    assert payload.can_admin is False
    assert payload.can_accounts is False
    assert payload.can_metrics is True
    assert payload.admin_warning == "Ceph Admin workspace is unavailable for this endpoint"


def test_get_ceph_admin_endpoint_access_disables_metrics_without_supervision_credentials(monkeypatch):
    endpoint = _build_endpoint(12, usage_enabled=True, metrics_enabled=True, has_supervision_credentials=False)
    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "probe_ceph_admin_service_identity",
        lambda _endpoint: SimpleNamespace(status="available", warning=None, user_payload={}),
    )
    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "get_rgw_admin_client",
        lambda **kwargs: SimpleNamespace(
            account_api_supported=True,
            get_account=lambda account_id, allow_not_found=True, allow_not_implemented=False, allow_forbidden=False: None,
        ),
    )

    payload = endpoints_router.get_ceph_admin_endpoint_access(endpoint=endpoint, probe=True)

    assert payload.can_admin is True
    assert payload.can_accounts is True
    assert payload.can_metrics is False
    assert payload.admin_warning is None


def test_get_ceph_admin_endpoint_access_disables_accounts_when_account_api_unavailable(monkeypatch):
    endpoint = _build_endpoint(13, usage_enabled=True, metrics_enabled=True, has_supervision_credentials=True)
    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "probe_ceph_admin_service_identity",
        lambda _endpoint: SimpleNamespace(
            status="available",
            warning=None,
            user_payload={"uid": "admin", "tenant": "operations"},
        ),
    )

    class _FailingClient:
        account_api_supported = None

        def get_account(self, account_id, allow_not_found=True, allow_not_implemented=False, allow_forbidden=False):
            raise ceph_admin_endpoint_service.RGWAdminError("RGW admin error 403: AccessDenied")

    monkeypatch.setattr(ceph_admin_endpoint_service, "get_rgw_admin_client", lambda **kwargs: _FailingClient())

    payload = endpoints_router.get_ceph_admin_endpoint_access(endpoint=endpoint, probe=True)

    assert payload.can_admin is True
    assert payload.can_accounts is False
    assert payload.can_metrics is True
    assert payload.availability_status == "available"
    assert payload.accounts_warning is not None
    assert payload.active_rgw_uid == "admin"
    assert payload.active_rgw_tenant == "operations"


def test_get_ceph_admin_endpoint_access_handles_accounts_client_creation_failure(monkeypatch):
    endpoint = _build_endpoint(130, has_supervision_credentials=True)
    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "probe_ceph_admin_service_identity",
        lambda _endpoint: SimpleNamespace(
            status="available",
            warning=None,
            user_payload={"uid": "admin"},
        ),
    )

    def fail_client_creation(**kwargs):
        raise ceph_admin_endpoint_service.RGWAdminError("RGW admin client unavailable")

    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "get_rgw_admin_client",
        fail_client_creation,
    )

    payload = endpoints_router.get_ceph_admin_endpoint_access(endpoint=endpoint, probe=True)

    assert payload.can_admin is True
    assert payload.can_accounts is False
    assert payload.active_rgw_uid == "admin"
    assert payload.accounts_warning is not None


def test_get_ceph_admin_endpoint_access_keeps_admin_when_accounts_api_is_unsupported(monkeypatch):
    endpoint = _build_endpoint(131, has_supervision_credentials=True)
    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "probe_ceph_admin_service_identity",
        lambda _endpoint: SimpleNamespace(status="available", warning=None, user_payload={"uid": "admin"}),
    )

    class _UnsupportedAccountsClient:
        account_api_supported = False

        def get_account(self, account_id, allow_not_found=True, allow_not_implemented=False, allow_forbidden=False):
            return None

    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "get_rgw_admin_client",
        lambda **kwargs: _UnsupportedAccountsClient(),
    )

    payload = endpoints_router.get_ceph_admin_endpoint_access(endpoint=endpoint, probe=True)

    assert payload.can_admin is True
    assert payload.can_accounts is False
    assert payload.availability_status == "available"
    assert payload.accounts_warning is not None
    assert "not supported" in payload.accounts_warning


def test_get_ceph_admin_endpoint_access_allows_admin_when_admin_feature_disabled(monkeypatch):
    endpoint = _build_endpoint(14, admin_enabled=False, usage_enabled=True, metrics_enabled=True, has_supervision_credentials=True)
    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "probe_ceph_admin_service_identity",
        lambda _endpoint: SimpleNamespace(status="available", warning=None, user_payload={}),
    )

    captured: list[str] = []

    class _Client:
        account_api_supported = True

        def get_account(self, account_id, allow_not_found=True, allow_not_implemented=False, allow_forbidden=False):
            return None

    def fake_get_rgw_admin_client(**kwargs):
        captured.append(kwargs["endpoint"])
        return _Client()

    monkeypatch.setattr(ceph_admin_endpoint_service, "get_rgw_admin_client", fake_get_rgw_admin_client)

    payload = endpoints_router.get_ceph_admin_endpoint_access(endpoint=endpoint, probe=True)

    assert payload.can_admin is True
    assert payload.can_accounts is True
    assert payload.can_metrics is True
    assert payload.admin_warning is None
    assert captured == ["https://s3.example.test"]


def test_get_ceph_admin_endpoint_access_does_not_probe_for_shell(monkeypatch):
    endpoint = _build_endpoint(15, usage_enabled=True, metrics_enabled=True, has_supervision_credentials=True)

    def unexpected_probe(_endpoint):
        raise AssertionError("The Ceph Admin shell must not probe RGW")

    monkeypatch.setattr(ceph_admin_endpoint_service, "probe_ceph_admin_service_identity", unexpected_probe)
    monkeypatch.setattr(
        ceph_admin_endpoint_service,
        "get_rgw_admin_client",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("The Ceph Admin shell must stay local")),
    )

    payload = endpoints_router.get_ceph_admin_endpoint_access(endpoint=endpoint, probe=False)

    assert payload.can_admin is True
    assert payload.can_accounts is True
    assert payload.availability_status == "unknown"
    assert payload.availability_checked_at is None
