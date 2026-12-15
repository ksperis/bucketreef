# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from types import SimpleNamespace

import pytest

from app.models.s3_account import S3AccountUpdate
from app.models.s3_user import S3UserUpdate
from app.services.s3_account_rgw_settings_service import S3AccountRgwSettingsService
from app.services.s3_account_metrics_service import S3AccountMetricsService
from app.services.s3_user_metrics_service import S3UserMetricsService
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.s3_user_rgw_settings_service import S3UserRgwSettingsService


class _FakeAdmin:
    def __init__(
        self,
        *,
        caps: str = "users=read,write;accounts=read,write",
        account: dict | None = None,
        user: dict | None = None,
    ) -> None:
        self.caps = caps
        self.account = account or {}
        self.user = user or {}
        self.account_updates: list[tuple[str, dict[str, int]]] = []
        self.user_updates: list[tuple[str, str | None, int]] = []
        self.user_reads: list[tuple[str, str | None]] = []
        self.user_quota_updates: list[tuple[str, str | None, int | None, int | None, bool]] = []

    def get_user_by_access_key(self, _access_key: str, allow_not_found: bool = False):
        assert allow_not_found is True
        return {"caps": self.caps}

    def get_account(
        self,
        account_id: str,
        allow_not_found: bool = False,
        allow_not_implemented: bool = False,
    ):
        assert allow_not_found is True
        assert allow_not_implemented is True
        return {"id": account_id, **self.account}

    def update_account(self, account_id: str, **values: int):
        self.account_updates.append((account_id, values))
        return {"id": account_id, **values}

    def get_user(self, uid: str, tenant: str | None = None, allow_not_found: bool = False):
        assert allow_not_found is True
        self.user_reads.append((uid, tenant))
        return {"uid": uid, "tenant": tenant or "", "keys": [{"access_key": "AKIA-ALICE"}], **self.user}

    @staticmethod
    def extract_keys(data):
        return data.get("keys", [])

    def update_user(self, uid: str, *, tenant: str | None = None, max_buckets: int | None = None, **_kwargs):
        assert max_buckets is not None
        self.user_updates.append((uid, tenant, max_buckets))
        return {"uid": uid, "tenant": tenant or "", "max_buckets": max_buckets}

    def set_user_quota(self, uid, *, tenant=None, max_size_bytes=None, max_objects=None, enabled=True):
        self.user_quota_updates.append((uid, tenant, max_size_bytes, max_objects, enabled))
        return {"ok": True}


class _AccountRgwContext:
    def __init__(self, admin: _FakeAdmin) -> None:
        self.admin = admin
        self.endpoint = SimpleNamespace(admin_access_key="AKIA-ADMIN")

    def resolve_storage_endpoint(self, _endpoint_id: int):
        return self.endpoint

    def admin_for_endpoint(self, _endpoint):
        return self.admin


class _UserRgwContext:
    def __init__(self, admin: _FakeAdmin, *, tenant: str = "team-a") -> None:
        self.admin = admin
        self.tenant = tenant
        self.endpoint = SimpleNamespace(admin_access_key="AKIA-ADMIN")

    def endpoint_for_context(self, _context):
        return self.endpoint

    def admin_for_endpoint(self, _endpoint):
        return self.admin

    def verified_user(self, context, admin):
        return S3UserRgwContextService.verified_user(
            SimpleNamespace(rgw_user_uid=context.rgw_user_uid, rgw_tenant=self.tenant, access_key="AKIA-ALICE"),
            admin,
        )


def test_account_metrics_reads_all_remote_limits():
    admin = _FakeAdmin(account={
        "max_buckets": 101,
        "max_users": 22,
        "max_roles": 33,
        "max_groups": 44,
    })
    context = SimpleNamespace(rgw_account_id="RGW000000000000001")

    assert S3AccountMetricsService().get_limits(context, admin)[2:] == (101, 22, 33, 44)


def test_user_metrics_reads_remote_max_buckets_with_tenant_identity():
    admin = _FakeAdmin(user={"max_buckets": 17})
    context = SimpleNamespace(rgw_user_uid="alice", rgw_tenant="team-a")

    assert S3UserMetricsService().get_limits(context, admin)[2] == 17


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (S3AccountUpdate(max_buckets=12), {"max_buckets": 12}),
        (S3AccountUpdate(max_buckets=0), {"max_buckets": 0}),
        (S3AccountUpdate(max_buckets=None), {"max_buckets": 0}),
        (S3AccountUpdate(max_users=9, max_roles=None), {"max_users": 9, "max_roles": 0}),
    ],
)
def test_account_limit_updates_preserve_field_presence(payload: S3AccountUpdate, expected: dict[str, int]):
    admin = _FakeAdmin(account={"max_buckets": 7, "max_users": 8, "max_roles": 0, "max_groups": 10})
    context = _AccountRgwContext(admin)
    service = S3AccountRgwSettingsService(context)

    snapshot = service.capture("RGW000000000000001", context.endpoint, payload.model_fields_set)
    restorations = []
    service.apply_update(snapshot, payload, lambda _, restore: restorations.append(restore))

    assert admin.account_updates == [("RGW000000000000001", expected)]
    assert len(restorations) == 1
    restorations[0]()
    assert admin.account_updates[-1] == ("RGW000000000000001", {
        field: admin.account[field] for field in expected
    })


def test_account_limit_omission_is_unchanged():
    admin = _FakeAdmin(account={"max_buckets": 7})
    context = _AccountRgwContext(admin)
    service = S3AccountRgwSettingsService(context)
    payload = S3AccountUpdate()

    snapshot = service.capture("RGW000000000000001", context.endpoint, payload.model_fields_set)
    service.apply_update(snapshot, payload, lambda *_: pytest.fail("unexpected restoration"))
    assert admin.account_updates == []


