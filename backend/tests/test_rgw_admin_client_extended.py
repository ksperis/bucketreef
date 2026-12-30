# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import datetime, timezone

import pytest
import requests

from app.services.rgw_admin import RGWAdminClient, RGWAdminError, get_rgw_admin_client
from app.services.rgw_bucket_target import RgwBucketTarget


def _client(**kwargs) -> RGWAdminClient:
    params = {
        "access_key": "AKIA-TEST",
        "secret_key": "SECRET-TEST",
        "endpoint": "https://rgw-admin.example.test",
        "region": "us-east-1",
    }
    params.update(kwargs)
    return RGWAdminClient(**params)


def test_transport_is_owned_by_dedicated_module():
    assert RGWAdminClient._request.__module__ == "app.services.rgw_admin_transport"
    assert RGWAdminClient._request_operation.__module__ == "app.services.rgw_admin_transport"


def test_account_operations_are_owned_by_dedicated_module():
    assert RGWAdminClient.create_account.__module__ == "app.services.rgw_admin_accounts"


def test_bucket_operations_are_owned_by_dedicated_module():
    assert RGWAdminClient.get_bucket_info.__module__ == "app.services.rgw_admin_buckets"
    assert RGWAdminClient.get_usage.__module__ == "app.services.rgw_admin_buckets"


def test_user_operations_are_owned_by_dedicated_module():
    assert RGWAdminClient.get_user.__module__ == "app.services.rgw_admin_users"
    assert RGWAdminClient.extract_keys.__module__ == "app.services.rgw_admin_users"


class _Resp:
    def __init__(self, status_code: int = 200, payload=None, text: str = "", headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text or str(payload or "")
        self.content = self.text.encode()
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def test_constructor_guardrails():
    with pytest.raises(RGWAdminError, match="endpoint is not configured"):
        _client(endpoint=None)
    with pytest.raises(RGWAdminError, match="credentials are not configured"):
        _client(access_key=None)
    with pytest.raises(RGWAdminError, match="credentials are not configured"):
        _client(secret_key=None)


def test_request_conflict_not_found_not_implemented_and_invalid_json(monkeypatch):
    client = _client()

    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: _Resp(status_code=409, text="conflict"))
    payload = client._request("POST", "/admin/user", allow_conflict=True)
    assert payload["conflict"] is True

    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: _Resp(status_code=404, text="missing"))
    payload = client._request("GET", "/admin/user", allow_not_found=True)
    assert payload["not_found"] is True

    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: _Resp(status_code=405, text="not-impl"))
    payload = client._request("GET", "/admin/user", allow_not_implemented=True)
    assert payload["not_implemented"] is True

    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: _Resp(status_code=500, text="boom"))
    with pytest.raises(RGWAdminError, match="RGW admin error 500") as raised:
        client._request("GET", "/admin/user")
    assert raised.value.status_code == 500

    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: _Resp(status_code=200, payload=ValueError("bad"), text="not-json"))
    with pytest.raises(RGWAdminError, match="Unexpected RGW admin response format"):
        client._request("GET", "/admin/user")


def test_request_forbidden_tolerated_only_when_opted_in(monkeypatch):
    client = _client()

    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: _Resp(status_code=403, text="denied"))
    payload = client._request("GET", "/admin/account", allow_forbidden=True)
    assert payload["forbidden"] is True
    assert payload["status_code"] == 403

    with pytest.raises(RGWAdminError, match="RGW admin error 403"):
        client._request("GET", "/admin/account")


def test_get_account_treats_forbidden_as_absent_when_opted_in(monkeypatch):
    client = _client()

    # RGW Squid (19.2.x) answers AccessDenied for an unknown account id even
    # for admin identities; the placeholder probes opt in to that meaning.
    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: _Resp(status_code=403, text="denied"))
    assert client.get_account("RGW00000000000000000", allow_not_found=True, allow_forbidden=True) is None
    assert client.account_api_supported is True

    with pytest.raises(RGWAdminError, match="RGW admin error 403"):
        client.get_account("RGW00000000000000000", allow_not_found=True)


def test_request_wraps_network_errors(monkeypatch):
    client = _client()

    def _raise(*args, **kwargs):
        raise requests.RequestException("network down")

    monkeypatch.setattr(client.session, "request", _raise)
    with pytest.raises(RGWAdminError, match="request failed"):
        client._request("GET", "/admin/info")


@pytest.mark.parametrize("status_code", [301, 302, 307, 308])
def test_admin_ops_http_to_https_redirects_are_rejected_without_following(
    monkeypatch, status_code
):
    client = _client(endpoint="http://rgw-admin.example.test")
    captured = {}

    def fake_request(*_args, **kwargs):
        captured.update(kwargs)
        return _Resp(
            status_code=status_code,
            headers={"Location": "https://rgw-admin.example.test/admin/user"},
        )

    monkeypatch.setattr(client.session, "request", fake_request)

    with pytest.raises(RGWAdminError, match="redirects from HTTP to HTTPS") as raised:
        client._request("PUT", "/admin/user")

    assert raised.value.status_code == status_code
    assert raised.value.error_code == "RedirectNotAllowed"
    assert captured["allow_redirects"] is False


