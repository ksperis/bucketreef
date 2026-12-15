# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations
from types import SimpleNamespace

from botocore.exceptions import ClientError
import pytest

from app.db import S3Connection
from app.services import s3_connection_capabilities_service as svc
from app.utils.s3_connection_endpoint import resolve_connection_iam_options
from tests.storage_endpoint_features import persisted_endpoint_features


def _client_error(code: str, message: str = "boom") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, "ListUsers")


class _FakeIAMClient:
    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.calls: list[dict] = []

    def list_users(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {"Users": []}


def _conn(**kwargs):
    base = {
        "access_key_id": "AKIA-CONN",
        "secret_access_key": "SECRET-CONN",
        "capabilities": {"can_manage_iam": False},
        "custom_endpoint_url": "https://s3.example.test",
        "custom_region": "eu-west-1",
        "custom_force_path_style": False,
        "custom_verify_tls": True,
        "custom_provider": None,
        "storage_endpoint": None,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def _probe(connection):
    return svc.probe_connection_iam_options(
        connection.access_key_id, connection.secret_access_key,
        resolve_connection_iam_options(connection),
    )


def test_probe_connection_can_manage_iam_false_when_missing_required_fields():
    assert _probe(_conn(access_key_id="")) is False
    assert _probe(_conn(secret_access_key="")) is False
    with pytest.raises(ValueError, match="endpoint URL"):
        _probe(
            _conn(custom_endpoint_url=None)
        )


def test_probe_connection_can_manage_iam_success(monkeypatch):
    fake = _FakeIAMClient()
    monkeypatch.setattr(svc, "get_iam_client", lambda **kwargs: fake)
    assert _probe(_conn()) is True
    assert fake.calls == [{"MaxItems": 1}]


def test_probe_connection_can_manage_iam_uses_aws_iam_endpoint(monkeypatch):
    fake = _FakeIAMClient()
    captured: dict[str, object] = {}

    def fake_get_iam_client(**kwargs):
        captured.update(kwargs)
        return fake

    monkeypatch.setattr(svc, "get_iam_client", fake_get_iam_client)
    connection = _conn(
        storage_endpoint=SimpleNamespace(
            provider="aws",
            endpoint_url="https://s3.amazonaws.com",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
            name="AWS",
            features=persisted_endpoint_features(provider="aws"),
        )
    )

    assert _probe(connection) is True
    assert captured["endpoint"] == "https://iam.amazonaws.com"
    assert captured["region"] == "us-east-1"


def test_probe_connection_can_manage_iam_signs_commercial_aws_iam_with_us_east_1(monkeypatch):
    fake = _FakeIAMClient()
    captured: dict[str, object] = {}

    def fake_get_iam_client(**kwargs):
        captured.update(kwargs)
        return fake

    monkeypatch.setattr(svc, "get_iam_client", fake_get_iam_client)
    connection = _conn(
        storage_endpoint=SimpleNamespace(
            provider="aws",
            endpoint_url="https://s3.eu-west-1.amazonaws.com",
            region="eu-west-1",
            force_path_style=False,
            verify_tls=True,
            name="AWS Europe",
            features=persisted_endpoint_features(provider="aws"),
        )
    )

    assert _probe(connection) is True
    assert captured["endpoint"] == "https://iam.amazonaws.com"
    assert captured["region"] == "us-east-1"


def test_probe_connection_can_manage_iam_signs_custom_aws_connection_with_us_east_1(monkeypatch):
    fake = _FakeIAMClient()
    captured: dict[str, object] = {}

    def fake_get_iam_client(**kwargs):
        captured.update(kwargs)
        return fake

    monkeypatch.setattr(svc, "get_iam_client", fake_get_iam_client)
    connection = _conn(
        custom_endpoint_url="https://s3.eu-west-1.amazonaws.com",
        custom_provider="aws",
        custom_region="eu-west-1",
    )

    assert _probe(connection) is True
    assert captured["endpoint"] == "https://iam.amazonaws.com"
    assert captured["region"] == "us-east-1"


def test_probe_connection_can_manage_iam_respects_disabled_endpoint_iam(monkeypatch):
    calls = {"count": 0}

    def fake_get_iam_client(**kwargs):
        calls["count"] += 1
        return _FakeIAMClient()

    monkeypatch.setattr(svc, "get_iam_client", fake_get_iam_client)
    connection = _conn(
        storage_endpoint=SimpleNamespace(
            provider="aws",
            endpoint_url="https://s3.amazonaws.com",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
            name="AWS disabled IAM",
            features=persisted_endpoint_features("features:\n  iam:\n    enabled: false\n", provider="aws"),
        )
    )

    assert _probe(connection) is False
    assert calls["count"] == 0


def test_probe_connection_can_manage_iam_handles_provider_errors(monkeypatch):
    monkeypatch.setattr(svc, "get_iam_client", lambda **kwargs: _FakeIAMClient(error=_client_error("AccessDenied")))
    assert _probe(_conn()) is False


def test_probe_connection_can_manage_iam_propagates_unexpected_runtime_errors(monkeypatch):
    monkeypatch.setattr(
        svc,
        "get_iam_client",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("capability probe regression")),
    )

    with pytest.raises(RuntimeError, match="capability probe regression"):
        _probe(_conn())


def test_prepared_probe_updates_structured_profile(db_session, monkeypatch):
    connection = S3Connection(
        access_key_id="AKIA-CONN",
        secret_access_key="SECRET-CONN",
        capabilities={"can_manage_iam": False, "x": 1},
        custom_endpoint_url="https://s3.example.test",
        custom_region="eu-west-1",
        custom_force_path_style=False,
        custom_verify_tls=True,
    )

    def probe(*_args):
        assert not db_session.in_transaction()
        return True

    monkeypatch.setattr(svc, "probe_connection_iam_options", probe)
    prepared = svc.prepare_connection_capability_probe(db_session, connection)
    svc.apply_prepared_connection_capability_probe(db_session, connection, prepared)
    assert connection.capabilities == {"can_manage_iam": True, "x": 1}
