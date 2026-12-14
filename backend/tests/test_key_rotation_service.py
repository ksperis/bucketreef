# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations
from typing import Optional

import pytest

@pytest.fixture(autouse=True)
def fake_replacement_client(monkeypatch):
    monkeypatch.setattr("app.services.durable_key_rotation_service.get_rgw_admin_client", lambda **kwargs: _active_registry[0])

_active_registry = [None]

from app.db import ManagedPrivateAccess, S3Account, S3Connection, S3User, StorageEndpoint, User
from app.core.domain_enums import StorageProvider
from app.models.key_rotation import KeyRotationRequest, KeyRotationType
from app.services.key_rotation_service import KeyRotationService
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from tests.service_identity_helpers import service_identity
from tests.storage_endpoint_features import persisted_endpoint_features


class FakeRgwRegistry:
    def __init__(self, *, status_supported: bool = True) -> None:
        self.identities: dict[tuple[str, Optional[str]], dict] = {}
        self.access_index: dict[str, tuple[str, Optional[str]]] = {}
        self.counter = 1
        self.status_supported = status_supported

    def add_identity(
        self,
        *,
        uid: str,
        tenant: Optional[str],
        keys: list[tuple[str, str]],
        account_id: Optional[str] = None,
        admin: bool = False,
        system: bool = False,
    ) -> None:
        key = (uid, tenant)
        payload = {
            "uid": uid,
            "tenant": tenant,
            "account_id": account_id,
            "admin": admin,
            "system": system,
            "keys": [
                {"access_key": access_key, "secret_key": secret_key, "status": "enabled"}
                for access_key, secret_key in keys
            ],
        }
        self.identities[key] = payload
        for entry in payload["keys"]:
            self.access_index[entry["access_key"]] = key

    def resolve_identity(self, uid: str, tenant: Optional[str]) -> Optional[dict]:
        if tenant is not None:
            exact = self.identities.get((uid, tenant))
            if exact:
                return exact
        exact_default = self.identities.get((uid, None))
        if exact_default:
            return exact_default
        if tenant is None:
            for (candidate_uid, _), payload in self.identities.items():
                if candidate_uid == uid:
                    return payload
        return None


class FakeRGWAdmin:
    def __init__(self, registry: FakeRgwRegistry) -> None:
        self.registry = registry
        _active_registry[0] = self

    def extract_keys(self, data):  # noqa: ANN001
        return RGWAdminClient.extract_keys(self, data)

    def _serialize_payload(self, identity: dict) -> dict:
        return {
            "uid": identity["uid"],
            "tenant": identity["tenant"],
            "account_id": identity["account_id"],
            "admin": identity["admin"],
            "system": identity["system"],
            "caps": "users=read,write;accounts=read",
            "keys": [dict(entry) for entry in identity["keys"]],
        }

    def get_user_by_access_key(self, access_key: str, allow_not_found: bool = False):  # noqa: ARG002
        identity_key = self.registry.access_index.get(access_key)
        if not identity_key:
            return None
        identity = self.registry.identities[identity_key]
        return self._serialize_payload(identity)

    def get_user(self, uid: str, tenant: Optional[str] = None, allow_not_found: bool = False):  # noqa: ARG002
        identity = self.registry.resolve_identity(uid, tenant)
        if not identity:
            return {"not_found": True}
        return self._serialize_payload(identity)

    def create_access_key(self, uid: str, tenant: Optional[str] = None, *, access_key: str, secret_key: str):
        identity = self.registry.resolve_identity(uid, tenant)
        if not identity:
            raise RGWAdminError("user not found")
        index = self.registry.counter
        self.registry.counter += 1
        entry = {
            "access_key": access_key,
            "secret_key": secret_key,
            "status": "enabled",
        }
        identity["keys"].append(dict(entry))
        identity_key = (identity["uid"], identity["tenant"])
        self.registry.access_index[entry["access_key"]] = identity_key
        return {"keys": [entry]}

    def delete_access_key(self, uid: str, access_key: str, tenant: Optional[str] = None) -> None:
        identity = self.registry.resolve_identity(uid, tenant)
        if not identity:
            raise RGWAdminError("user not found")
        previous_count = len(identity["keys"])
        identity["keys"] = [entry for entry in identity["keys"] if entry.get("access_key") != access_key]
        if len(identity["keys"]) == previous_count:
            raise RGWAdminError("key not found")
        self.registry.access_index.pop(access_key, None)

    def set_access_key_status(self, uid: str, access_key: str, enabled: bool, tenant: Optional[str] = None) -> None:
        if not self.registry.status_supported:
            raise RGWAdminError("status update not supported")
        identity = self.registry.resolve_identity(uid, tenant)
        if not identity:
            raise RGWAdminError("user not found")
        for entry in identity["keys"]:
            if entry.get("access_key") == access_key:
                entry["status"] = "enabled" if enabled else "suspended"
                return
        raise RGWAdminError("key not found")