def test_admin_ops_other_redirects_are_rejected_without_exposing_target(monkeypatch):
    client = _client()
    monkeypatch.setattr(
        client.session,
        "request",
        lambda *_args, **_kwargs: _Resp(
            status_code=307,
            headers={"Location": "https://other.example.test/admin/user?token=secret"},
        ),
    )

    with pytest.raises(RGWAdminError, match="returned a redirect") as raised:
        client._request("GET", "/admin/user")

    assert raised.value.error_code == "RedirectNotAllowed"
    assert "other.example.test" not in str(raised.value)
    assert "secret" not in str(raised.value)


def test_request_never_logs_or_raises_raw_rgw_error_body(monkeypatch, caplog):
    client = _client()
    response = _Resp(
        status_code=500,
        payload={
            "Code": "AccessDenied",
            "Message": (
                "password=body-secret access_key_id=AKIA1234567890ABCDEF "
                "https://rgw.example.test/path?X-Amz-Signature=deadbeef"
            ),
        },
    )
    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: response)

    with caplog.at_level("WARNING"):
        with pytest.raises(RGWAdminError) as raised:
            client._request("GET", "/admin/info")

    rendered = f"{raised.value} {caplog.text}"
    assert "AccessDenied" in rendered
    assert "500" in rendered
    assert "body-secret" not in rendered
    assert "AKIA1234567890ABCDEF" not in rendered
    assert "rgw.example.test" not in rendered
    assert "deadbeef" not in rendered


def test_admin_ops_transport_preserves_empty_status_and_parses_json_xml_text(monkeypatch):
    client = _client()

    monkeypatch.setattr(client.session, "request", lambda *args, **kwargs: _Resp(status_code=204, text=""))
    empty = client.delete_account_operation("RGW1")
    assert empty.success is True
    assert empty.status_code == 204
    assert empty.result is None

    monkeypatch.setattr(
        client.session,
        "request",
        lambda *args, **kwargs: _Resp(
            status_code=409,
            payload={"Code": "AccountNotEmpty", "Message": "Account still owns resources"},
            text='{"Code":"AccountNotEmpty","Message":"Account still owns resources"}',
        ),
    )
    json_error = client.delete_account_operation("RGW1")
    assert json_error.success is False
    assert json_error.error_code == "AccountNotEmpty"
    assert json_error.message == "Account still owns resources"

    monkeypatch.setattr(
        client.session,
        "request",
        lambda *args, **kwargs: _Resp(
            status_code=409,
            payload=ValueError("not json"),
            text="<Error><Code>BucketNotEmpty</Code><Message>Not empty</Message></Error>",
        ),
    )
    xml_error = client.delete_bucket_operation("bucket-a")
    assert xml_error.error_code == "BucketNotEmpty"
    assert xml_error.result == {"Error": {"Code": "BucketNotEmpty", "Message": "Not empty"}}

    monkeypatch.setattr(
        client.session,
        "request",
        lambda *args, **kwargs: _Resp(status_code=500, payload=ValueError("not json"), text="plain failure"),
    )
    text_error = client.check_bucket_index_operation("bucket-a")
    assert text_error.status_code == 500
    assert text_error.result == "plain failure"


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            {"Code": "TopLevel", "Message": "top-level message"},
            ("TopLevel", "top-level message"),
        ),
        (
            {"Error": {"Code": "Wrapped", "Message": "wrapped message"}},
            ("Wrapped", "wrapped message"),
        ),
        (
            {"error": {"code": "Lower", "message": "lower message"}},
            ("Lower", "lower message"),
        ),
        (
            {"error_code": "LegacyCode", "error_message": "legacy message"},
            ("LegacyCode", "legacy message"),
        ),
        ("plain failure", (None, "plain failure")),
        (None, (None, None)),
    ],
)
def test_admin_ops_error_details_accept_supported_payload_shapes(payload, expected):
    assert _client()._operation_error_details(payload) == expected


