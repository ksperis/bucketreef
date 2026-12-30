# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations
import pytest
from sqlalchemy import select

from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.feature_policy_fixtures import enable_manager_features
from app.core.domain_errors import CompensationFailureError
from app.services.app_settings_service import enable_onboarding_features
from app.db import EndpointServiceIdentity, S3Account, S3AccountDeletion, StorageEndpoint, User, UserS3Account
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, StorageProvider, UserRole
from app.models.iam import IAMGroup, IAMRole, IAMUser
from app.models.s3_account import (
    AccountUserLinkInput,
    S3AccountListingRequest,
    S3AccountUpdate,
)
from app.services import s3_account_deletion_service as s3_account_deletion_service_module
from app.services.managed_resource_naming import (
    PORTAL_MANAGER_GROUP_NAME,
    PORTAL_MANAGER_GROUP_POLICY_NAME,
    PORTAL_USER_BUCKET_POLICY_NAME,
    PORTAL_USER_GROUP_NAME,
)
from app.services.rgw_admin import RGWAdminError
from app.services.rgw_iam import RGWIAMError
from app.services.rgw_account_root_service import RgwAccountRootService
from app.services.rgw_account_topics_resolver import RgwAccountTopicsResolver, normalize_account_key
from app.services.s3_account_iam_cleanup_service import S3AccountIamCleanupService
from app.services.s3_account_update_service import S3AccountUpdateService
from app.services.s3_accounts_service import S3AccountsService
from app.services.s3_account_query_service import S3AccountQueryService
from tests.storage_endpoint_features import persisted_endpoint_features


class _FakeRGWAdmin:
    def __init__(self):
        self.deleted_users: list[tuple[str, str | None]] = []
        self.deleted_accounts: list[str] = []
        self.topics_by_account: dict[str | None, list] = {}
        self.account_payload: dict = {"user_list": []}
        self.raise_topics: Exception | None = None
        self.raise_get_account: Exception | None = None
        self.get_account_calls = 0
        self.list_topics_calls: list[str | None] = []
        self.account_api_supported: bool | None = None
        self.unsupported_account_api = False
        self.last_account_id: str | None = None
        self.quota_calls: list[tuple[str, int | None, int | None, bool]] = []
        self.limit_calls: list[tuple[str, dict[str, int]]] = []
        self.permission_reads = 0

    def get_user_by_access_key(self, _key, **_kwargs):
        self.permission_reads += 1
        return {"caps": [{"type": "accounts", "perm": "*"}]}

    def set_account_quota(self, account_id, max_size_bytes, max_objects, enabled):
        self.quota_calls.append((account_id, max_size_bytes, max_objects, enabled))
        quota = self.account_payload["quota"]
        if max_size_bytes is not None:
            quota["max_size"] = max_size_bytes
        if max_objects is not None:
            quota["max_objects"] = max_objects
        quota["enabled"] = enabled
        return {}

    def update_account(self, account_id, **values):
        self.limit_calls.append((account_id, values))
        self.account_payload.update(values)
        return {}

    def list_topics(self, account_id: str | None = None):
        self.list_topics_calls.append(account_id)
        if self.raise_topics:
            raise self.raise_topics
        return self.topics_by_account.get(account_id)

    def get_account(
        self,
        account_id: str,
        allow_not_found: bool = False,
        allow_not_implemented: bool = False,
    ):
        self.get_account_calls += 1
        self.last_account_id = account_id
        if self.raise_get_account:
            raise self.raise_get_account
        if allow_not_implemented and self.unsupported_account_api:
            self.account_api_supported = False
            return None
        self.account_api_supported = True
        payload = dict(self.account_payload)
        payload.setdefault("id", account_id)
        return payload

    def get_account_quota(self, account_id: str):
        return None, None

    def delete_user(self, uid: str, tenant: str | None = None):
        self.deleted_users.append((uid, tenant))

    def get_user(self, uid: str, tenant: str | None = None, allow_not_found: bool = False):
        account_id = (
            self.account_payload.get("id")
            or self.account_payload.get("account_id")
            or self.last_account_id
        )
        return {
            "uid": uid,
            "tenant": tenant or "",
            "account_id": account_id,
            "account_root": True,
            "keys": [],
        }

    def delete_account(self, account_id: str):
        self.deleted_accounts.append(account_id)


def _seed_endpoint(
    db_session,
    *,
    name: str,
    provider: StorageProvider = StorageProvider.CEPH,
    is_default: bool = False,
    account_enabled: bool = True,
    admin_enabled: bool = True,
    iam_enabled: bool = False,
) -> StorageEndpoint:
    raw_features = "features: {}"
    if provider == StorageProvider.CEPH:
        raw_features = (
            "features:\n"
            f"  admin:\n    enabled: {'true' if admin_enabled else 'false'}\n"
            f"  account:\n    enabled: {'true' if account_enabled else 'false'}\n"
            f"  iam:\n    enabled: {'true' if iam_enabled else 'false'}\n"
        )
    endpoint = StorageEndpoint(
        name=name,
        endpoint_url=f"https://{name}.example.test",
        provider=provider.value,
        admin_access_key="AKIA-ADMIN",
        admin_secret_key="SECRET-ADMIN",
        features=persisted_endpoint_features(
            raw_features,
            provider=provider,
        ),
        is_default=is_default,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def _seed_account(
    db_session,
    endpoint_id: int | None,
    *,
    name: str = "acc",
    rgw_account_id: str = "RGW0001",
    rgw_tenant: str = "",
) -> S3Account:
    account = S3Account(
        name=name,
        rgw_account_id=rgw_account_id,
        rgw_tenant=rgw_tenant,
        rgw_access_key="AKIA-ROOT",
        rgw_secret_key="SECRET-ROOT",
        rgw_user_uid=f"{rgw_account_id.lower()}-admin",
        storage_endpoint_id=endpoint_id,
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def _service(db_session, fake_admin: _FakeRGWAdmin | None = None) -> tuple[S3AccountsService, _FakeRGWAdmin]:
    admin = fake_admin or _FakeRGWAdmin()
    return S3AccountsService(db_session), admin


def _update_service(db_session) -> S3AccountUpdateService:
    return S3AccountUpdateService(db_session)


def test_resolve_storage_endpoint_errors_and_success(db_session):
    service, _ = _service(db_session)
    ceph = _seed_endpoint(db_session, name="ceph-default", provider=StorageProvider.CEPH, is_default=True)
    other = _seed_endpoint(db_session, name="other-endpoint", provider=StorageProvider.OTHER, is_default=False)

    assert service.rgw_context.resolve_storage_endpoint(ceph.id, require_ceph=True).id == ceph.id

    with pytest.raises(ValueError, match="Storage endpoint not found"):
        service.rgw_context.resolve_storage_endpoint(9999)
    with pytest.raises(ValueError, match="not a Ceph endpoint"):
        service.rgw_context.resolve_storage_endpoint(other.id, require_ceph=True)


def test_account_identity_helpers(db_session):
    root_service = RgwAccountRootService()

    assert normalize_account_key("RGW1") == "rgw1"
    assert root_service.root_uid("RGW99") == "rgw99-admin"
    assert root_service.root_display_name("My account", "RGW99") == "My-account"
    assert root_service.root_display_name("  My\t account  ", "RGW99") == "My-account"
    assert root_service.root_display_name("account ****with``symbols", "RGW99") == "account-with-symbols"
    assert root_service.root_display_name("Équipe données", "RGW99") == "quipe-donn-es"
    assert root_service.root_display_name("😀", "RGW99") == "bucketreef-admin-user"


def test_account_topics_resolver_parses_caches_and_falls_back(db_session):
    service, admin = _service(db_session)
    resolver = service.account_topics

    admin.topics_by_account["RGW1"] = [
        {"name": "topic-a", "account_id": "RGW1"},
        {"TopicArn": "arn:aws:sns:region:RGW1:topic-b"},
        "RGW1:topic-c",
    ]
    assert resolver.resolve("RGW1", admin, 1) == (
        3,
        ["RGW1:topic-c", "arn:aws:sns:region:RGW1:topic-b", "topic-a"],
    )

    admin.raise_topics = RGWAdminError(
        "Topic API unavailable",
        status_code=405,
        error_code="MethodNotAllowed",
    )
    assert resolver.resolve("RGW405", admin, 1) == (0, [])
    assert resolver.resolve("RGW405", admin, 1) == (0, [])
    assert admin.list_topics_calls.count("RGW405") == 1

    admin.raise_topics = None
    admin.topics_by_account = {None: [{"TopicArn": "arn:aws:sns:region:RGW2:topic-z"}], "RGW2": None}
    assert resolver.resolve("RGW2", admin, 1) == (1, ["arn:aws:sns:region:RGW2:topic-z"])

    admin.topics_by_account = {None: [{"TopicArn": "arn:aws:sns:region:RGW2:topic-y"}], "RGW2": None}
    assert resolver.resolve("RGW2", admin, 2) == (1, ["arn:aws:sns:region:RGW2:topic-y"])


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        ({"name": "topic-a", "account_id": "RGW1"}, ("topic-a", "RGW1")),
        ({"Topic": "topic-b", "tenant": "tenant-a"}, ("topic-b", "tenant-a")),
        ({"topic_name": "topic-c", "account": "RGW3"}, ("topic-c", "RGW3")),
        ({"TopicArn": "arn:aws:sns:region:RGW4:topic-d"}, ("arn:aws:sns:region:RGW4:topic-d", "RGW4")),
        ({"topic_arn": "arn:aws:sns:region:RGW5:topic-e"}, ("arn:aws:sns:region:RGW5:topic-e", "RGW5")),
        ("RGW6:topic-f", ("RGW6:topic-f", "RGW6")),
        ("plain-topic", ("plain-topic", None)),
        (None, (None, None)),
    ],
)
def test_account_topic_entry_metadata_normalizes_supported_shapes(topic, expected):
    assert RgwAccountTopicsResolver._entry_metadata(topic) == expected