class SupervisionRestrictedRGWAdmin(FakeRGWAdmin):
    def __init__(self, registry: FakeRgwRegistry, *, access_key: str) -> None:
        super().__init__(registry)
        self._access_key = access_key

    def get_user_by_access_key(self, access_key: str, allow_not_found: bool = False):  # noqa: ARG002
        if self._access_key.startswith("SUP-"):
            raise RGWAdminError("RGW admin error 403:")
        return super().get_user_by_access_key(access_key, allow_not_found=allow_not_found)


def _seed_endpoint(db_session, *, name: str) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name=name,
        endpoint_url=f"https://{name}.example.test",
        provider=StorageProvider.CEPH.value,
        admin_access_key="ADM-OLD",
        admin_secret_key="ADM-OLD-SEC",
        service_identities=[
            service_identity("supervision", "SUP-OLD", "SUP-OLD-SEC"),
            service_identity("ceph_admin", "CADM-OLD", "CADM-OLD-SEC"),
        ],
        features=persisted_endpoint_features("features:\n  admin:\n    enabled: true\n"),
        is_default=True,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def test_endpoint_resource_listing_is_scoped_to_persisted_endpoint(db_session):
    default_endpoint = _seed_endpoint(db_session, name="ceph-default-listing")
    secondary_endpoint = StorageEndpoint(
        name="ceph-secondary-listing",
        endpoint_url="https://ceph-secondary-listing.example.test",
        provider=StorageProvider.CEPH.value,
        features=persisted_endpoint_features("features:\n  admin:\n    enabled: true\n"),
        is_default=False,
        is_editable=True,
    )
    db_session.add(secondary_endpoint)
    db_session.flush()

    account_default = S3Account(
        name="account-default",
        rgw_account_id="RGW00000000000000101",
        rgw_user_uid="RGW00000000000000101-admin",
        storage_endpoint_id=default_endpoint.id,
    )
    account_secondary = S3Account(
        name="account-secondary",
        rgw_account_id="RGW00000000000000102",
        rgw_user_uid="RGW00000000000000102-admin",
        storage_endpoint_id=secondary_endpoint.id,
    )
    user_default = S3User(
        name="user-default",
        rgw_user_uid="user-default",
        rgw_access_key="USR-DEFAULT",
        rgw_secret_key="USR-DEFAULT-SEC",
        storage_endpoint_id=default_endpoint.id,
    )
    user_secondary = S3User(
        name="user-secondary",
        rgw_user_uid="user-secondary",
        rgw_access_key="USR-SECONDARY",
        rgw_secret_key="USR-SECONDARY-SEC",
        storage_endpoint_id=secondary_endpoint.id,
    )
    db_session.add_all(
        [
            account_default,
            account_secondary,
            user_default,
            user_secondary,
        ]
    )
    db_session.commit()

    service = KeyRotationService(db_session)

    assert service._rotation_targets(default_endpoint, KeyRotationType.ACCOUNT) == (
        [account_default],
        "account",
        None,
    )
    assert service._rotation_targets(default_endpoint, KeyRotationType.S3_USER) == (
        [user_default],
        "s3_user",
        None,
    )
    assert service._rotation_targets(secondary_endpoint, KeyRotationType.ACCOUNT) == (
        [account_secondary],
        "account",
        None,
    )
    assert service._rotation_targets(secondary_endpoint, KeyRotationType.S3_USER) == (
        [user_secondary],
        "s3_user",
        None,
    )