def test_admin_ops_methods_send_exact_methods_and_omit_false_booleans(monkeypatch):
    client = _client()
    calls: list[dict] = []

    response = type("Response", (), {"status_code": 200, "success": True, "error_code": None, "message": "ok", "result": {}})()

    def capture(method: str, path: str, **kwargs):
        calls.append({"method": method, "path": path, "params": kwargs.get("params")})
        return response

    monkeypatch.setattr(client, "_request_operation", capture)

    client.delete_user_operation("alice", tenant="tenant-a")
    client.delete_user_operation("alice", purge_data=True)
    client.delete_bucket_operation("bucket-a", tenant="tenant-a")
    client.delete_bucket_operation("bucket-a", purge_objects=True, bypass_gc=True)
    client.unlink_bucket_operation(RgwBucketTarget.create(7, "tenant_a", "bucket-a"), uid="tenant_a$alice")
    client.link_bucket_operation(RgwBucketTarget.create(7, "", "bucket-a"), account_id="RGW1", bucket_id="bucket-id-1")
    client.check_bucket_index_operation("bucket-a")
    client.check_bucket_index_operation("bucket-a", fix=True, check_objects=True)

    assert calls[0] == {
        "method": "DELETE",
        "path": "/admin/user",
        "params": {"uid": "tenant-a$alice", "format": "json", "tenant": "tenant-a"},
    }
    assert "purge-data" not in calls[0]["params"]
    assert calls[1]["params"]["purge-data"] == "true"
    assert "purge-objects" not in calls[2]["params"]
    assert "bypass-gc" not in calls[2]["params"]
    assert calls[2]["params"]["bucket"] == "tenant-a/bucket-a"
    assert "tenant" not in calls[2]["params"]
    assert calls[3]["params"]["purge-objects"] == "true"
    assert calls[3]["params"]["bypass-gc"] == "true"
    assert calls[4]["method"] == "POST"
    assert calls[4]["params"]["bucket"] == "tenant_a/bucket-a"
    assert calls[4]["params"]["uid"] == "tenant_a$alice"
    assert calls[5]["method"] == "PUT"
    assert calls[5]["params"]["bucket"] == "/bucket-a"
    assert calls[5]["params"]["account-id"] == "RGW1"
    assert "uid" not in calls[5]["params"]
    assert calls[5]["params"]["bucket-id"] == "bucket-id-1"
    assert calls[6]["method"] == "GET"
    assert calls[6]["params"]["index"] == ""
    assert "fix" not in calls[6]["params"]
    assert "check-objects" not in calls[6]["params"]
    assert calls[7]["params"]["fix"] == "true"
    assert calls[7]["params"]["check-objects"] == "true"


@pytest.mark.parametrize(("operation", "method"), [("link_bucket_operation", "PUT"), ("unlink_bucket_operation", "POST")])
@pytest.mark.parametrize(
    ("bucket_tenant", "uid", "bucket_identifier"),
    [
        ("tenant_a", "alice", "tenant_a/bucket-a"),
        ("tenant_a", "tenant_b$alice", "tenant_a/bucket-a"),
        ("", "tenant_b$alice", "/bucket-a"),
    ],
)
def test_bucket_owner_operations_send_independent_bucket_and_owner_identities(
    monkeypatch, operation, method, bucket_tenant, uid, bucket_identifier,
):
    client = _client()
    calls = []

    def capture(method, path, *, params):
        calls.append((method, path, params))
        return _Resp(200)

    monkeypatch.setattr(client, "_request_operation", capture)

    getattr(client, operation)(RgwBucketTarget.create(7, bucket_tenant, "bucket-a"), uid=uid)

    assert calls == [(method, "/admin/bucket", {"bucket": bucket_identifier, "format": "json", "uid": uid})]


def test_user_and_account_conflicts_remain_explicit(monkeypatch):
    client = _client()

    def fake_request(method: str, path: str, **kwargs):
        if path == "/admin/user":
            return {"conflict": True}
        if path == "/admin/account":
            return {"conflict": True}
        raise AssertionError("unexpected path")

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "get_user", lambda *args, **kwargs: {"uid": "alice"})
    monkeypatch.setattr(client, "get_account", lambda *args, **kwargs: pytest.fail("Conflict must not be adopted"))

    user = client.create_user("alice")
    account = client.create_account(account_id="RGW1", account_name="acc")
    assert user == {"conflict": True}
    assert account == {"conflict": True}


def test_get_user_uses_composite_uid_before_any_lookup(monkeypatch):
    client = _client()
    calls: list[dict] = []

    def fake_request(method: str, path: str, **kwargs):
        params = kwargs.get("params", {})
        calls.append(params)
        if params.get("uid") == "alice":
            return {"not_found": True}
        return {"uid": params.get("uid")}

    monkeypatch.setattr(client, "_request", fake_request)
    result = client.get_user("alice", tenant="RGW1", allow_not_found=True)
    assert result == {"uid": "RGW1$alice"}
    assert len(calls) == 1
    assert calls[0]["uid"] == "RGW1$alice"


def testextract_keys_prioritizes_secret_and_deduplicates():
    client = _client()
    payload = {
        "keys": [
            {"access_key": "AK-1", "secret_key": None},
            {"access_key": "AK-1", "secret_key": "SK-1"},
            {"access_key": "AK-2", "secret_key": "SK-2"},
        ],
    }
    keys = client.extract_keys(payload)
    assert keys[0]["access_key"] == "AK-1"
    assert keys[0]["secret_key"] == "SK-1"
    assert len([item for item in keys if item.get("access_key") == "AK-1"]) == 1


def test_list_topics_paths(monkeypatch):
    client = _client()

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"not_implemented": True})
    assert client.list_topics("RGW1") is None

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"topics": [{"name": "t1"}]})
    assert client.list_topics("RGW1") == [{"name": "t1"}]

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: [{"name": "t2"}])
    assert client.list_topics("RGW1") == [{"name": "t2"}]