def test_account_topics_resolver_ignores_null_topic_entries(db_session):
    service, admin = _service(db_session)
    admin.topics_by_account["RGW1"] = [None, {"name": "topic-a", "account_id": "RGW1"}]

    assert service.account_topics.resolve("RGW1", admin, 1) == (1, ["topic-a"])


def test_account_rgw_users_paths(db_session):
    service, admin = _service(db_session)
    assert service.rgw_users.resolve(None, admin) == (None, None)
    assert service.rgw_users.resolve("RGW1", None) == (None, None)

    admin.raise_get_account = RGWAdminError("boom")
    assert service.rgw_users.resolve("RGW1", admin) == (None, None)

    admin.raise_get_account = None
    admin.account_payload = {"user_list": ["rgw1-admin", "alice", "bob", "alice"]}
    assert service.rgw_users.resolve("RGW1", admin) == (2, ["alice", "bob"])


def test_account_rgw_users_normalizes_nested_account_user_identities(db_session):
    service, admin = _service(db_session)
    admin.account_payload = {
        "account": {
            "tenant": "tenant-a",
            "user_list": [
                {"uid": "tenant-a$rgw1-admin"},
                {"uid": "alice", "tenant": "tenant-a"},
                {"user_id": "tenant-a$bob"},
                {"id": "legacy-id"},
            ],
        }
    }

    assert service.rgw_users.resolve("RGW1", admin, root_uid="rgw1-admin") == (
        2,
        ["tenant-a$alice", "tenant-a$bob"],
    )


def test_account_rgw_users_returns_unknown_for_conflicting_user_identity(db_session):
    service, admin = _service(db_session)
    admin.account_payload = {"user_list": [{"uid": "alice", "user_id": "bob"}]}

    assert service.rgw_users.resolve("RGW1", admin) == (None, None)


def test_account_rgw_users_returns_unknown_for_malformed_embedded_user_list(db_session):
    service, admin = _service(db_session)
    admin.account_payload = {"user_list": {"uid": "root"}}

    assert service.rgw_users.resolve("RGW1", admin) == (None, None)


def test_account_rgw_users_does_not_scan_endpoint_inventory(db_session):
    service, admin = _service(db_session)
    admin.account_payload = {"id": "RGW1", "tenant": ""}
    inventory_calls: list[bool] = []
    admin.list_user_ids = lambda: inventory_calls.append(True) or []  # type: ignore[attr-defined]

    assert service.rgw_users.resolve("RGW1", admin) == (None, None)
    assert inventory_calls == []


def test_account_rgw_users_skips_optional_lookup_when_accounts_api_is_unavailable(db_session):
    service, admin = _service(db_session)
    admin.unsupported_account_api = True

    assert service.rgw_users.resolve("RGW1", admin) == (None, None)
    assert admin.get_account_calls == 1


def test_account_rgw_users_skips_lookup_when_endpoint_capabilities_disable_accounts(db_session):
    service, admin = _service(db_session)

    assert service.rgw_users.resolve("RGW1", admin, endpoint_capabilities={"account": False}) == (None, None)
    assert admin.get_account_calls == 0