@pytest.mark.parametrize("rgw_tenant", ["", "customer01"])
def test_rotate_keys_across_endpoint_account_and_user_deletes_old_keys(db_session, monkeypatch, rgw_tenant):
    endpoint = _seed_endpoint(db_session, name="ceph-main-1")
    account = S3Account(
        name="acc-one",
        rgw_tenant=rgw_tenant,
        rgw_account_id="RGW00000000000000001",
        rgw_user_uid="RGW00000000000000001-admin",
        rgw_access_key="ACC-OLD",
        rgw_secret_key="ACC-OLD-SEC",
        storage_endpoint_id=endpoint.id,
    )
    s3_user = S3User(
        name="user-one",
        rgw_user_uid="user-one",
        rgw_access_key="USR-OLD",
        rgw_secret_key="USR-OLD-SEC",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.add(s3_user)
    db_session.commit()

    registry = FakeRgwRegistry()
    registry.add_identity(uid="svc-admin", tenant=None, keys=[("ADM-OLD", "ADM-OLD-SEC")], admin=True)
    registry.add_identity(uid="svc-supervision", tenant=None, keys=[("SUP-OLD", "SUP-OLD-SEC")], admin=True)
    registry.add_identity(
        uid="RGW00000000000000001-admin",
        tenant=rgw_tenant or None,
        keys=[("ACC-OLD", "ACC-OLD-SEC")],
        account_id="RGW00000000000000001",
    )
    registry.add_identity(uid="user-one", tenant=None, keys=[("USR-OLD", "USR-OLD-SEC")])

    def fake_client_factory(access_key: Optional[str] = None, **kwargs):  # noqa: ANN003, ARG001
        if not access_key or access_key not in registry.access_index:
            raise RGWAdminError("unknown access key")
        return FakeRGWAdmin(registry)

    monkeypatch.setattr(
        "app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client",
        lambda _endpoint, **kwargs: fake_client_factory(access_key=_endpoint.admin_access_key, secret_key=_endpoint.admin_secret_key),
    )

    service = KeyRotationService(db_session)
    result = service.rotate_keys(
        KeyRotationRequest(
            endpoint_ids=[endpoint.id],
            key_types=[
                KeyRotationType.ENDPOINT_ADMIN,
                KeyRotationType.ENDPOINT_SUPERVISION,
                KeyRotationType.ACCOUNT,
                KeyRotationType.S3_USER,
            ],
            deactivate_only=False,
        )
    )

    db_session.refresh(endpoint)
    db_session.refresh(account)
    db_session.refresh(s3_user)

    assert result.summary.failed == 0
    assert result.summary.rotated == 3
    assert result.summary.skipped == 1
    assert result.summary.deleted_old_keys == 3
    assert result.summary.disabled_old_keys == 0

    assert endpoint.admin_access_key != "ADM-OLD"
    assert endpoint.service_identity("supervision").access_key == "SUP-OLD"
    assert account.rgw_access_key != "ACC-OLD"
    assert s3_user.rgw_access_key != "USR-OLD"

    assert "ADM-OLD" not in registry.access_index
    assert "SUP-OLD" in registry.access_index
    assert "ACC-OLD" not in registry.access_index
    assert "USR-OLD" not in registry.access_index


def test_rotate_keys_can_deactivate_old_keys_instead_of_deleting(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-main-2")
    s3_user = S3User(
        name="user-two",
        rgw_user_uid="user-two",
        rgw_access_key="USR2-OLD",
        rgw_secret_key="USR2-OLD-SEC",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(s3_user)
    db_session.commit()

    registry = FakeRgwRegistry(status_supported=True)
    registry.add_identity(uid="svc-admin", tenant=None, keys=[("ADM-OLD", "ADM-OLD-SEC")], admin=True)
    registry.add_identity(uid="user-two", tenant=None, keys=[("USR2-OLD", "USR2-OLD-SEC")])

    def fake_client_factory(access_key: Optional[str] = None, **kwargs):  # noqa: ANN003, ARG001
        if not access_key or access_key not in registry.access_index:
            raise RGWAdminError("unknown access key")
        return FakeRGWAdmin(registry)

    monkeypatch.setattr(
        "app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client",
        lambda _endpoint, **kwargs: fake_client_factory(access_key=_endpoint.admin_access_key, secret_key=_endpoint.admin_secret_key),
    )

    service = KeyRotationService(db_session)
    result = service.rotate_keys(
        KeyRotationRequest(
            endpoint_ids=[endpoint.id],
            key_types=[KeyRotationType.S3_USER],
            deactivate_only=True,
        )
    )

    db_session.refresh(s3_user)
    assert result.summary.failed == 0
    assert result.summary.rotated == 1
    assert result.summary.deleted_old_keys == 0
    assert result.summary.disabled_old_keys == 1
    assert s3_user.rgw_access_key != "USR2-OLD"

    identity = registry.resolve_identity("user-two", None)
    assert identity is not None
    old_entry = next((entry for entry in identity["keys"] if entry["access_key"] == "USR2-OLD"), None)
    assert old_entry is not None
    assert old_entry.get("status") == "suspended"


def test_rotates_managed_personal_key_and_preserves_managed_access(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-managed-personal")
    owner = User(email="managed-rotation@example.test", hashed_password="x", role="ui_user")
    account = S3Account(
        name="Account for managed rotation", rgw_account_id="RGW00000000000000002",
        rgw_user_uid="account-root", rgw_access_key="ROOT-KEY", rgw_secret_key="ROOT-SECRET",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add_all([owner, account])
    db_session.flush()
    principal = f"bkr-private-u{owner.id}-acc{account.id}"
    connection = S3Connection(
        created_by_user_id=owner.id, storage_endpoint_id=endpoint.id, name="Existing managed IAM",
        access_key_id="MANAGED-OLD", secret_access_key="MANAGED-OLD-SECRET", server_managed=True,
        access_manager=False, access_browser=False,
    )
    db_session.add(connection)
    db_session.flush()
    access = ManagedPrivateAccess(
        owner_user_id=owner.id, source_context_type="account", source_context_id=account.id,
        s3_connection_id=connection.id, remote_principal_identifier=principal, remote_principal_type="iam_user",
        iam_username=principal, iam_inline_policy_names=["customized"], state="active",
        created_remote_principal=True, created_access_key=True, access_key_id="MANAGED-OLD",
    )
    db_session.add(access)
    db_session.commit()
    registry = FakeRgwRegistry()
    registry.add_identity(uid="svc-admin", tenant=None, keys=[("ADM-OLD", "ADM-OLD-SEC")], admin=True)
    registry.add_identity(uid=principal, tenant=None, keys=[("MANAGED-OLD", "MANAGED-OLD-SECRET")], account_id=account.rgw_account_id)
    monkeypatch.setattr(
        "app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client",
        lambda _endpoint, **_kwargs: FakeRGWAdmin(registry),
    )

    outcome = KeyRotationService(db_session).rotate_keys(KeyRotationRequest(
        endpoint_ids=[endpoint.id], key_types=[KeyRotationType.MANAGED_PRIVATE_ACCESS], deactivate_only=False,
    ))

    assert outcome.summary.rotated == 1, outcome.results
    assert account.rgw_access_key == "ROOT-KEY"
    assert access.access_key_id == connection.access_key_id != "MANAGED-OLD"
    assert access.iam_username == principal and access.iam_inline_policy_names == ["customized"]
    assert not connection.access_manager and not connection.access_browser
    keys, = registry.resolve_identity(principal, None)["keys"]
    assert (keys["access_key"], keys["secret_key"]) == (connection.access_key_id, connection.secret_access_key)
    assert connection.secret_access_key not in outcome.model_dump_json()


def test_rotate_keys_reports_error_for_non_ceph_endpoint(db_session):
    endpoint = StorageEndpoint(
        name="other-main",
        endpoint_url="https://other-main.example.test",
        provider=StorageProvider.OTHER.value,
        features=persisted_endpoint_features("features:\n  admin:\n    enabled: false\n"),
        is_default=True,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)

    service = KeyRotationService(db_session)
    result = service.rotate_keys(
        KeyRotationRequest(
            endpoint_ids=[endpoint.id],
            key_types=[KeyRotationType.ACCOUNT],
            deactivate_only=False,
        )
    )

    assert result.summary.total == 1
    assert result.summary.failed == 1
    assert result.results[0].status == "failed"
    assert "only supported for Ceph" in (result.results[0].message or "")


def test_deployment_managed_endpoint_credentials_are_skipped_without_rgw_calls(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-env-managed")
    endpoint.is_editable = False
    db_session.add(endpoint)
    db_session.commit()

    def unexpected_client_factory(**kwargs):  # noqa: ANN003, ARG001
        raise AssertionError("RGW client must not be built for environment-managed endpoint keys")

    monkeypatch.setattr(
        "app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client",
        lambda _endpoint, **kwargs: unexpected_client_factory(**kwargs),
    )

    service = KeyRotationService(db_session)
    result = service.rotate_keys(
        KeyRotationRequest(
            endpoint_ids=[endpoint.id],
            key_types=[
                KeyRotationType.ENDPOINT_ADMIN,
                KeyRotationType.ENDPOINT_SUPERVISION,
                KeyRotationType.CEPH_ADMIN,
            ],
            deactivate_only=False,
        )
    )

    db_session.refresh(endpoint)
    assert result.summary.total == 3
    assert result.summary.rotated == 0
    assert result.summary.failed == 0
    assert result.summary.skipped == 3
    assert {item.key_type for item in result.results} == {
        KeyRotationType.ENDPOINT_ADMIN,
        KeyRotationType.ENDPOINT_SUPERVISION,
        KeyRotationType.CEPH_ADMIN,
    }
    assert all("managed by the deployment" in (item.message or "") or "External service" in (item.message or "") for item in result.results)
    assert endpoint.admin_access_key == "ADM-OLD"
    assert endpoint.admin_secret_key == "ADM-OLD-SEC"
    assert endpoint.service_identity("supervision").access_key == "SUP-OLD"
    assert endpoint.service_identity("supervision").secret_key == "SUP-OLD-SEC"


def test_deployment_managed_endpoint_mixed_rotation_still_rotates_accounts_and_s3_users(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-env-mixed")
    endpoint.is_editable = False
    account = S3Account(
        name="env-account",
        rgw_account_id="RGW00000000000000002",
        rgw_user_uid="RGW00000000000000002-admin",
        rgw_access_key="ENV-ACC-OLD",
        rgw_secret_key="ENV-ACC-OLD-SEC",
        storage_endpoint_id=endpoint.id,
    )
    s3_user = S3User(
        name="env-user",
        rgw_user_uid="env-user",
        rgw_access_key="ENV-USR-OLD",
        rgw_secret_key="ENV-USR-OLD-SEC",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(endpoint)
    db_session.add(account)
    db_session.add(s3_user)
    db_session.commit()

    registry = FakeRgwRegistry()
    registry.add_identity(uid="svc-admin", tenant=None, keys=[("ADM-OLD", "ADM-OLD-SEC")], admin=True)
    registry.add_identity(
        uid="RGW00000000000000002-admin",
        tenant=None,
        keys=[("ENV-ACC-OLD", "ENV-ACC-OLD-SEC")],
        account_id="RGW00000000000000002",
    )
    registry.add_identity(uid="env-user", tenant=None, keys=[("ENV-USR-OLD", "ENV-USR-OLD-SEC")])

    def fake_client_factory(access_key: Optional[str] = None, **kwargs):  # noqa: ANN003, ARG001
        if not access_key or access_key not in registry.access_index:
            raise RGWAdminError("unknown access key")
        return FakeRGWAdmin(registry)

    monkeypatch.setattr(
        "app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client",
        lambda _endpoint, **kwargs: fake_client_factory(access_key=_endpoint.admin_access_key, secret_key=_endpoint.admin_secret_key),
    )

    service = KeyRotationService(db_session)
    result = service.rotate_keys(
        KeyRotationRequest(
            endpoint_ids=[endpoint.id],
            key_types=[
                KeyRotationType.ENDPOINT_ADMIN,
                KeyRotationType.ACCOUNT,
                KeyRotationType.S3_USER,
            ],
            deactivate_only=False,
        )
    )

    db_session.refresh(endpoint)
    db_session.refresh(account)
    db_session.refresh(s3_user)
    assert result.summary.total == 3
    assert result.summary.rotated == 2
    assert result.summary.failed == 0
    assert result.summary.skipped == 1
    assert endpoint.admin_access_key == "ADM-OLD"
    assert endpoint.admin_secret_key == "ADM-OLD-SEC"
    assert account.rgw_access_key != "ENV-ACC-OLD"
    assert s3_user.rgw_access_key != "ENV-USR-OLD"
    assert "ENV-ACC-OLD" not in registry.access_index
    assert "ENV-USR-OLD" not in registry.access_index


def test_endpoint_identity_rotation_failure_returns_failed_result(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-endpoint-failure")

    class FailingRGWAdmin:
        def get_user_by_access_key(self, access_key: str, allow_not_found: bool = False):  # noqa: ARG002
            raise RGWAdminError("identity lookup failed")

    monkeypatch.setattr(
        "app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client",
        lambda _endpoint, **kwargs: FailingRGWAdmin(),
    )

    service = KeyRotationService(db_session)
    result = service.rotate_keys(
        KeyRotationRequest(
            endpoint_ids=[endpoint.id],
            key_types=[KeyRotationType.ENDPOINT_ADMIN],
            deactivate_only=False,
        )
    )

    db_session.refresh(endpoint)
    assert result.summary.total == 1
    assert result.summary.rotated == 0
    assert result.summary.failed == 1
    assert result.summary.skipped == 0
    assert result.results[0].status == "failed"
    assert endpoint.admin_access_key == "ADM-OLD"
    assert endpoint.admin_secret_key == "ADM-OLD-SEC"


def test_rotate_supervision_skips_external_identity(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-main-supervision-via-admin")
    registry = FakeRgwRegistry()
    registry.add_identity(uid="svc-admin", tenant=None, keys=[("ADM-OLD", "ADM-OLD-SEC")], admin=True)
    registry.add_identity(uid="svc-supervision", tenant=None, keys=[("SUP-OLD", "SUP-OLD-SEC")], admin=False)

    def fake_client_factory(access_key: Optional[str] = None, **kwargs):  # noqa: ANN003, ARG001
        if not access_key or access_key not in registry.access_index:
            raise RGWAdminError("unknown access key")
        return SupervisionRestrictedRGWAdmin(registry, access_key=access_key)

    monkeypatch.setattr(
        "app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client",
        lambda _endpoint, **kwargs: fake_client_factory(access_key=_endpoint.admin_access_key, secret_key=_endpoint.admin_secret_key),
    )

    service = KeyRotationService(db_session)
    result = service.rotate_keys(
        KeyRotationRequest(
            endpoint_ids=[endpoint.id],
            key_types=[KeyRotationType.ENDPOINT_SUPERVISION],
            deactivate_only=False,
        )
    )

    db_session.refresh(endpoint)
    assert result.summary.failed == 0
    assert result.summary.rotated == 0
    assert result.summary.skipped == 1
    assert endpoint.service_identity("supervision").access_key == "SUP-OLD"


def test_rotate_supervision_skips_without_admin_ops_key(db_session):
    endpoint = StorageEndpoint(
        name="ceph-main-no-admin-ops",
        endpoint_url="https://ceph-main-no-admin-ops.example.test",
        provider=StorageProvider.CEPH.value,
        admin_access_key=None,
        admin_secret_key=None,
        service_identities=[service_identity("supervision", "SUP-OLD", "SUP-OLD-SEC")],
        features=persisted_endpoint_features("features:\n  admin:\n    enabled: true\n"),
        is_default=True,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)

    service = KeyRotationService(db_session)
    result = service.rotate_keys(
        KeyRotationRequest(
            endpoint_ids=[endpoint.id],
            key_types=[KeyRotationType.ENDPOINT_SUPERVISION],
            deactivate_only=False,
        )
    )

    assert result.summary.total == 1
    assert result.summary.failed == 0
    assert result.summary.skipped == 1
    assert result.results[0].status == "skipped"
    assert "External service credentials" in (result.results[0].message or "")


@pytest.mark.parametrize("technical", [KeyRotationType.ENDPOINT_RUNTIME, KeyRotationType.ENDPOINT_SUPERVISION])
def test_disable_only_mixed_request_is_rejected_before_mutation(technical):
    from pydantic import ValidationError
    with pytest.raises(ValidationError, match="require delete mode"):
        KeyRotationRequest(endpoint_ids=[1], key_types=[KeyRotationType.ACCOUNT, technical], deactivate_only=True)