def test_quota_helpers_and_usage_timestamp_format(monkeypatch):
    client = _client()
    captured: list[dict] = []

    def fake_request(method: str, path: str, **kwargs):
        captured.append({"method": method, "path": path, "params": kwargs.get("params", {})})
        return {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    client.set_bucket_quota("bucket-a", max_size_bytes=4096, max_objects=10, enabled=True)
    params = captured[-1]["params"]
    assert params["max-size-kb"] == 4
    assert params["max-objects"] == 10

    client.set_user_quota("user-a", max_size_bytes=1024**3 + 1024, enabled=False)
    params = captured[-1]["params"]
    assert params["max-size"] == 1024**3 + 1024
    assert params["enabled"] == "false"

    assert client._format_usage_timestamp(datetime(2026, 3, 5, 10, 20, 30, tzinfo=timezone.utc)) == "2026-03-05 10:20:30"


def test_create_user_with_account_id_conflict_and_delete_user_never_changes_uid(monkeypatch):
    client = _client()
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"conflict": True})
    monkeypatch.setattr(client, "get_user", lambda *args, **kwargs: {"uid": "alice"})
    result = client.create_user_with_account_id("alice", "RGW1")
    assert result == {"conflict": True}

    attempts: list[str] = []

    def fake_delete(method: str, path: str, **kwargs):
        uid = kwargs.get("params", {}).get("uid")
        attempts.append(uid)
        if uid == "with spaces":
            raise RGWAdminError("first failed")
        return {}

    monkeypatch.setattr(client, "_request", fake_delete)
    with pytest.raises(RGWAdminError):
        client.delete_user("with spaces")
    assert attempts == ["with spaces"]


def test_get_account_quota_and_set_user_caps(monkeypatch):
    client = _client()
    monkeypatch.setattr(client, "get_account", lambda *args, **kwargs: {"not_found": True})
    assert client.get_account_quota("RGW1") == (None, None)

    monkeypatch.setattr(
        client,
        "get_account",
        lambda *args, **kwargs: {
            "quota": {"enabled": True, "max_size": 1, "max_objects": 2},
            "account": {
                "quota": {"enabled": True, "max_size": 4096, "max_objects": 10}
            },
        },
    )
    assert client.get_account_quota("RGW1") == (4096, 10)

    recorded: list[dict[str, object]] = []

    def fake_request(method: str, path: str, **kwargs):
        params = kwargs.get("params")
        recorded.append({"method": method, "path": path, "params": list(params)})
        return {"done": params}

    monkeypatch.setattr(client, "_request", fake_request)
    result = client.set_user_caps("user-a", ["users=read", "buckets=write"], tenant="RGW1")
    assert recorded and len(recorded) == 2
    assert all(call["method"] == "PUT" for call in recorded)
    assert all(call["path"] == "/admin/user" for call in recorded)
    assert any(item == ("tenant", "RGW1") for item in recorded[0]["params"])
    assert all(("caps-op", "add") not in call["params"] for call in recorded)
    assert "done" in result

    recorded.clear()
    client.set_user_caps("user-a", "users=read", tenant="RGW1", op="rm")
    assert recorded[0]["method"] == "DELETE"
    assert ("caps", "") in recorded[0]["params"]
    assert ("user-caps", "users=read") in recorded[0]["params"]
    assert all(item[0] != "caps-op" for item in recorded[0]["params"])

    with pytest.raises(ValueError, match="must be 'add' or 'rm'"):
        client.set_user_caps("user-a", "users=read", op="replace")


def test_request_empty_body_and_write_headers(monkeypatch):
    client = _client()
    client.endpoint = "https://rgw-admin.example.test:8443"
    captured: dict[str, object] = {}

    def fake_request(method: str, url: str, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        return _Resp(status_code=200, payload={}, text="")

    monkeypatch.setattr(client.session, "request", fake_request)
    payload = client._request("POST", "/admin/user", data={"uid": "alice"})
    assert payload == {}
    assert captured["method"] == "POST"
    assert captured["url"] == "https://rgw-admin.example.test:8443/admin/user"
    assert captured["headers"] == {
        "Host": "rgw-admin.example.test:8443",
        "Content-Type": "application/x-www-form-urlencoded",
    }


def test_create_user_extra_params_and_conflict_without_existing(monkeypatch):
    client = _client()
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs):
        captured["params"] = kwargs.get("params", {})
        return {"conflict": True}

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "get_user", lambda *args, **kwargs: {"not_found": True})

    result = client.create_user(
        "alice",
        tenant="RGW1",
        caps="users=*",
        extra_params={"foo": "bar", "": "skip", "empty": None},
    )
    assert result == {"conflict": True}
    params = captured["params"]
    assert isinstance(params, dict)
    assert params["tenant"] == "RGW1"
    assert params["user-caps"] == "users=*"
    assert "caps" not in params
    assert params["foo"] == "bar"
    assert "" not in params
    assert "empty" not in params


