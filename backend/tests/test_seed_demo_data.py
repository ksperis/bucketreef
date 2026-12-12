from types import SimpleNamespace

import pytest

from app.db import S3Account
from app.scripts import seed_demo_data as seed
from app.services.rgw_iam import RGWIAMError


def _plan_defaults(**overrides):
    defaults = {
        "min_buckets": 2,
        "max_buckets": 4,
        "min_objects": 3,
        "max_objects": 6,
        "users_per_account": 2,
        "password": "ChangeMe123!",
        "quota_gb": None,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_configured_demo_plan_uses_only_canonical_bucket_and_user_fields(monkeypatch):
    monkeypatch.setattr(seed, "random_full_name", lambda: "Generated User")
    monkeypatch.setattr(seed.random, "randint", lambda _minimum, _maximum: 5)

    plans = seed.plans_from_config(
        {
            "accounts": [
                {
                    "name": "Demo",
                    "buckets": [
                        {"name": "empty", "object_count": 0, "objects": 99},
                        {"name": "fallback", "objects": 77},
                    ],
                    "users": [
                        {"full_name": "Canonical User", "name": "Legacy User"},
                        {"name": "Legacy Only"},
                    ],
                }
            ]
        },
        _plan_defaults(),
        set(),
    )

    assert [(bucket.name, bucket.object_count) for bucket in plans[0].buckets] == [
        ("empty", 0),
        ("fallback", 5),
    ]
    assert [user.full_name for user in plans[0].users] == [
        "Canonical User",
        "Generated User",
    ]


def test_configured_demo_plan_preserves_explicit_zero_bucket_count():
    plans = seed.plans_from_config(
        {"accounts": [{"name": "Demo", "bucket_count": 0}]},
        _plan_defaults(),
        set(),
    )

    assert plans[0].buckets == []


def test_seed_iam_client_reuses_cached_access_key(monkeypatch):
    account = SimpleNamespace(name="Demo")
    key = seed.IAMAccessKey(access_key_id="IAM-AK", secret_access_key="IAM-SK")
    provisioned_users: list[str] = []
    client_calls: list[tuple[str, str, str]] = []

    def provision_key(_account, user_name):  # noqa: ANN001
        provisioned_users.append(user_name)
        return key

    def build_client(access_key, secret_key, *, endpoint):  # noqa: ANN001
        client_calls.append((access_key, secret_key, endpoint))
        return object()

    monkeypatch.setattr(seed, "ensure_iam_user_with_key", provision_key)
    monkeypatch.setattr(seed.s3_client, "get_s3_client", build_client)

    cache = {}
    first_key, first_client = seed._seed_iam_client(account, "https://s3.example.test", cache, "demo-svc")
    second_key, second_client = seed._seed_iam_client(account, "https://s3.example.test", cache, "demo-svc")

    assert first_key is key
    assert second_key is key
    assert first_client is not None
    assert second_client is not None
    assert provisioned_users == ["demo-svc"]
    assert client_calls == [
        ("IAM-AK", "IAM-SK", "https://s3.example.test"),
        ("IAM-AK", "IAM-SK", "https://s3.example.test"),
    ]


def test_ensure_iam_user_reuses_key_after_expected_create_failure(monkeypatch):
    key = seed.IAMAccessKey(access_key_id="IAM-AK", secret_access_key="IAM-SK")
    account = SimpleNamespace(
        name="Demo",
        effective_rgw_credentials=lambda: ("ROOT-AK", "ROOT-SK"),
    )

    class _IamService:
        def create_user(self, _username, *, create_key):  # noqa: ANN001
            assert create_key is True
            raise RGWIAMError("EntityAlreadyExists")

        def list_access_keys(self, _username):  # noqa: ANN001
            return [key]

        def create_access_key(self, _username):  # noqa: ANN001
            raise AssertionError("existing key should be reused")

        def attach_user_policy(self, _username, _policy):  # noqa: ANN001
            return None

    monkeypatch.setattr(seed, "resolve_s3_endpoint", lambda _account: "https://s3.example.test")
    monkeypatch.setattr(seed, "RGWIAMService", lambda *_args, **_kwargs: _IamService())

    assert seed.ensure_iam_user_with_key(account, "demo-user") is key


def test_ensure_iam_user_does_not_mask_unexpected_runtime_errors(monkeypatch):
    account = SimpleNamespace(
        name="Demo",
        effective_rgw_credentials=lambda: ("ROOT-AK", "ROOT-SK"),
    )

    class _IamService:
        def create_user(self, _username, *, create_key):  # noqa: ANN001
            assert create_key is True
            raise RuntimeError("unexpected IAM regression")

    monkeypatch.setattr(seed, "resolve_s3_endpoint", lambda _account: "https://s3.example.test")
    monkeypatch.setattr(seed, "RGWIAMService", lambda *_args, **_kwargs: _IamService())

    with pytest.raises(RuntimeError, match="unexpected IAM regression"):
        seed.ensure_iam_user_with_key(account, "demo-user")


def test_ensure_account_updates_existing_quota_through_provisioning_dependency():
    account = SimpleNamespace(id=7, name="Demo")
    quota_updates: list[tuple[object, int, None]] = []

    class _Db:
        def scalar(self, _query):  # noqa: ANN001
            return account

    class _Quota:
        def update(self, account_arg, max_size_bytes, max_objects):  # noqa: ANN001
            quota_updates.append((account_arg, max_size_bytes, max_objects))

    provisioning = SimpleNamespace(
        db=_Db(),
        quota=_Quota(),
        create_account_with_manager=lambda _payload: (_ for _ in ()).throw(
            AssertionError("existing account should not be reprovisioned")
        ),
    )

    resolved = seed.ensure_account(
        provisioning,
        "Demo",
        "demo@example.com",
        12,
        storage_endpoint_id=3,
    )

    assert resolved is account
    assert quota_updates == [(account, 12 * 1024**3, None)]


def test_ensure_account_returns_provisioned_account_directly():
    account = SimpleNamespace(id=7, name="Demo")
    created_payloads = []

    class _Db:
        def scalar(self, _query):  # noqa: ANN001
            return None

    def create_account(payload):  # noqa: ANN001
        created_payloads.append(payload)
        return SimpleNamespace(account=account)

    provisioning = SimpleNamespace(
        db=_Db(),
        quota=object(),
        create_account_with_manager=create_account,
    )

    resolved = seed.ensure_account(
        provisioning,
        "Demo",
        "demo@example.com",
        None,
        storage_endpoint_id=3,
    )

    assert resolved is account
    assert len(created_payloads) == 1
    assert created_payloads[0].name == "Demo"
    assert created_payloads[0].storage_endpoint_id == 3


def test_create_account_data_falls_back_to_account_client_when_iam_provisioning_fails(monkeypatch):
    account = S3Account(
        id=7,
        name="Demo",
        rgw_account_id="rgw-demo",
        rgw_user_uid="demo-root",
        rgw_tenant="",
        rgw_access_key="ROOT-AK",
        rgw_secret_key="ROOT-SK",
        email="demo@example.com",
        storage_endpoint_id=None,
        storage_endpoint=None,
    )
    bucket_creates: list[tuple[str, int]] = []
    object_puts: list[dict] = []
    user_links: list[tuple[int, int, str, None]] = []

    class _BucketsService:
        def create_bucket(self, bucket_name, account_arg):  # noqa: ANN001
            bucket_creates.append((bucket_name, account_arg.id))

    class _ObjectClient:
        def put_object(self, **kwargs):  # noqa: ANN003
            object_puts.append(kwargs)

    class _UserProvisioningService:
        def create_user(self, payload):  # noqa: ANN001
            assert payload.email == "admin@example.com"
            return SimpleNamespace(id=11)

    class _UserAssociationsService:
        def assign_account(self, user_id, account_id, *, manager_role, portal_role):  # noqa: ANN001
            user_links.append((user_id, account_id, manager_role, portal_role))

    class _UserQueryService:
        def get_by_email(self, _email):  # noqa: ANN001
            return None

    def fail_iam_provisioning(*_args, **_kwargs):
        raise RuntimeError("IAM unavailable")

    monkeypatch.setattr(seed, "ensure_account", lambda *_args, **_kwargs: account)
    monkeypatch.setattr(seed, "resolve_s3_endpoint", lambda _account: "https://s3.example.test")
    monkeypatch.setattr(seed, "ensure_iam_user_with_key", fail_iam_provisioning)
    monkeypatch.setattr(seed, "generate_object_key", lambda _bucket, _idx: ("sample.txt", "text/plain"))
    monkeypatch.setattr(seed, "build_object_body", lambda _bucket, _key: b"demo")
    monkeypatch.setattr(
        seed,
        "s3_execution_request_kwargs",
        lambda *_args, **_kwargs: {"access_key": "ROOT-AK", "secret_key": "ROOT-SK"},
    )
    monkeypatch.setattr(seed.s3_client, "get_s3_client", lambda *args, **kwargs: _ObjectClient())

    seed.create_account_data(
        object(),
        _BucketsService(),
        _UserProvisioningService(),
        _UserAssociationsService(),
        _UserQueryService(),
        seed.AccountPlan(
            name="Demo",
            email="demo@example.com",
            quota_gb=None,
            buckets=[seed.BucketPlan(name="demo-bucket", object_count=1)],
            users=[
                seed.UserPlan(
                    email="admin@example.com",
                    full_name="Demo Admin",
                    password="ChangeMe123!",
                )
            ],
        ),
        storage_endpoint_id=3,
    )

    assert bucket_creates == [("demo-bucket", 7)]
    assert object_puts == [
        {
            "Bucket": "demo-bucket",
            "Key": "sample.txt",
            "Body": b"demo",
            "ContentType": "text/plain",
        }
    ]
    assert user_links == [
        (
            11,
            7,
            seed.ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            None,
        )
    ]
