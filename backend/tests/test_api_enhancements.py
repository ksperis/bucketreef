# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.db import S3Account
from app.main import app
from app.models.bucket import BucketCreate
from app.models.s3_account import S3Account as S3AccountSchema
from app.routers.admin import s3_accounts as admin_accounts_router
from app.routers.manager import bucket_config_core as manager_bucket_config_core
from app.routers.manager import buckets as manager_buckets_router
from app.services.s3_deletion import BucketNotEmptyError
from app.services.s3_execution_context import S3ExecutionContext


class _FakeAuditService:
    def record_action(self, **kwargs):  # noqa: ANN003
        return None


def test_admin_create_account_delegates_to_service(client: TestClient, monkeypatch, db_session):
    captured: dict[str, object] = {}
    constructed_with = []

    class FakeService:
        def __init__(self, db):
            constructed_with.append(db)

        def create_account_with_manager(self, payload):  # noqa: ANN001
            captured["name"] = payload.name
            captured["email"] = payload.email
            captured["quota_max_size_bytes"] = payload.quota_max_size_bytes
            captured["quota_max_objects"] = payload.quota_max_objects
            return S3AccountSchema(
                id=101,
                name=payload.name,
                description=None,
                email=payload.email,
                rgw_account_id="RGW00000000000000101",
                rgw_tenant="",
                organization_id=None,
                organization_name=None,
                quota_max_size_bytes=payload.quota_max_size_bytes,
                quota_max_objects=payload.quota_max_objects,
                max_buckets=None,
                max_users=None,
                max_roles=None,
                max_groups=None,
                used_bytes=None,
                used_objects=None,
                user_links=[],
                group_links=[],
                bucket_count=None,
                rgw_user_count=None,
                rgw_user_uids=None,
                rgw_topic_count=None,
                rgw_topics=None,
                storage_endpoint_id=1,
                storage_endpoint_name="Ceph",
                storage_endpoint_url="https://s3.example.test",
                storage_endpoint_is_default=True,
                storage_endpoint_capabilities={"account": True},
                allow_bucket_quota_management=None,
                allow_access_key_metadata=None,
                allow_access_key_expiration=None,
                allow_activity_history=None,
                allow_rgw_usage_metrics=None,
                allow_cost_estimation=None,
                allow_bucket_usage_stats=None,
                allow_bucket_usage_stats_collection=None,
                allow_multisite_endpoint_switching=None,
                allow_manager_browser_data_access_for_all_admins=None,
                tags=[],
            )

    monkeypatch.setattr(admin_accounts_router, "S3AccountsService", FakeService)
    app.dependency_overrides[admin_accounts_router.get_audit_service] = lambda: _FakeAuditService()

    response = client.post(
        "/api/admin/accounts",
        json={
            "name": "quota-acc",
            "rgw_tenant": "",
            "email": "quota@example.com",
            "quota_max_size_bytes": 500 * 1024**3 + 1024,
            "quota_max_objects": 1000000,
            "storage_endpoint_id": 1,
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "quota-acc"
    assert body["quota_max_size_bytes"] == 500 * 1024**3 + 1024
    assert body["quota_max_objects"] == 1000000
    assert body["storage_endpoint_id"] == 1
    assert body["storage_endpoint_name"] == "Ceph"
    assert body["storage_endpoint_is_default"] is True
    assert captured == {
        "name": "quota-acc",
        "email": "quota@example.com",
        "quota_max_size_bytes": 500 * 1024**3 + 1024,
        "quota_max_objects": 1000000,
    }
    assert constructed_with == [db_session]


@pytest.mark.parametrize("name", ["invalid:name", "invalid$name", "   "])
def test_admin_create_account_rejects_invalid_rgw_name_before_service(
    client: TestClient, name: str, monkeypatch
):
    constructed = False

    class FakeService:
        def __init__(self, db):
            nonlocal constructed
            constructed = True

        def create_account_with_manager(self, payload):  # noqa: ANN001
            raise AssertionError("service must not be called")

    monkeypatch.setattr(admin_accounts_router, "S3AccountsService", FakeService)

    response = client.post(
        "/api/admin/accounts",
        json={"name": name, "rgw_tenant": "", "storage_endpoint_id": 1},
    )

    assert response.status_code == 422
    assert constructed is False


def test_admin_account_response_model_rejects_obsolete_fields():
    with pytest.raises(ValidationError, match="root_user_email"):
        S3AccountSchema(
            id=101,
            name="strict-account",
            rgw_account_id="RGW-STRICT",
            rgw_tenant="",
            root_user_email="obsolete@example.test",
            storage_endpoint_id=1,
            storage_endpoint_name="Ceph",
            storage_endpoint_url="https://s3.example.test",
            storage_endpoint_is_default=True,
            storage_endpoint_capabilities={"account": True},
        )


def test_admin_account_mutations_require_a_canonical_endpoint(client: TestClient):
    create_response = client.post(
        "/api/admin/accounts",
        json={"name": "missing-endpoint", "rgw_tenant": ""},
    )
    import_response = client.post(
        "/api/admin/accounts/import",
        json=[{"rgw_account_id": "RGW00000000000000101"}],
    )
    invalid_import_id_response = client.post(
        "/api/admin/accounts/import",
        json=[{"rgw_account_id": "RGW123", "storage_endpoint_id": 1}],
    )
    update_response = client.patch(
        "/api/admin/accounts/1",
        json={"storage_endpoint_id": None},
    )
    removed_create_fields_response = client.post(
        "/api/admin/accounts",
        json={
            "name": "legacy-endpoint-fields",
            "rgw_tenant": "",
            "storage_endpoint_id": 1,
            "storage_endpoint_name": "removed",
            "storage_endpoint_url": "https://removed.example.test",
        },
    )

    assert create_response.status_code == 422
    assert import_response.status_code == 422
    assert invalid_import_id_response.status_code == 422
    assert "RGW followed by 17 digits" in invalid_import_id_response.text
    assert update_response.status_code == 422
    assert removed_create_fields_response.status_code == 422


def test_admin_account_create_maps_missing_storage_endpoint_to_not_found(client: TestClient):
    response = client.post(
        "/api/admin/accounts",
        json={"name": "missing-storage", "rgw_tenant": "", "storage_endpoint_id": 999},
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Storage endpoint not found."



def test_manager_create_bucket_passes_versioning_and_location(client: TestClient):
    captured: dict[str, object] = {}

    class FakeBucketService:
        def create_bucket(self, name, account, versioning=False, location_constraint=None):  # noqa: ANN001
            captured["name"] = name
            captured["account_id"] = account.id
            captured["versioning"] = versioning
            captured["location_constraint"] = location_constraint

    account = S3Account(
        name="acc",
        rgw_account_id="RGW00000000000000011",
        rgw_access_key="AK",
        rgw_secret_key="SK",
    )
    account.id = 11

    app.dependency_overrides[manager_buckets_router.get_s3_execution_context] = lambda: S3ExecutionContext.from_account(account)
    app.dependency_overrides[manager_buckets_router.BucketsService] = lambda: FakeBucketService()
    app.dependency_overrides[manager_buckets_router.get_audit_service] = lambda: _FakeAuditService()

    response = client.post(
        "/api/manager/buckets",
        json={
            "name": "demo-bucket",
            "versioning": True,
            "location_constraint": " eu-west-1 ",
        },
    )

    assert response.status_code == 201, response.text
    assert response.content == b""
    assert captured == {
        "name": "demo-bucket",
        "account_id": 11,
        "versioning": True,
        "location_constraint": "eu-west-1",
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "demo-bucket"},
        {"name": "demo-bucket", "versioning": None},
    ],
)
def test_manager_bucket_create_requires_explicit_versioning(payload):
    with pytest.raises(ValidationError) as caught:
        BucketCreate.model_validate(payload)

    assert caught.value.errors()[0]["loc"] == ("versioning",)


def test_manager_delete_bucket_returns_structured_not_empty_error(client: TestClient):
    class FakeBucketService:
        def delete_bucket(self, name, account, force=False):  # noqa: ANN001
            raise BucketNotEmptyError(f"Bucket '{name}' is not empty.")

    account = S3Account(
        name="acc",
        rgw_account_id="RGW00000000000000011",
        rgw_access_key="AK",
        rgw_secret_key="SK",
    )
    account.id = 11

    app.dependency_overrides[manager_buckets_router.get_s3_execution_context] = lambda: S3ExecutionContext.from_account(account)
    app.dependency_overrides[manager_buckets_router.BucketsService] = lambda: FakeBucketService()
    app.dependency_overrides[manager_buckets_router.get_audit_service] = lambda: _FakeAuditService()

    response = client.delete("/api/manager/buckets/demo-bucket")

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {
        "code": "bucket_not_empty",
        "message": "Bucket 'demo-bucket' is not empty. Empty it before deleting.",
    }


def test_manager_delete_bucket_returns_no_content(client: TestClient):
    class FakeBucketService:
        def delete_bucket(self, name, account, force=False):  # noqa: ANN001
            assert name == "demo-bucket"
            assert account.id == 11
            assert force is False

    account = S3Account(
        name="acc",
        rgw_account_id="RGW00000000000000011",
        rgw_access_key="AK",
        rgw_secret_key="SK",
    )
    account.id = 11

    app.dependency_overrides[manager_buckets_router.get_s3_execution_context] = lambda: S3ExecutionContext.from_account(account)
    app.dependency_overrides[manager_buckets_router.BucketsService] = lambda: FakeBucketService()
    app.dependency_overrides[manager_buckets_router.get_audit_service] = lambda: _FakeAuditService()

    response = client.delete("/api/manager/buckets/demo-bucket")

    assert response.status_code == 204, response.text
    assert response.content == b""


def test_manager_get_bucket_versioning_returns_status(client: TestClient):
    captured: dict[str, object] = {}

    class FakeBucketService:
        def get_bucket_versioning_status(self, name, account):  # noqa: ANN001
            captured["name"] = name
            captured["account_id"] = account.id
            return "Enabled"

    account = S3Account(
        name="acc",
        rgw_account_id="RGW00000000000000012",
        rgw_access_key="AK",
        rgw_secret_key="SK",
    )
    account.id = 12

    app.dependency_overrides[manager_buckets_router.get_s3_execution_context] = lambda: S3ExecutionContext.from_account(account)
    app.dependency_overrides[manager_bucket_config_core.BucketConfigurationService] = lambda: FakeBucketService()

    response = client.get("/api/manager/buckets/demo-bucket/versioning")

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "Enabled", "enabled": True}
    assert captured == {"name": "demo-bucket", "account_id": 12}


def test_admin_create_user_requires_email_format(client: TestClient):
    response = client.post("/api/admin/users", json={"email": "not-an-email", "password": "x"})
    assert response.status_code == 422