def test_access_key_helpers_validation_and_tenant(monkeypatch):
    client = _client()

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"not_found": True})
    assert client.get_user_by_access_key("AKIA-MISS", allow_not_found=True) is None

    with pytest.raises(RGWAdminError, match="account-scoped access key creation is not supported"):
        client.create_access_key("alice", account_id="RGW1")
    with pytest.raises(RGWAdminError, match="access_key is required to delete a key"):
        client.delete_access_key("alice", "")
    with pytest.raises(RGWAdminError, match="access_key is required to update status"):
        client.set_access_key_status("alice", "", enabled=True)

    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs):
        captured["method"] = method
        captured["path"] = path
        captured["params"] = kwargs.get("params", {})
        return {}

    monkeypatch.setattr(client, "_request", fake_request)
    client.set_access_key_status("alice", "AKIA1", enabled=True, tenant="RGW1")
    assert captured["method"] == "PUT"
    assert captured["path"] == "/admin/user"
    assert captured["params"]["tenant"] == "RGW1"
    assert captured["params"]["key"] == "true"
    assert captured["params"]["generate-key"] == "false"
    assert captured["params"]["access-key"] == "AKIA1"
    assert captured["params"]["active"] == "true"


def testextract_keys_nested_and_invalid_payload_types():
    client = _client()
    assert client.extract_keys("invalid") == []

    payload = {
        "user": {"keys": [{"access_key": "AK-NESTED", "secret_key": "SK-NESTED"}]},
        "access_key": "AK-TOP",
        "secret_key": "SK-TOP",
        "status": "active",
    }
    keys = client.extract_keys(payload)
    assert keys[0]["access_key"] == "AK-TOP"
    assert keys[0]["status"] == "active"
    assert any(item.get("access_key") == "AK-NESTED" for item in keys)


def testextract_keys_merges_duplicate_metadata_for_same_access_key():
    client = _client()
    payload = {
        "keys": [
            {"access_key": "AK-1", "secret_key": "SK-1"},
            {"access_key": "AK-1", "create_time": "2026-03-12T10:00:00Z", "status": "enabled"},
        ],
    }
    keys = client.extract_keys(payload)
    assert len(keys) == 1
    assert keys[0]["access_key"] == "AK-1"
    assert keys[0]["secret_key"] == "SK-1"
    assert keys[0]["create_time"] == "2026-03-12T10:00:00Z"
    assert keys[0]["status"] == "enabled"


def testextract_keys_top_level_key_preserves_timestamp_fields():
    client = _client()
    payload = {
        "access_key": "AK-TOP",
        "secret_key": "SK-TOP",
        "create_date": "2026-03-12T11:30:00Z",
        "status": "enabled",
    }
    keys = client.extract_keys(payload)
    assert len(keys) == 1
    assert keys[0]["access_key"] == "AK-TOP"
    assert keys[0]["create_date"] == "2026-03-12T11:30:00Z"
    assert keys[0]["status"] == "enabled"


def test_account_and_user_listing_normalization_paths(monkeypatch):
    client = _client()

    monkeypatch.setattr(
        client,
        "_request",
        lambda *args, **kwargs: [
            None,
            {"id": "RGW1", "name": "One"},
            "RGW2",
            {"account_id": "RGW3", "display_name": " Three "},
            {"account_id": "   "},
        ],
    )
    compact = client.list_accounts(include_details=False)
    assert compact == [
        {"id": "RGW1", "name": "One", "account_id": "RGW1", "account_name": "One"},
        {"account_id": "RGW2", "id": "RGW2"},
        {"account_id": "RGW3", "display_name": " Three ", "id": "RGW3", "account_name": "Three"},
    ]

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: [{"id": "RGW1"}, {"id": "RGW2", "name": "Two"}])
    monkeypatch.setattr(
        client,
        "get_account",
        lambda account_id, allow_not_found=True: {"id": "RGW1", "email": "one@test"} if account_id == "RGW1" else None,
    )
    detailed = client.list_accounts(include_details=True)
    assert detailed[0]["account_id"] == "RGW1"
    assert detailed[1] == {"account_id": "RGW2", "id": "RGW2", "account_name": "Two"}

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"unexpected": True})
    assert client.list_users() == []
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: ["u1", {"uid": "u2"}])
    assert client.list_users() == [{"user": "u1"}, {"uid": "u2"}]


def test_update_user_helpers_and_bucket_usage_paths(monkeypatch):
    client = _client()
    captured: dict[str, object] = {}

    def fake_request(method: str, path: str, **kwargs):
        captured["path"] = path
        captured["params"] = kwargs.get("params", {})
        if path == "/admin/bucket":
            return {"not_found": True}
        return {"conflict": True}

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "get_user", lambda *args, **kwargs: {"uid": "alice"})

    result = client.update_user(
        "alice",
        tenant="RGW1",
        display_name="Alice",
        email="alice@test",
        suspended=True,
        max_buckets=5,
        op_mask="read, write",
        system=False,
        account_root=True,
        extra_params={"foo": "bar", "": "x", "none": None},
    )
    assert result == {"conflict": True}
    params = captured["params"]
    assert isinstance(params, dict)
    assert params["tenant"] == "RGW1"
    assert params["display-name"] == "Alice"
    assert params["suspended"] == "true"
    assert params["max-buckets"] == 5
    assert "max_buckets" not in params
    assert "admin" not in params
    assert params["system"] == "false"
    assert params["account-root"] == "true"
    assert params["foo"] == "bar"
    assert "" not in params
    assert "none" not in params

    monkeypatch.setattr(client, "get_user", lambda *args, **kwargs: None)
    assert client.list_user_keys("alice") == []

    bucket = client.get_bucket_info(
        "bucket-a",
        tenant="RGW1",
        uid="alice",
        stats=True,
        allow_not_found=True,
    )
    assert bucket is None

    client.get_usage(
        uid="alice",
        start=datetime(2026, 3, 1, tzinfo=timezone.utc),
        end=datetime(2026, 3, 2, tzinfo=timezone.utc),
        show_entries=True,
        show_summary=True,
        bucket="bucket-a",
        tenant="RGW1",
    )
    assert captured["path"] == "/admin/usage"
    usage_params = captured["params"]
    assert usage_params["uid"] == "RGW1$alice"
    assert usage_params["tenant"] == "RGW1"
    assert usage_params["bucket"] == "bucket-a"
    assert usage_params["show-entries"] == "true"
    assert usage_params["show-summary"] == "true"