def test_update_account_user_links_missing_user(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-update", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="update-acc", rgw_account_id="RGW-U-1")
    user_existing = User(email="existing@example.test", hashed_password="x", role=UserRole.UI_ADMIN.value)
    db_session.add(user_existing)
    db_session.flush()
    db_session.add(
        UserS3Account(
            user_id=user_existing.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    db_session.commit()

    service = _update_service(db_session)
    monkeypatch.setattr(service.metrics, "get_quota_bytes", lambda *args, **kwargs: (None, None))

    with pytest.raises(ValueError, match="User not found"):
        service.update_account(
            account.id,
            S3AccountUpdate(
                user_links=[
                    AccountUserLinkInput(
                        user_id=99999,
                        manager_role=None,
                        portal_role=PortalAccountRole.PORTAL_USER.value,
                        allow_manager_browser_data_access=False,
                    )
                ],
            ),
        )

    assert (
        db_session.scalars(
            select(UserS3Account).where(
                UserS3Account.account_id == account.id,
                UserS3Account.user_id == user_existing.id,
            )
        )
        .one()
        .manager_role
        == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
    )


def test_update_account_adds_and_removes_links_with_quota_request(db_session, monkeypatch):
    enable_onboarding_features(db_session, ("portal_enabled",))
    endpoint = _seed_endpoint(db_session, name="ceph-update-ok", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="update-ok-acc", rgw_account_id="RGW-U-2")
    keep_user = User(email="keep@example.test", hashed_password="x", role=UserRole.UI_USER.value)
    add_user = User(email="add@example.test", hashed_password="x", role=UserRole.UI_NONE.value)
    remove_user = User(email="remove@example.test", hashed_password="x", role=UserRole.UI_USER.value)
    db_session.add_all([keep_user, add_user, remove_user])
    db_session.flush()
    db_session.add_all(
        [
            UserS3Account(
                user_id=keep_user.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
            UserS3Account(
                user_id=remove_user.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_USER.value,
            ),
        ]
    )
    db_session.commit()

    service = _update_service(db_session)

    admin = _FakeRGWAdmin()
    admin.account_payload = {
        "quota": {"enabled": True, "max_size": 12 * 1024**3 + 512 * 1024**2, "max_objects": 42},
        "max_buckets": 23,
    }
    monkeypatch.setattr(service.rgw_context, "admin_for_account", lambda *args, **kwargs: admin)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda *args, **kwargs: admin)
    monkeypatch.setattr(admin, "get_account_quota", lambda *args, **kwargs: pytest.fail("quota must use the account payload"))

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE users SET id =",
    ) as statements:
        updated = service.update_account(
            account.id,
            S3AccountUpdate(
                quota_max_size_bytes=1024**3,
                quota_max_objects=100,
                max_buckets=30,
                user_links=[
                    AccountUserLinkInput(
                        user_id=keep_user.id,
                        manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                        portal_role=None,
                        allow_manager_browser_data_access=False,
                    ),
                    AccountUserLinkInput(
                        user_id=add_user.id,
                        manager_role=None,
                        portal_role=PortalAccountRole.PORTAL_USER.value,
                        allow_manager_browser_data_access=False,
                    ),
                ],
            ),
        )
    assert len(statements) == 2
    assert updated.quota_max_size_bytes == 1024**3
    assert updated.quota_max_objects == 100
    assert updated.max_buckets == 30
    assert admin.limit_calls == [(account.rgw_account_id, {"max_buckets": 30})]
    assert admin.permission_reads == 1
    assert admin.get_account_calls == 2  # rollback snapshot and response metrics
    assert admin.quota_calls == [(account.rgw_account_id, 1024**3, 100, True)]
    assert sorted(link.user_id for link in updated.user_links) == sorted([keep_user.id, add_user.id])
    # Non-admin UI role should be normalized to UI_USER on assignment
    db_session.refresh(add_user)
    assert add_user.role == UserRole.UI_USER.value
    # Removed user link should be gone
    assert (
        db_session.scalar(
            select(UserS3Account).where(
                UserS3Account.account_id == account.id,
                UserS3Account.user_id == remove_user.id,
            )
        )
        is None
    )


def test_update_account_rejects_name_collision_in_final_scope(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-update-name-scope", is_default=True)
    account = _seed_account(
        db_session,
        endpoint.id,
        name="Before rename",
        rgw_account_id="RGW-U-SCOPE-1",
        rgw_tenant="team_a",
    )
    _seed_account(
        db_session,
        endpoint.id,
        name="Existing scoped name",
        rgw_account_id="RGW-U-SCOPE-2",
        rgw_tenant="team_a",
    )
    service = _update_service(db_session)

    with pytest.raises(ValueError, match="S3Account already exists"):
        service.update_account(
            account.id,
            S3AccountUpdate(name="Existing scoped name"),
        )

    db_session.refresh(account)
    assert account.name == "Before rename"


def test_update_account_rejects_endpoint_move_into_name_collision(db_session):
    first_endpoint = _seed_endpoint(db_session, name="ceph-update-scope-a", is_default=True)
    second_endpoint = _seed_endpoint(db_session, name="ceph-update-scope-b")
    account = _seed_account(
        db_session,
        first_endpoint.id,
        name="Shared move name",
        rgw_account_id="RGW-U-MOVE-1",
        rgw_tenant="team_a",
    )
    _seed_account(
        db_session,
        second_endpoint.id,
        name="Shared move name",
        rgw_account_id="RGW-U-MOVE-2",
        rgw_tenant="team_a",
    )
    service = _update_service(db_session)

    with pytest.raises(ValueError, match="S3Account already exists"):
        service.update_account(
            account.id,
            S3AccountUpdate(storage_endpoint_id=second_endpoint.id),
        )

    db_session.refresh(account)
    assert account.storage_endpoint_id == first_endpoint.id


def test_update_account_persists_privileged_bucket_quota_grant(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-target-grant", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="target-grant-acc", rgw_account_id="RGW-TARGET-GRANT")
    assert account.feature_overrides == {}

    service = _update_service(db_session)
    monkeypatch.setattr(service.metrics, "get_quota_bytes", lambda *args, **kwargs: (None, None))

    updated = service.update_account(
        account.id,
        S3AccountUpdate(feature_overrides={"bucket_quota_management": True}),
    )

    assert updated.feature_overrides == {"bucket_quota_management": True}
    db_session.refresh(account)
    assert account.feature_overrides == {"bucket_quota_management": True}


def test_update_account_persists_project_usage_feature_overrides(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-usage-overrides", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="usage-overrides", rgw_account_id="RGW-USAGE-OVERRIDES")
    service = _update_service(db_session)
    monkeypatch.setattr(service.metrics, "get_quota_bytes", lambda *args, **kwargs: (None, None))

    updated = service.update_account(
        account.id,
        S3AccountUpdate(
            feature_overrides={
                "rgw_usage_metrics": False,
                "bucket_usage_stats": True,
                "bucket_usage_stats_collection": True,
            },
        ),
    )

    assert updated.feature_overrides == {
        "rgw_usage_metrics": False,
        "bucket_usage_stats": True,
        "bucket_usage_stats_collection": True,
    }
    db_session.refresh(account)
    assert account.feature_overrides == updated.feature_overrides


def test_update_account_restores_remote_limit_when_combined_local_override_fails(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-limit-compensation", is_default=True)
    account = _seed_account(
        db_session,
        endpoint.id,
        name="limit-compensation",
        rgw_account_id="RGW-LIMIT-COMPENSATION",
    )

    admin = _FakeRGWAdmin()
    admin.account_payload = {"max_buckets": 7}
    service = _update_service(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda *_args, **_kwargs: admin)

    def fail_local_update(_account, payload: S3AccountUpdate, **_kwargs):
        assert payload.feature_overrides == {"bucket_usage_stats": True}
        raise RuntimeError("simulated local update failure")

    monkeypatch.setattr(service, "_persist_update", fail_local_update)

    with pytest.raises(RuntimeError, match="simulated local update failure"):
        service.update_account(
            account.id,
            S3AccountUpdate(
                feature_overrides={"bucket_usage_stats": True},
                max_buckets=12,
            ),
        )

    assert admin.limit_calls == [(account.rgw_account_id, {"max_buckets": 12}), (account.rgw_account_id, {"max_buckets": 7})]
    assert admin.account_payload["max_buckets"] == 7
    db_session.refresh(account)
    assert account.feature_overrides == {}


def test_update_account_restores_combined_remote_settings_when_local_commit_fails(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-quota-compensation", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="quota-compensation")
    admin = _FakeRGWAdmin()
    previous_quota = {"enabled": False, "max_size": 4096, "max_objects": -1}
    admin.account_payload = {"quota": previous_quota.copy(), "max_buckets": 7}
    monkeypatch.setattr(
        "app.services.rgw_endpoint_clients.get_endpoint_admin_rgw_client", lambda _endpoint: admin,
    )
    monkeypatch.setattr(
        "app.services.s3_account_rgw_context_service.get_endpoint_admin_rgw_client", lambda _endpoint: admin,
    )
    original_get = admin.get_account
    original_set = admin.set_account_quota
    original_update = admin.update_account
    operations = []

    def get_outside_transaction(*args, **kwargs):
        assert not db_session.in_transaction()
        operations.append("capture")
        return original_get(*args, **kwargs)

    def set_outside_transaction(*args, **kwargs):
        assert not db_session.in_transaction()
        operations.append("quota")
        return original_set(*args, **kwargs)

    def update_outside_transaction(*args, **kwargs):
        assert not db_session.in_transaction()
        operations.append("limits")
        return original_update(*args, **kwargs)

    monkeypatch.setattr(admin, "get_account", get_outside_transaction)
    monkeypatch.setattr(admin, "set_account_quota", set_outside_transaction)
    monkeypatch.setattr(admin, "update_account", update_outside_transaction)

    with fail_next_transaction_commit(db_session, when=lambda: bool(admin.quota_calls)):
        with pytest.raises(RuntimeError, match="commit failed"):
            S3AccountUpdateService(db_session).update_account(
                account.id,
                S3AccountUpdate(
                    description="uncommitted", quota_max_size_bytes=8192, quota_max_objects=100, max_buckets=12,
                ),
            )

    assert operations == ["capture", "limits", "quota", "quota", "limits"]
    assert admin.permission_reads == 1
    assert admin.limit_calls == [(account.rgw_account_id, {"max_buckets": 12}), (account.rgw_account_id, {"max_buckets": 7})]
    assert admin.account_payload["max_buckets"] == 7
    assert admin.quota_calls == [
        (account.rgw_account_id, 8192, 100, True),
        (account.rgw_account_id, 4096, -1, False),
    ]
    assert admin.account_payload["quota"] == previous_quota
    assert db_session.get(S3Account, account.id).description is None


def test_update_account_does_not_restore_quota_after_local_commit(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-quota-committed", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="quota-committed")
    admin = _FakeRGWAdmin()
    admin.account_payload = {"quota": {"enabled": True, "max_size": 4096, "max_objects": 20}}
    service = _update_service(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda *args, **kwargs: admin)

    def fail_post_commit(*_args, **_kwargs):
        raise RuntimeError("post-commit IAM sync failed")

    monkeypatch.setattr("app.services.s3_account_update_service.finish_portal_role_changes", fail_post_commit)
    with pytest.raises(RuntimeError, match="post-commit IAM sync failed"):
        service.update_account(account.id, S3AccountUpdate(description="committed", quota_max_objects=100))

    assert admin.quota_calls == [(account.rgw_account_id, None, 100, True)]
    assert admin.account_payload["quota"]["max_objects"] == 100
    db_session.refresh(account)
    assert account.description == "committed"


@pytest.mark.parametrize(("initial", "changes", "expected"), [
    ((True, 4096, 25), {"quota_max_size_bytes": None}, (True, -1, 25)),
    ((True, 4096, 25), {"quota_max_objects": None}, (True, 4096, -1)),
    ((True, 4096, 25), {"quota_max_objects": 50}, (True, 4096, 50)),
    ((True, -1, 25), {"quota_max_objects": None}, (False, -1, -1)),
    ((True, 4096, 25), {"quota_max_size_bytes": None, "quota_max_objects": None}, (False, -1, -1)),
    ((False, 4096, 25), {"quota_max_size_bytes": 0}, (True, 0, -1)),
    ((False, 4096, 25), {"quota_max_objects": None}, (False, 4096, -1)),
])
def test_update_account_quota_preserves_omitted_effective_limits(db_session, monkeypatch, initial, changes, expected):
    endpoint = _seed_endpoint(db_session, name="ceph-quota-patch", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="quota-patch")
    admin = _FakeRGWAdmin()
    fields = ("enabled", "max_size", "max_objects")
    admin.account_payload = {"quota": dict(zip(fields, initial))}
    service = _update_service(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda *args, **kwargs: admin)

    service.update_account(account.id, S3AccountUpdate(**changes))

    assert admin.account_payload["quota"] == dict(zip(fields, expected))


@pytest.mark.parametrize("restore_fails", [False, True])
def test_update_account_compensates_partial_quota_failure(db_session, monkeypatch, restore_fails):
    endpoint = _seed_endpoint(db_session, name="ceph-quota-partial", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="quota-partial")
    admin = _FakeRGWAdmin()
    previous_quota = {"enabled": True, "max_size": 0, "max_objects": -1}
    admin.account_payload = {"quota": previous_quota.copy()}
    service = _update_service(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda *args, **kwargs: admin)
    original_set = admin.set_account_quota

    def partial_failure(*args, **kwargs):
        if admin.quota_calls and restore_fails:
            raise RGWAdminError("restore failed")
        result = original_set(*args, **kwargs)
        if len(admin.quota_calls) == 1:
            raise RGWAdminError("response lost after mutation")
        return result

    monkeypatch.setattr(admin, "set_account_quota", partial_failure)
    expected_error = CompensationFailureError if restore_fails else ValueError
    with pytest.raises(expected_error):
        service.update_account(account.id, S3AccountUpdate(description="uncommitted", quota_max_objects=100))

    if not restore_fails:
        assert admin.quota_calls[-1] == (account.rgw_account_id, 0, -1, True)
        assert admin.account_payload["quota"] == previous_quota
    db_session.refresh(account)
    assert account.description is None


@pytest.mark.parametrize(("remote", "error"), [
    ({"max_buckets": 7, "quota": {"enabled": True, "max_objects": 10}}, "complete RGW account quota"),
    ({"quota": {"enabled": True, "max_size": 4096, "max_objects": 10}}, "max_buckets"),
])
def test_update_account_rejects_combined_settings_without_complete_snapshot(db_session, monkeypatch, remote, error):
    endpoint = _seed_endpoint(db_session, name="ceph-quota-incomplete", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="quota-incomplete")
    admin = _FakeRGWAdmin()
    admin.account_payload = remote
    service = _update_service(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda *args, **kwargs: admin)

    with pytest.raises(ValueError, match=error):
        service.update_account(account.id, S3AccountUpdate(quota_max_size_bytes=8192, max_buckets=12))

    assert not admin.quota_calls
    assert not admin.limit_calls
    assert admin.get_account_calls == 1


def test_update_account_rejects_quota_snapshot_with_conflicting_identity(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-quota-mismatch", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="quota-mismatch")
    admin = _FakeRGWAdmin()
    admin.account_payload = {
        "account_id": "RGW-OTHER-ACCOUNT",
        "quota": {"enabled": True, "max_size": 4096, "max_objects": 20},
    }
    service = _update_service(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda *args, **kwargs: admin)

    with pytest.raises(ValueError, match="identity does not match settings update"):
        service.update_account(account.id, S3AccountUpdate(quota_max_size_bytes=8192))

    assert not admin.quota_calls


def test_update_account_compensates_limits_on_source_and_quota_on_target_endpoint(db_session, monkeypatch):
    source = _seed_endpoint(db_session, name="ceph-quota-source", is_default=True)
    target = _seed_endpoint(db_session, name="ceph-quota-target")
    source_id, target_id = source.id, target.id
    account = _seed_account(db_session, source_id, name="quota-endpoint")
    source_admin, target_admin = _FakeRGWAdmin(), _FakeRGWAdmin()
    previous_quota = {"enabled": False, "max_size": 4096, "max_objects": -1}
    source_admin.account_payload = {"max_buckets": 7}
    target_admin.account_payload = {"quota": previous_quota.copy()}
    service = _update_service(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda endpoint: {
        source_id: source_admin, target_id: target_admin,
    }[endpoint.id])

    with fail_next_transaction_commit(db_session, when=lambda: bool(target_admin.quota_calls)):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.update_account(account.id, S3AccountUpdate(
                storage_endpoint_id=target_id, quota_max_size_bytes=8192, quota_max_objects=100, max_buckets=12,
            ))

    assert source_admin.get_account_calls == target_admin.get_account_calls == 1
    assert source_admin.permission_reads == target_admin.permission_reads == 1
    assert source_admin.limit_calls == [(account.rgw_account_id, {"max_buckets": 12}), (account.rgw_account_id, {"max_buckets": 7})]
    assert source_admin.account_payload["max_buckets"] == 7
    assert not target_admin.limit_calls
    assert not source_admin.quota_calls
    assert target_admin.quota_calls == [
        (account.rgw_account_id, 8192, 100, True),
        (account.rgw_account_id, 4096, -1, False),
    ]
    assert target_admin.account_payload["quota"] == previous_quota
    db_session.refresh(account)
    assert account.storage_endpoint_id == source_id


@pytest.mark.parametrize("changed_endpoint", ["source", "target", "same"])
def test_update_account_revalidates_all_remote_endpoints(db_session, monkeypatch, changed_endpoint):
    source_id = _seed_endpoint(db_session, name="settings-source", is_default=True).id
    target_id = source_id if changed_endpoint == "same" else _seed_endpoint(db_session, name="settings-target").id
    account = _seed_account(db_session, source_id, name="settings-account")
    account_id = account.id
    source_admin = _FakeRGWAdmin()
    target_admin = source_admin if changed_endpoint == "same" else _FakeRGWAdmin()
    previous_quota = {"enabled": False, "max_size": 4096, "max_objects": -1}
    source_admin.account_payload = {"max_buckets": 7}
    target_admin.account_payload["quota"] = previous_quota.copy()
    service = _update_service(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_endpoint", lambda endpoint: {
        source_id: source_admin, target_id: target_admin,
    }[endpoint.id])
    changed_id = source_id if changed_endpoint == "source" else target_id
    set_quota = target_admin.set_account_quota

    def write_quota(*args, **kwargs):
        assert not db_session.in_transaction()
        result = set_quota(*args, **kwargs)
        if len(target_admin.quota_calls) == 1:
            with type(db_session)(bind=db_session.get_bind()) as concurrent:
                row = concurrent.get(StorageEndpoint, changed_id)
                row.admin_secret_key = "ROTATED-ADMIN-SECRET"
                concurrent.commit()
        return result

    monkeypatch.setattr(target_admin, "set_account_quota", write_quota)
    with pytest.raises(ValueError, match="Storage endpoint configuration changed"):
        service.update_account(account_id, S3AccountUpdate(
            storage_endpoint_id=target_id, description="uncommitted", quota_max_objects=100, max_buckets=12,
        ))

    assert len(source_admin.limit_calls) == len(target_admin.quota_calls) == 2
    assert source_admin.account_payload["max_buckets"] == 7
    assert target_admin.account_payload["quota"] == previous_quota
    assert source_admin.permission_reads == target_admin.permission_reads == 1
    db_session.refresh(account)
    assert account.storage_endpoint_id == source_id
    assert account.description is None
    assert db_session.get(StorageEndpoint, changed_id).admin_secret_key == "ROTATED-ADMIN-SECRET"


def test_account_detail_reads_effective_rgw_limits(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-account-limits", is_default=True)
    account = _seed_account(
        db_session,
        endpoint.id,
        name="account-limits",
        rgw_account_id="RGW-ACCOUNT-LIMITS",
    )
    admin = _FakeRGWAdmin()
    admin.account_payload = {
        "user_list": [],
        "quota": {"enabled": True, "max_size": 12 * 1024**3 + 1024, "max_objects": 200},
        "max_buckets": 101,
        "max_users": 22,
        "max_roles": 33,
        "max_groups": 44,
    }
    service = S3AccountQueryService(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_account", lambda *args, **kwargs: admin)
    monkeypatch.setattr(service.account_topics, "resolve", lambda *args, **kwargs: (None, None))
    monkeypatch.setattr(admin, "get_account_quota", lambda *args, **kwargs: pytest.fail("quota must use the account payload"))

    result = service.get_account_detail(account.id)

    assert result.max_buckets == 101
    assert result.max_users == 22
    assert result.max_roles == 33
    assert result.max_groups == 44
    assert result.quota_max_size_bytes == 12 * 1024**3 + 1024
    assert result.quota_max_objects == 200
    assert (result.rgw_user_count, result.rgw_user_uids) == (0, [])
    assert admin.get_account_calls == 1


@pytest.fixture
def account_read_clients(db_session, monkeypatch):
    calls = []

    class ReadClient(_FakeRGWAdmin):
        def __init__(self, identity):
            super().__init__()
            self.identity = identity
            self.account_payload = {
                "user_list": ["member"],
                "quota": {"enabled": True, "max_size": 1024, "max_objects": 20},
                "max_buckets": 5,
                "max_users": 6,
                "max_roles": 7,
                "max_groups": 8,
            }

        def record(self, operation, *args):
            assert not db_session.in_transaction()
            calls.append((self.identity, operation, *args))

        def get_all_buckets(self, *, uid, with_stats, tenant=None):
            self.record("usage", uid, tenant, with_stats)
            return {"buckets": [{"name": "bucket", "usage": {"total_bytes": 64, "total_objects": 2}}]}

        def get_account_quota(self, account_id):
            self.record("quota", account_id)
            return 1024, 20

        def get_account(self, account_id, **kwargs):
            self.record("account", account_id)
            return super().get_account(account_id, **kwargs)

        def list_topics(self, account_id=None):
            self.record("topics", account_id)
            return ["notification"]

    def build_client(*, access_key, secret_key, endpoint, **kwargs):
        return ReadClient((endpoint, access_key))

    monkeypatch.setattr("app.services.rgw_endpoint_clients.get_rgw_admin_client", build_client)
    return calls


def _seed_account_read_endpoint(db_session, *, name, admin_enabled=True):
    endpoint = _seed_endpoint(db_session, name=name, admin_enabled=admin_enabled)
    db_session.add(EndpointServiceIdentity(
        endpoint_id=endpoint.id,
        kind="runtime",
        status="ready",
        access_key="RUNTIME-" + name,
        secret_key="RUNTIME-SECRET",
    ))
    db_session.commit()
    return endpoint.id


def test_account_list_reads_rgw_outside_transaction_across_endpoints(db_session, account_read_clients):
    first_endpoint = _seed_account_read_endpoint(db_session, name="first")
    second_endpoint = _seed_account_read_endpoint(db_session, name="second", admin_enabled=False)
    for endpoint_id, name, tenant in (
        (first_endpoint, "alpha", "tenant-a"),
        (first_endpoint, "beta", ""),
        (second_endpoint, "gamma", "tenant-c"),
    ):
        _seed_account(db_session, endpoint_id, name=name, rgw_account_id=f"RGW-{name}", rgw_tenant=tenant)

    service = S3AccountQueryService(db_session)
    result = service.list_accounts()
    assert not db_session.in_transaction()
    assert [item.name for item in result] == ["alpha", "beta", "gamma"]
    for item in result:
        assert (item.used_bytes, item.used_objects, item.bucket_count) == (64, 2, 1)
        assert item.max_buckets is None
    for item in result[:2]:
        assert (item.quota_max_size_bytes, item.quota_max_objects) == (1024, 20)
        assert item.rgw_user_uids == ["member"]
        assert item.rgw_topics == ["notification"]
    assert result[2].quota_max_objects is None
    assert result[2].rgw_user_uids is None
    assert result[2].rgw_topics is None

    assert account_read_clients == [
        (("https://first.example.test", "RUNTIME-first"), "usage", "rgw-alpha-admin", "tenant-a", True),
        (("https://first.example.test", "AKIA-ADMIN"), "account", "RGW-alpha"),
        (("https://first.example.test", "AKIA-ADMIN"), "topics", "RGW-alpha"),
        (("https://first.example.test", "RUNTIME-first"), "usage", "rgw-beta-admin", None, True),
        (("https://first.example.test", "AKIA-ADMIN"), "account", "RGW-beta"),
        (("https://first.example.test", "AKIA-ADMIN"), "topics", "RGW-beta"),
        (("https://second.example.test", "RUNTIME-second"), "usage", "rgw-gamma-admin", "tenant-c", True),
    ]

    account_read_clients.clear()
    paginated = service.list_accounts_page(S3AccountListingRequest(
        page=1, page_size=10, include_quota=True, include_rgw_details=False,
    ))
    assert not db_session.in_transaction()
    assert paginated.total == 3
    assert all(item.used_bytes is None and item.rgw_user_uids is None for item in paginated.items)
    assert account_read_clients == [
        (("https://first.example.test", "AKIA-ADMIN"), "quota", "RGW-alpha"),
        (("https://first.example.test", "AKIA-ADMIN"), "quota", "RGW-beta"),
    ]


@pytest.mark.parametrize("admin_enabled", [True, False])
def test_account_detail_and_update_read_rgw_outside_transaction(
    db_session, account_read_clients, admin_enabled,
):
    endpoint_id = _seed_account_read_endpoint(db_session, name="detail", admin_enabled=admin_enabled)
    account_id = _seed_account(db_session, endpoint_id, rgw_account_id="RGW-detail", rgw_tenant="tenant").id
    service = S3AccountQueryService(db_session)
    result = service.get_account_detail(account_id, include_usage=True)
    assert not db_session.in_transaction()
    assert (result.used_bytes, result.used_objects, result.bucket_count) == (64, 2, 1)
    assert (result.quota_max_size_bytes, result.quota_max_objects) == (1024, 20)
    runtime = ("https://detail.example.test", "RUNTIME-detail")
    admin = ("https://detail.example.test", "AKIA-ADMIN")
    expected = [(runtime, "usage", "rgw-detail-admin", "tenant", True)]
    if admin_enabled:
        assert (result.max_buckets, result.max_users, result.max_roles, result.max_groups) == (5, 6, 7, 8)
        assert result.rgw_user_uids == ["member"]
        assert result.rgw_topics == ["notification"]
        expected += [(admin, "account", "RGW-detail"), (admin, "topics", "RGW-detail")]
    else:
        assert result.max_buckets is None
        assert result.rgw_user_uids is None
        assert result.rgw_topics is None
        expected.append((runtime, "quota", "RGW-detail"))
    assert account_read_clients == expected

    account_read_clients.clear()
    updated = S3AccountUpdateService(db_session).update_account(
        account_id, S3AccountUpdate(description="new description"),
    )
    assert not db_session.in_transaction()
    assert updated.description == "new description"
    assert updated.quota_max_objects == 20
    assert updated.used_bytes is None
    assert updated.rgw_user_uids is None
    assert updated.rgw_topics is None
    assert updated.max_buckets == (5 if admin_enabled else None)
    assert account_read_clients == [
        (admin, "account", "RGW-detail") if admin_enabled else (runtime, "quota", "RGW-detail"),
    ]


@pytest.mark.parametrize("mode,expected_users", [
    ("missing", (0, [])),
    ("unsupported", (None, None)),
    ("error", (None, None)),
    ("no_user_list", (None, None)),
    ("malformed_user_list", (None, None)),
])
def test_shared_account_lookup_preserves_unavailable_and_empty_semantics(
    db_session, monkeypatch, mode, expected_users,
):
    endpoint = _seed_endpoint(db_session, name="shared-account-info")
    account_id = _seed_account(db_session, endpoint.id).id
    admin = _FakeRGWAdmin()
    calls = []

    def get_account(account_id, *, allow_not_found, allow_not_implemented):
        assert not db_session.in_transaction()
        assert allow_not_found and allow_not_implemented
        calls.append(account_id)
        if mode == "error":
            raise RGWAdminError("unavailable")
        admin.account_api_supported = mode != "unsupported"
        if mode in ("missing", "unsupported"):
            return None
        payload = {"quota": {"enabled": True, "max_size": 1024, "max_objects": 20}, "max_buckets": 5}
        if mode == "malformed_user_list":
            payload["user_list"] = {"uid": "member"}
        return payload

    monkeypatch.setattr(admin, "get_account", get_account)
    monkeypatch.setattr(admin, "get_account_quota", lambda *_: pytest.fail("duplicate quota lookup"))
    service = S3AccountQueryService(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_account", lambda *args, **kwargs: admin)
    monkeypatch.setattr(service.account_topics, "resolve", lambda *args, **kwargs: (1, ["topic"]))
    for read in (lambda: service.get_account_detail(account_id), lambda: service.list_accounts()[0]):
        calls.clear()
        result = read()
        assert not db_session.in_transaction()
        assert calls == [result.rgw_account_id]
        assert (result.rgw_user_count, result.rgw_user_uids) == expected_users
        assert result.rgw_topics == ["topic"]
        assert result.quota_max_objects == (20 if mode.endswith("user_list") else None)


def test_account_capability_disabled_preserves_quota_and_skips_user_details(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="account-disabled", account_enabled=False)
    account_id = _seed_account(db_session, endpoint.id).id
    admin = _FakeRGWAdmin()
    admin.account_payload = {"user_list": ["member"], "max_buckets": 5}
    monkeypatch.setattr(admin, "get_account_quota", lambda *_: (1024, 20))
    service = S3AccountQueryService(db_session)
    monkeypatch.setattr(service.rgw_context, "admin_for_account", lambda *args, **kwargs: admin)
    monkeypatch.setattr(service.account_topics, "resolve", lambda *args, **kwargs: (0, []))
    listed = service.list_accounts()[0]
    assert admin.get_account_calls == 0
    assert listed.quota_max_objects == 20 and listed.rgw_user_uids is None
    detail = service.get_account_detail(account_id)
    assert admin.get_account_calls == 1
    assert detail.max_buckets == 5 and detail.rgw_user_uids is None


@pytest.mark.parametrize("flushed", [True, False])
def test_account_query_rejects_pending_caller_changes(db_session, account_read_clients, flushed):
    endpoint_id = _seed_account_read_endpoint(db_session, name="dirty")
    account = _seed_account(db_session, endpoint_id)
    account_id = account.id
    account.description = "pending"
    if flushed:
        db_session.flush()

    service = S3AccountQueryService(db_session)
    with pytest.raises(RuntimeError, match="clean caller session"):
        service.get_account_detail(account_id)
    assert account.description == "pending"
    assert db_session.in_transaction()
    assert account_read_clients == []
    db_session.rollback()


def test_update_account_explicit_null_clears_email(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-clear-email", is_default=True)
    account = _seed_account(
        db_session,
        endpoint.id,
        name="clear-email-account",
        rgw_account_id="RGW-CLEAR-EMAIL",
    )
    account.email = "owner@example.test"
    db_session.commit()

    service = _update_service(db_session)
    monkeypatch.setattr(service.metrics, "get_quota_bytes", lambda *args, **kwargs: (None, None))

    updated = service.update_account(account.id, S3AccountUpdate(email=None))

    assert updated.email is None
    db_session.refresh(account)
    assert account.email is None


def test_delete_account_guardrails_and_success(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-delete", is_default=True)
    account = _seed_account(db_session, endpoint.id, name="delete-acc", rgw_account_id="RGW-DEL-1")
    service, admin = _service(db_session)

    monkeypatch.setattr(service.deletion.metrics, "get_usage", lambda *args, **kwargs: (0, 0, 1))
    monkeypatch.setattr(service.rgw_users, "resolve", lambda *args, **kwargs: (0, []))
    monkeypatch.setattr(service.account_topics, "resolve", lambda *args, **kwargs: (0, []))
    monkeypatch.setattr(service.rgw_context, "admin_for_account", lambda *args, **kwargs: admin)
    monkeypatch.setattr(service.deletion, "_delete_root_user", lambda *args, **kwargs: None)

    with pytest.raises(ValueError, match="still has attached resources"):
        service.delete_account(account.id, delete_rgw=True)

    monkeypatch.setattr(service.deletion.metrics, "get_usage", lambda *args, **kwargs: (0, 0, 0))
    monkeypatch.setattr(
        s3_account_deletion_service_module.s3_client,
        "list_buckets",
        lambda **_kwargs: [],
    )
    service.delete_account(account.id, delete_rgw=True)
    assert admin.deleted_accounts == ["RGW-DEL-1"]
    assert db_session.scalar(select(S3Account).where(S3Account.id == account.id)) is None


class _FakeAccountIAM:
    def __init__(
        self,
        *,
        users: list[IAMUser] | None = None,
        groups: list[IAMGroup] | None = None,
        roles: list[IAMRole] | None = None,
        group_members: dict[str, list[IAMUser]] | None = None,
        inline_policies: dict[str, list[str]] | None = None,
    ) -> None:
        self.users = users or []
        self.groups = groups or []
        self.roles = roles or []
        self.group_members = group_members or {}
        self.inline_policies = inline_policies or {}
        self.calls: list[tuple[str, ...]] = []

    def list_users(self):
        self.calls.append(("list_users",))
        return self.users

    def list_groups(self):
        self.calls.append(("list_groups",))
        return self.groups

    def list_roles(self):
        self.calls.append(("list_roles",))
        return self.roles

    def list_group_users(self, group_name: str):
        self.calls.append(("list_group_users", group_name))
        return self.group_members.get(group_name, [])

    def detach_group_policy(self, group_name: str, policy_arn: str):
        self.calls.append(("detach_group_policy", group_name, policy_arn))

    def list_group_inline_policies(self, group_name: str):
        self.calls.append(("list_group_inline_policies", group_name))
        return self.inline_policies.get(group_name, [])

    def delete_group_inline_policy(self, group_name: str, policy_name: str):
        self.calls.append(("delete_group_inline_policy", group_name, policy_name))

    def delete_group(self, group_name: str):
        self.calls.append(("delete_group", group_name))


class _RetryableAccountIAM(_FakeAccountIAM):
    def list_groups(self):
        self.calls.append(("list_groups",))
        return list(self.groups)

    def delete_group(self, group_name: str):
        super().delete_group(group_name)
        self.groups = [group for group in self.groups if group.name != group_name]


def _prepare_account_deletion_checks(service, admin, monkeypatch):
    monkeypatch.setattr(service.deletion.metrics, "get_usage", lambda *args, **kwargs: (0, 0, 0))
    monkeypatch.setattr(service.rgw_users, "resolve", lambda *args, **kwargs: (0, []))
    monkeypatch.setattr(service.account_topics, "resolve", lambda *args, **kwargs: (0, []))
    monkeypatch.setattr(service.rgw_context, "admin_for_account", lambda *args, **kwargs: admin)
    monkeypatch.setattr(
        s3_account_deletion_service_module.s3_client,
        "list_buckets",
        lambda **_kwargs: [],
    )


def test_account_iam_cleanup_only_wraps_expected_client_initialization_errors(
    db_session,
    monkeypatch,
):
    endpoint = _seed_endpoint(
        db_session,
        name="ceph-delete-iam-client-errors",
        is_default=True,
        iam_enabled=True,
    )
    account = _seed_account(
        db_session,
        endpoint.id,
        name="delete-iam-client-errors",
        rgw_account_id="RGW-DEL-IAM-CLIENT-ERRORS",
    )

    def unavailable_iam(*_args, **_kwargs):
        raise RGWIAMError("IAM endpoint unavailable")

    monkeypatch.setattr(
        "app.services.rgw_iam.RGWIAMService",
        unavailable_iam,
    )
    with pytest.raises(ValueError, match="Unable to initialize RGW IAM cleanup"):
        S3AccountIamCleanupService._iam_for_account(account)

    def internal_runtime_regression(*_args, **_kwargs):
        raise RuntimeError("unexpected IAM runtime regression")

    monkeypatch.setattr(
        "app.services.rgw_iam.RGWIAMService",
        internal_runtime_regression,
    )
    with pytest.raises(RuntimeError, match="unexpected IAM runtime regression"):
        S3AccountIamCleanupService._iam_for_account(account)

    def broken_iam(*_args, **_kwargs):
        raise TypeError("unexpected IAM client bug")

    monkeypatch.setattr(
        "app.services.rgw_iam.RGWIAMService",
        broken_iam,
    )
    with pytest.raises(TypeError, match="unexpected IAM client bug"):
        S3AccountIamCleanupService._iam_for_account(account)


def test_account_iam_cleanup_uses_configured_iam_endpoint_and_root_credentials(
    db_session, monkeypatch,
):
    endpoint = _seed_endpoint(db_session, name="cleanup-iam-endpoint", iam_enabled=True)
    endpoint.features = persisted_endpoint_features(
        "features:\n  iam:\n    enabled: true\n    endpoint: https://iam.example.test\n"
    )
    endpoint.region = "eu-west-1"
    endpoint.verify_tls = False
    account = _seed_account(db_session, endpoint.id)
    iam = object()
    calls = []

    def create_client(access_key, secret_key, *, endpoint, region, verify_tls):
        calls.append((access_key, secret_key, endpoint, region, verify_tls))
        return iam

    monkeypatch.setattr("app.services.rgw_iam.RGWIAMService", create_client)
    assert S3AccountIamCleanupService._iam_for_account(account) is iam
    assert calls == [("AKIA-ROOT", "SECRET-ROOT", "https://iam.example.test", "eu-west-1", False)]

    account.rgw_secret_key = None
    with pytest.raises(ValueError, match="account root credentials are missing"):
        S3AccountIamCleanupService._iam_for_account(account)
    assert len(calls) == 1


def test_delete_account_removes_empty_portal_groups_before_root_user(db_session, monkeypatch):
    endpoint = _seed_endpoint(
        db_session,
        name="ceph-delete-portal-groups",
        is_default=True,
        iam_enabled=True,
    )
    account = _seed_account(
        db_session,
        endpoint.id,
        name="delete-portal-groups",
        rgw_account_id="RGW-DEL-IAM-1",
    )
    service, admin = _service(db_session)
    iam = _FakeAccountIAM(
        groups=[
            IAMGroup(name=PORTAL_MANAGER_GROUP_NAME, policies=["arn:policy:manager"]),
            IAMGroup(name=PORTAL_USER_GROUP_NAME),
        ],
        inline_policies={
            PORTAL_MANAGER_GROUP_NAME: [PORTAL_MANAGER_GROUP_POLICY_NAME],
            PORTAL_USER_GROUP_NAME: [PORTAL_USER_BUCKET_POLICY_NAME],
        },
    )
    events: list[str] = []
    original_delete_group = iam.delete_group

    def record_group_delete(group_name: str):
        original_delete_group(group_name)
        events.append(f"group:{group_name}")

    iam.delete_group = record_group_delete  # type: ignore[method-assign]
    service.deletion.iam_cleanup = S3AccountIamCleanupService(
        db_session,
        iam_factory=lambda _account: iam,
    )
    monkeypatch.setattr(service.deletion, "_delete_root_user", lambda _account, _admin: events.append("root"))
    monkeypatch.setattr(admin, "delete_account", lambda _account_id: events.append("account"))
    _prepare_account_deletion_checks(service, admin, monkeypatch)

    service.delete_account(account.id, delete_rgw=True)

    assert ("detach_group_policy", PORTAL_MANAGER_GROUP_NAME, "arn:policy:manager") in iam.calls
    assert (
        "delete_group_inline_policy",
        PORTAL_MANAGER_GROUP_NAME,
        PORTAL_MANAGER_GROUP_POLICY_NAME,
    ) in iam.calls
    assert (
        "delete_group_inline_policy",
        PORTAL_USER_GROUP_NAME,
        PORTAL_USER_BUCKET_POLICY_NAME,
    ) in iam.calls
    assert events == [
        f"group:{PORTAL_MANAGER_GROUP_NAME}",
        f"group:{PORTAL_USER_GROUP_NAME}",
        "root",
        "account",
    ]


def test_delete_account_recovers_when_iam_checkpoint_commit_fails(
    db_session,
    monkeypatch,
):
    endpoint = _seed_endpoint(
        db_session,
        name="ceph-delete-iam-retry",
        is_default=True,
        iam_enabled=True,
    )
    account = _seed_account(
        db_session,
        endpoint.id,
        name="delete-iam-retry",
        rgw_account_id="RGW-DEL-IAM-RETRY",
    )
    service, admin = _service(db_session)
    iam = _RetryableAccountIAM(
        groups=[
            IAMGroup(name=PORTAL_MANAGER_GROUP_NAME),
            IAMGroup(name=PORTAL_USER_GROUP_NAME),
        ]
    )
    service.deletion.iam_cleanup = S3AccountIamCleanupService(
        db_session,
        iam_factory=lambda _account: iam,
    )
    _prepare_account_deletion_checks(service, admin, monkeypatch)
    with fail_next_transaction_commit(db_session, when=lambda: not iam.groups):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.delete_account(account.id, delete_rgw=True)

    db_session.expire_all()
    deletion = db_session.scalar(
        select(S3AccountDeletion).where(S3AccountDeletion.account_id == account.id)
    )
    assert deletion is not None
    assert deletion.iam_cleanup_completed is False
    assert iam.groups == []
    assert [call for call in iam.calls if call[0] == "delete_group"] == [
        ("delete_group", PORTAL_MANAGER_GROUP_NAME),
        ("delete_group", PORTAL_USER_GROUP_NAME),
    ]
    assert admin.deleted_users == []
    assert admin.deleted_accounts == []

    service.delete_account(account.id, delete_rgw=True)

    assert [call for call in iam.calls if call[0] == "delete_group"] == [
        ("delete_group", PORTAL_MANAGER_GROUP_NAME),
        ("delete_group", PORTAL_USER_GROUP_NAME),
    ]
    assert admin.deleted_users == [(account.rgw_user_uid, None)]
    assert admin.deleted_accounts == [account.rgw_account_id]
    assert db_session.get(S3Account, account.id) is None


def test_delete_account_uses_scoped_iam_when_account_user_list_is_missing(db_session, monkeypatch):
    endpoint = _seed_endpoint(
        db_session,
        name="ceph-delete-standard-account-info",
        is_default=True,
        iam_enabled=True,
    )
    account = _seed_account(
        db_session,
        endpoint.id,
        name="delete-standard-account-info",
        rgw_account_id="RGW-DEL-IAM-2",
    )
    service, admin = _service(db_session)
    admin.account_payload = {"id": account.rgw_account_id, "tenant": ""}
    admin.list_user_ids = lambda: pytest.fail("endpoint-wide inventory must not be loaded")  # type: ignore[attr-defined]
    monkeypatch.setattr(service.deletion.metrics, "get_usage", lambda *args, **kwargs: (0, 0, 0))
    monkeypatch.setattr(service.account_topics, "resolve", lambda *args, **kwargs: (0, []))
    monkeypatch.setattr(service.rgw_context, "admin_for_account", lambda *args, **kwargs: admin)
    monkeypatch.setattr(
        s3_account_deletion_service_module.s3_client,
        "list_buckets",
        lambda **_kwargs: [],
    )
    service.deletion.iam_cleanup = S3AccountIamCleanupService(
        db_session,
        iam_factory=lambda _account: _FakeAccountIAM(),
    )
    monkeypatch.setattr(service.deletion, "_delete_root_user", lambda _account, _admin: None)

    service.delete_account(account.id, delete_rgw=True)

    assert admin.deleted_accounts == [account.rgw_account_id]
    assert db_session.scalar(select(S3Account).where(S3Account.id == account.id)) is None


@pytest.mark.parametrize(
    ("iam", "expected_fragment"),
    [
        (
            _FakeAccountIAM(groups=[IAMGroup(name="custom-group")]),
            "groups=1",
        ),
        (
            _FakeAccountIAM(roles=[IAMRole(name="custom-role")]),
            "roles=1",
        ),
        (
            _FakeAccountIAM(
                groups=[IAMGroup(name=PORTAL_USER_GROUP_NAME)],
                group_members={PORTAL_USER_GROUP_NAME: [IAMUser(name="member")]},
            ),
            "groups_with_members=1",
        ),
    ],
    ids=("unexpected-group", "role", "portal-group-member"),
)
def test_delete_account_preserves_root_when_iam_resources_remain(
    db_session,
    monkeypatch,
    iam,
    expected_fragment,
):
    endpoint = _seed_endpoint(
        db_session,
        name="ceph-delete-iam-guard",
        is_default=True,
        iam_enabled=True,
    )
    account = _seed_account(
        db_session,
        endpoint.id,
        name="delete-iam-guard",
        rgw_account_id="RGW-DEL-IAM-GUARD",
    )
    service, admin = _service(db_session)
    _prepare_account_deletion_checks(service, admin, monkeypatch)
    service.deletion.iam_cleanup = S3AccountIamCleanupService(
        db_session,
        iam_factory=lambda _account: iam,
    )

    with pytest.raises(ValueError, match=expected_fragment):
        service.delete_account(account.id, delete_rgw=True)

    assert admin.deleted_users == []
    assert admin.deleted_accounts == []
    assert db_session.scalars(select(S3Account).where(S3Account.id == account.id)).one()


def test_delete_root_user_success_and_failure(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="ceph-root-delete", is_default=True)
    service, admin = _service(db_session)

    account = _seed_account(db_session, endpoint.id, name="delete-root", rgw_account_id="RGW-ROOT-1")
    account.rgw_tenant = ""
    admin.get_user = lambda uid, **kwargs: {"uid": uid, "account_id": account.rgw_account_id, "account_root": True}
    service.deletion._delete_root_user(account, admin)
    assert admin.deleted_users == [("rgw-root-1-admin", None)]

    def _failing_delete(uid: str, tenant: str | None = None):
        raise RGWAdminError("cannot delete")

    admin.delete_user = _failing_delete  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="Unable to delete RGW root user"):
        service.deletion._delete_root_user(account, admin)


def test_list_accounts_and_paginated_are_sorted_case_insensitive(db_session):
    endpoint = _seed_endpoint(db_session, name="ceph-sorting", is_default=True)
    _seed_account(db_session, endpoint.id, name="Zulu", rgw_account_id="RGW-SORT-01")
    _seed_account(db_session, endpoint.id, name="alpha", rgw_account_id="RGW-SORT-02")
    _seed_account(db_session, endpoint.id, name="Beta", rgw_account_id="RGW-SORT-03")
    _seed_account(db_session, endpoint.id, name="same", rgw_account_id="RGW-SORT-04")
    _seed_account(db_session, endpoint.id, name="Same", rgw_account_id="RGW-SORT-05")

    service = S3AccountQueryService(db_session)
    listed = service.list_accounts(
        include_usage_stats=False,
        include_quota=False,
        include_rgw_details=False,
    )
    paginated = service.list_accounts_page(
        S3AccountListingRequest(
            page=1,
            page_size=10,
            sort_by="name",
            sort_dir="asc",
            include_quota=False,
            include_rgw_details=False,
        )
    )

    assert [entry.name for entry in listed] == ["alpha", "Beta", "Same", "same", "Zulu"]
    assert [entry.name for entry in paginated.items] == ["alpha", "Beta", "Same", "same", "Zulu"]



@pytest.fixture(autouse=True)
def _available_manager_features(db_session):
    enable_manager_features(db_session)