def test_account_limit_update_requires_accounts_write():
    admin = _FakeAdmin(caps="accounts=read", account={"max_buckets": 7})
    context = _AccountRgwContext(admin)
    service = S3AccountRgwSettingsService(context)

    with pytest.raises(ValueError, match="accounts_write"):
        service.capture("RGW000000000000001", context.endpoint, {'max_buckets'})


def test_account_limit_snapshot_rejects_missing_requested_value():
    admin = _FakeAdmin(account={"max_buckets": 7})
    context = _AccountRgwContext(admin)
    service = S3AccountRgwSettingsService(context)

    with pytest.raises(ValueError, match="max_users"):
        service.capture("RGW000000000000001", context.endpoint, {'max_users'})

    assert admin.account_updates == []


def test_account_limit_snapshot_rejects_conflicting_account_identity():
    admin = _FakeAdmin(account={"account_id": "RGW-OTHER", "max_buckets": 7})
    context = _AccountRgwContext(admin)
    service = S3AccountRgwSettingsService(context)

    with pytest.raises(ValueError, match="identity"):
        service.capture("RGW000000000000001", context.endpoint, {'max_buckets'})

    assert admin.account_updates == []


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (S3UserUpdate(max_buckets=12), 12),
        (S3UserUpdate(max_buckets=0), 0),
        (S3UserUpdate(max_buckets=None), 0),
    ],
)
def test_user_limit_updates_preserve_field_presence(payload: S3UserUpdate, expected: int):
    admin = _FakeAdmin(user={"max_buckets": 7})
    service = S3UserRgwSettingsService(_UserRgwContext(admin))
    context = SimpleNamespace(rgw_user_uid="alice")

    snapshot = service.capture(context, payload)
    service.apply_update(snapshot, payload, lambda *_: None)

    assert admin.user_updates == [("alice", "team-a", expected)]
    assert admin.user_reads == [("alice", "team-a")]


def test_user_limit_omission_is_unchanged():
    admin = _FakeAdmin(user={"max_buckets": 7})
    service = S3UserRgwSettingsService(_UserRgwContext(admin))
    context = SimpleNamespace(rgw_user_uid="alice")
    payload = S3UserUpdate()

    assert service.requested(payload) is False
    service.apply_update(service.capture(context, payload), payload, lambda *_: pytest.fail("unexpected restoration"))
    assert admin.user_updates == []


def test_user_limit_update_requires_users_write():
    admin = _FakeAdmin(caps="users=read", user={"max_buckets": 7})
    service = S3UserRgwSettingsService(_UserRgwContext(admin))

    with pytest.raises(ValueError, match="users_write"):
        service.capture(SimpleNamespace(rgw_user_uid="alice"), S3UserUpdate(max_buckets=12))


def test_user_limit_snapshot_rejects_missing_value():
    admin = _FakeAdmin()
    service = S3UserRgwSettingsService(_UserRgwContext(admin))

    with pytest.raises(ValueError, match="max_buckets"):
        service.capture(SimpleNamespace(rgw_user_uid="alice"), S3UserUpdate(max_buckets=12))

    assert admin.user_updates == []


@pytest.mark.parametrize("previous", [-1, 0, 7])
def test_user_limit_restore_preserves_original_value(previous):
    admin = _FakeAdmin(user={"max_buckets": previous})
    service = S3UserRgwSettingsService(_UserRgwContext(admin))
    payload = S3UserUpdate(max_buckets=12)
    snapshot = service.capture(SimpleNamespace(rgw_user_uid="alice"), payload)
    restorations = []

    service.apply_update(snapshot, payload, lambda _, restore: restorations.append(restore))
    assert len(restorations) == 1
    restorations[0]()

    assert admin.user_updates == [("alice", "team-a", 12), ("alice", "team-a", previous)]


def test_user_limit_capture_rejects_mismatched_uid_and_tenant():
    admin = _FakeAdmin(user={"uid": "bob", "tenant": "team-b", "max_buckets": 7})
    service = S3UserRgwSettingsService(_UserRgwContext(admin, tenant="team-a"))

    with pytest.raises(ValueError, match="different user identity|another tenant"):
        service.capture(SimpleNamespace(rgw_user_uid="alice"), S3UserUpdate(max_buckets=12))


def test_user_limit_capture_rejects_missing_stored_key():
    admin = _FakeAdmin(user={"max_buckets": 7, "keys": []})
    service = S3UserRgwSettingsService(_UserRgwContext(admin))

    with pytest.raises(ValueError, match="no longer owns its stored access key"):
        service.capture(SimpleNamespace(rgw_user_uid="alice"), S3UserUpdate(max_buckets=12))

    assert admin.user_updates == []
    assert admin.user_reads == [("alice", "team-a")]


def test_combined_user_settings_keep_verified_tenant_for_mutations_and_restorations():
    admin = _FakeAdmin(user={
        "max_buckets": 7,
        "user_quota": {"enabled": True, "max_size": 4096, "max_objects": 20},
    })
    service = S3UserRgwSettingsService(_UserRgwContext(admin, tenant="team-a"))
    payload = S3UserUpdate(max_buckets=None, quota_max_objects=25)
    snapshot = service.capture(SimpleNamespace(rgw_user_uid="alice"), payload)
    restorations = []

    service.apply_update(snapshot, payload, lambda _, restore: restorations.append(restore))
    for restore in reversed(restorations):
        restore()

    assert admin.user_reads == [("alice", "team-a")]
    assert admin.user_updates == [("alice", "team-a", 0), ("alice", "team-a", 7)]
    assert admin.user_quota_updates == [
        ("alice", "team-a", None, 25, True),
        ("alice", "team-a", 4096, 20, True),
    ]