def test_misc_admin_helpers_and_quota_paths(monkeypatch):
    client = _client()

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"not_found": True})
    assert client.list_topics("RGW1") == []
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"topics": "bad-type"})
    assert client.list_topics("RGW1") == []
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"other": True})
    assert client.list_topics("RGW1") == []

    captured: list[dict[str, object]] = []

    def fake_request(method: str, path: str, **kwargs):
        captured.append({"path": path, "params": kwargs.get("params", {})})
        return {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    client.get_all_buckets(uid="alice", tenant="RGW1", with_stats=False)
    client.set_bucket_quota(
        "bucket-a",
        tenant="RGW1",
        uid="alice",
        max_size_bytes=2 * 1024**3 + 1025,
        max_objects=50,
        enabled=False,
    )
    client.set_user_quota("alice", tenant="RGW1", max_size_bytes=2048, max_objects=5, enabled=True)
    client.set_user_caps("alice", "users=read", tenant="RGW1")

    assert captured[0]["params"] == {"format": "json", "uid": "RGW1$alice"}
    assert "tenant" not in captured[1]["params"]
    assert captured[1]["params"]["uid"] == "RGW1$alice"
    assert "account-id" not in captured[1]["params"]
    assert captured[1]["params"]["max-size-kb"] == 2 * 1024**2 + 1
    assert captured[2]["params"]["tenant"] == "RGW1"
    assert captured[2]["params"]["max-size"] == 2048
    assert captured[2]["params"]["max-objects"] == 5
    assert captured[3]["params"][2] == ("user-caps", "users=read")

    monkeypatch.setattr(client, "get_user", lambda *args, **kwargs: {"not_found": True})
    assert client.get_user_quota("alice", tenant="RGW1") == (None, None)

    monkeypatch.setattr(
        client,
        "get_user",
        lambda *args, **kwargs: {
            "user_quota": {"enabled": True, "max_size": 1, "max_objects": 2},
            "user": {
                "uid": "RGW1$alice",
                "user_quota": {"enabled": True, "max_size": 4096, "max_objects": 10},
            },
        },
    )
    assert client.get_user_quota("alice", tenant="RGW1") == (4096, 10)

    factory_client = get_rgw_admin_client(
        access_key="AKIA-TEST",
        secret_key="SECRET-TEST",
        endpoint="https://rgw-admin.example.test",
    )
    assert isinstance(factory_client, RGWAdminClient)


def test_create_user_with_account_id_returns_conflict_payload(monkeypatch):
    conflict_client = _client()
    monkeypatch.setattr(conflict_client, "_request", lambda *args, **kwargs: {"conflict": True})
    payload = conflict_client.create_user_with_account_id(
        "alice",
        "RGW1",
        display_name="Alice",
        account_root=False,
        email="alice@test",
        extra_params={"foo": "bar", "empty": None},
    )
    assert payload == {"conflict": True}


def test_create_user_with_account_id_supports_explicit_credentials(monkeypatch):
    client = _client()
    captured: list[dict[str, object]] = []

    def fake_request(method: str, path: str, **kwargs):
        captured.append(
            {
                "method": method,
                "path": path,
                "params": kwargs.get("params", {}),
            }
        )
        return {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    result = client.create_user_with_account_id(
        "root",
        "RGW1",
        tenant="research",
        generate_key=False,
        access_key="AK-EXPLICIT",
        secret_key="SECRET-EXPLICIT",
    )

    assert result == {"ok": True}
    params = captured[0]["params"]
    assert params["uid"] == "research$root"
    assert params["account-id"] == "RGW1"
    assert params["generate-key"] == "false"
    assert params["access-key"] == "AK-EXPLICIT"
    assert params["secret-key"] == "SECRET-EXPLICIT"

    with pytest.raises(ValueError, match="complete credential pair"):
        client.create_user_with_account_id(
            "root",
            "RGW1",
            access_key="AK-ONLY",
            generate_key=False,
        )
    with pytest.raises(ValueError, match="generate_key=False"):
        client.create_user_with_account_id(
            "root",
            "RGW1",
            access_key="AK",
            secret_key="SECRET",
        )


def test_create_and_delete_access_key_parameter_paths(monkeypatch):
    client = _client()
    captured: list[dict[str, object]] = []

    def fake_request(method: str, path: str, **kwargs):
        captured.append({"method": method, "path": path, "params": kwargs.get("params", {})})
        return {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    payload = client.create_access_key("alice", tenant="RGW1")
    assert payload == {"ok": True}
    assert captured[0]["params"]["tenant"] == "RGW1"
    assert "key-name" not in captured[0]["params"]

    client.delete_access_key("alice", "AKIA1", tenant="RGW1")
    assert captured[1]["method"] == "DELETE"
    assert captured[1]["params"]["uid"] == "RGW1$alice"
    assert captured[1]["params"]["access-key"] == "AKIA1"
    assert captured[1]["params"]["key"] == "AKIA1"
    assert captured[1]["params"]["tenant"] == "RGW1"


def testextract_keys_with_list_and_empty_dict():
    client = _client()
    keys = client.extract_keys([{"access_key": "AK-LIST", "secret_key": "SK-LIST"}])
    assert keys == [{"access_key": "AK-LIST", "secret_key": "SK-LIST"}]
    assert client.extract_keys({}) == []


@pytest.mark.parametrize("field_name", ["s3_credentials", "key"])
def testextract_keys_supports_rgw_collection_aliases(field_name):
    client = _client()

    keys = client.extract_keys(
        {field_name: [{"access_key": "AK-ALIAS", "secret_key": "SK-ALIAS"}]}
    )

    assert keys == [{"access_key": "AK-ALIAS", "secret_key": "SK-ALIAS"}]


def test_create_update_delete_account_branches(monkeypatch):
    client = _client()
    calls: list[dict[str, object]] = []

    def fake_request(method: str, path: str, **kwargs):
        params = kwargs.get("params", {})
        calls.append({"method": method, "path": path, "params": params})
        if path == "/admin/account" and method == "POST" and params.get("name") == "missing-api":
            return {"not_found": True}
        if path == "/admin/account" and method == "POST" and params.get("id") == "RGW-CONFLICT":
            return {"conflict": True}
        if path == "/admin/account" and method == "PUT" and params.get("id") == "RGW-UPD":
            return {"conflict": True}
        return {"id": params.get("id", "RGW-OK")}

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "get_account", lambda *args, **kwargs: pytest.fail("Conflict must not trigger lookup"))

    created = client.create_account(
        account_id="RGW-CONFLICT",
        account_name="existing",
        tenant="team_a",
        email="acc@test",
        max_users=10,
        max_buckets=20,
        max_roles=30,
        max_groups=40,
        max_access_keys=50,
        extra_params={"foo": "bar", "none": None, "": "skip"},
    )
    assert created == {"conflict": True}
    create_params = calls[0]["params"]
    assert create_params["tenant"] == "team_a"
    assert create_params["email"] == "acc@test"
    assert create_params["max-users"] == 10
    assert create_params["max-buckets"] == 20
    assert create_params["max-roles"] == 30
    assert create_params["max-groups"] == 40
    assert create_params["max-access-keys"] == 50
    assert create_params["foo"] == "bar"
    assert "none" not in create_params
    assert "" not in create_params

    with pytest.raises(RGWAdminError, match="account API not available"):
        client.create_account(account_name="missing-api")

    updated = client.update_account(
        "RGW-UPD",
        account_name="updated",
        email="updated@test",
        extra_params={"foo": "bar", "skip": None, "": "bad"},
    )
    assert updated == {"conflict": True}
    assert calls[-1]["method"] == "PUT"
    update_params = calls[-1]["params"]
    assert update_params["name"] == "updated"
    assert update_params["email"] == "updated@test"
    assert update_params["foo"] == "bar"
    assert "skip" not in update_params

    deleted = client.delete_account("RGW-DEL")
    assert deleted == {"id": "RGW-DEL"}


@pytest.mark.parametrize("extra_key", ["id", "account_id", "NAME", " format ", "max-buckets", "email", "tenant"])
def test_account_raw_params_cannot_override_dedicated_fields(monkeypatch, extra_key):
    client = _client()
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: pytest.fail("Unexpected RGW mutation"))
    with pytest.raises(ValueError, match="cannot be overridden"):
        client.create_account(account_id="RGW1", account_name="safe", extra_params={extra_key: "other"})
    with pytest.raises(ValueError, match="cannot be overridden"):
        client.update_account("RGW1", extra_params={extra_key: "other"})


def test_explicit_technical_credentials_are_separate_from_user_extra_params(monkeypatch):
    client = _client()
    calls = []
    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: calls.append(kwargs["params"]) or {"uid": "service"})
    client.create_user("service", generate_key=False, access_key="AK", secret_key="SK",
                       extra_params={"max-buckets": 0})
    assert calls == [{"uid": "service", "display-name": "service", "email": "",
                      "generate-key": "false", "max-buckets": 0, "access-key": "AK", "secret-key": "SK"}]
    with pytest.raises(ValueError, match="identity"):
        client.create_user("service", generate_key=False,
                           extra_params={"access-key": "AK", "secret-key": "SK"})
    with pytest.raises(ValueError, match="complete credential pair"):
        client.create_user("service", generate_key=False, access_key="AK")
    with pytest.raises(ValueError, match="generate_key=False"):
        client.create_user("service", access_key="AK", secret_key="SK")
    assert len(calls) == 1


def test_account_quota_and_get_account_success_paths(monkeypatch):
    client = _client()
    captured: list[dict[str, object]] = []

    def fake_request(method: str, path: str, **kwargs):
        params = kwargs.get("params", {})
        captured.append({"method": method, "path": path, "params": params})
        if path == "/admin/account" and method == "GET":
            return {"id": params["id"]}
        return {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    account = client.get_account("RGW1", allow_not_found=True)
    assert account == {"id": "RGW1"}

    client.set_account_quota("RGW1", max_size_bytes=2048, max_objects=3, enabled=False)
    bytes_params = captured[-1]["params"]
    assert bytes_params["max-size"] == 2048
    assert bytes_params["max-objects"] == 3
    assert bytes_params["enabled"] == "false"

    client.set_account_quota("RGW1", max_size_bytes=2 * 1024**3 + 1024, enabled=True)
    enabled_params = captured[-1]["params"]
    assert enabled_params["max-size"] == 2 * 1024**3 + 1024
    assert enabled_params["enabled"] == "true"


def test_get_account_optional_not_implemented_marks_api_unsupported_and_caches(monkeypatch):
    client = _client()
    captured: list[tuple[str, str, dict[str, object]]] = []

    def fake_request(method: str, path: str, **kwargs):
        captured.append((method, path, kwargs))
        return {"not_implemented": True}

    monkeypatch.setattr(client, "_request", fake_request)

    assert client.get_account("RGW1", allow_not_found=True, allow_not_implemented=True) is None
    assert client.get_account("RGW2", allow_not_found=True, allow_not_implemented=True) is None
    assert client.account_api_supported is False
    assert len(captured) == 1
    assert captured[0][1] == "/admin/account"


def test_get_account_strict_still_raises_when_account_api_is_unavailable(monkeypatch):
    client = _client()

    def fake_request(method: str, path: str, **kwargs):
        raise RGWAdminError("RGW admin error 405: MethodNotAllowed")

    monkeypatch.setattr(client, "_request", fake_request)

    with pytest.raises(RGWAdminError, match="405"):
        client.get_account("RGW1", allow_not_found=True)


def test_bucket_info_usage_and_user_key_success_paths(monkeypatch):
    client = _client()
    captured: list[dict[str, object]] = []

    def fake_request(method: str, path: str, **kwargs):
        params = kwargs.get("params", {})
        captured.append({"method": method, "path": path, "params": params})
        if path == "/admin/bucket":
            return {"bucket": params.get("bucket", "b"), "id": 1}
        if path == "/admin/usage":
            return {"entries": []}
        return {"ok": True}

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "get_user", lambda *args, **kwargs: {"keys": [{"access_key": "AK1", "secret_key": "SK1"}]})

    assert client.list_user_keys("alice") == [{"access_key": "AK1", "secret_key": "SK1"}]
    bucket = client.get_bucket_info("bucket-a", allow_not_found=True, stats=False)
    assert bucket == {"bucket": "bucket-a", "id": 1}
    assert client._format_usage_timestamp("2026-03-05") == "2026-03-05"
    usage = client.get_usage(show_entries=False, show_summary=False)
    assert usage == {"entries": []}
    assert "show-entries" not in captured[-1]["params"]
    assert "show-summary" not in captured[-1]["params"]


def test_delete_user_passes_tenant(monkeypatch):
    client = _client()
    captured: list[dict[str, object]] = []

    def fake_delete(method: str, path: str, **kwargs):
        params = kwargs.get("params", {})
        captured.append(params)
        return {}

    monkeypatch.setattr(client, "_request", fake_delete)
    client.delete_user("alice", tenant="RGW1")
    assert captured[-1]["tenant"] == "RGW1"

def test_rgw_admin_remaining_small_branches(monkeypatch):
    client = _client()
    assert client.extract_keys({"keys": []}) == []

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"unexpected": True})
    assert client.list_accounts(include_details=True) == []

    monkeypatch.setattr(client, "_request", lambda *args, **kwargs: {"conflict": True})
    monkeypatch.setattr(client, "get_account", lambda *args, **kwargs: {"not_found": True})
    assert client.create_account(account_id="RGW1", account_name="Acc") == {"conflict": True}


def test_explicit_s3_key_pair_disables_generation_and_is_atomic(monkeypatch):
    client = _client()
    captured = []
    monkeypatch.setattr(client, "_request", lambda method, path, **kwargs: captured.append(kwargs["params"]) or {})
    client.create_access_key("owned-user", access_key="FIXED-ACCESS", secret_key="FIXED-SECRET")
    assert captured[0]["generate-key"] == "false" and captured[0]["key-type"] == "s3"
    assert captured[0]["access-key"] == "FIXED-ACCESS" and captured[0]["secret-key"] == "FIXED-SECRET"
    with pytest.raises(ValueError):
        client.create_access_key("owned-user", access_key="INCOMPLETE")
    assert len(captured) == 1
