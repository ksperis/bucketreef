# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from typing import Optional

import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.db import StorageEndpoint
from tests.storage_endpoint_features import persisted_endpoint_features


class FakeRGWAdmin:
    def get_user_by_access_key(self, access_key, **kwargs):
        return {"caps": "users=read,write;accounts=read,write"}

    def __init__(self):
        self.created_users: list[str] = []
        self.quota_calls: list[dict] = []
        self.quota_by_uid: dict[str, tuple[Optional[int], Optional[int]]] = {}

    def create_user(
        self,
        uid: str,
        display_name: Optional[str] = None,
        email: Optional[str] = None,
        tenant: Optional[str] = None,
        caps: Optional[str] = None,
    ):
        self.created_users.append(uid)
        return {"keys": [{"access_key": "AKIA", "secret_key": "SECRET"}]}

    def get_user(self, uid, tenant=None, allow_not_found=False):
        max_size_bytes, max_objects = self.get_user_quota(uid, tenant)
        return {
            "uid": uid,
            "tenant": tenant or "",
            "keys": [{"access_key": "AKIA", "secret_key": "SECRET"}],
            "user_quota": {
                "enabled": max_size_bytes is not None or max_objects is not None,
                "max_size": max_size_bytes,
                "max_objects": max_objects,
            },
        }

    def create_access_key(
        self,
        uid: str,
        tenant: Optional[str] = None,
        key_name: Optional[str] = None,
        account_id: Optional[str] = None,
    ):
        return {"keys": [{"access_key": "AKIA", "secret_key": "SECRET"}]}

    def extract_keys(self, data):
        return data.get("keys", [])

    def set_user_quota(
        self,
        uid: str,
        tenant: Optional[str] = None,
        max_size_bytes: Optional[int] = None,
        max_size_gb: Optional[int] = None,
        max_objects: Optional[int] = None,
        quota_type: str = "user",
        enabled: bool = True,
    ):
        max_size_value = None
        max_objects_value = None
        if enabled:
            if max_size_bytes is not None:
                max_size_value = int(max_size_bytes)
            elif max_size_gb is not None:
                max_size_value = int(max_size_gb * 1024 ** 3)
            if max_objects is not None:
                max_objects_value = int(max_objects)
        self.quota_by_uid[uid] = (max_size_value, max_objects_value)
        self.quota_calls.append(
            {
                "uid": uid,
                "max_size_bytes": max_size_value,
                "max_size_gb": max_size_gb,
                "max_objects": max_objects,
                "quota_type": quota_type,
                "enabled": enabled,
            }
        )
        return {"ok": True}

    def get_user_quota(self, uid: str, tenant: Optional[str] = None):
        return self.quota_by_uid.get(uid, (None, None))


def _seed_ceph_endpoint(db_session) -> StorageEndpoint:
    existing = db_session.scalar(sa.select(StorageEndpoint).where(StorageEndpoint.name == "ceph-test"))
    if existing:
        return existing
    endpoint = StorageEndpoint(
        name="ceph-test",
        endpoint_url="http://localhost:8000",
        provider="ceph",
        admin_access_key="AK",
        admin_secret_key="SK",
        features=persisted_endpoint_features("features:\n  admin:\n    enabled: true\n"),
        is_default=True,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def test_admin_s3_user_writes_require_an_explicit_endpoint(client: TestClient):
    create_response = client.post(
        "/api/admin/s3-users",
        json={"name": "missing-endpoint", "rgw_tenant": ""},
    )
    import_response = client.post("/api/admin/s3-users/import", json=[{"uid": "missing-endpoint"}])

    assert create_response.status_code == 422
    assert import_response.status_code == 422


def test_admin_s3_user_create_maps_missing_storage_endpoint_to_not_found(client: TestClient):
    response = client.post(
        "/api/admin/s3-users",
        json={"name": "missing-storage", "rgw_tenant": "", "storage_endpoint_id": 999},
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Storage endpoint not found."


def test_admin_create_s3_user_with_exact_quota_bytes(monkeypatch, client: TestClient, db_session):
    endpoint = _seed_ceph_endpoint(db_session)
    fake_rgw = FakeRGWAdmin()
    monkeypatch.setattr(
        "app.services.s3_user_rgw_context_service.get_endpoint_admin_rgw_client",
        lambda _endpoint: fake_rgw,
    )

    monkeypatch.setattr("app.services.rgw_endpoint_clients.get_endpoint_admin_rgw_client", lambda endpoint: fake_rgw)
    monkeypatch.setattr("app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client", lambda endpoint: fake_rgw)

    payload = {
        "name": "quota-user",
        "rgw_tenant": "",
        "email": "quota-user@example.com",
        "storage_endpoint_id": endpoint.id,
        "quota_max_size_bytes": 1024**4 + 1024,
        "quota_max_objects": 1000,
    }
    resp = client.post("/api/admin/s3-users", json=payload)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["quota_max_size_bytes"] == 1024**4 + 1024
    assert data["quota_max_objects"] == 1000
    assert fake_rgw.quota_calls == [
        {
            "uid": data["rgw_user_uid"],
            "max_size_bytes": 1024**4 + 1024,
            "max_size_gb": None,
            "max_objects": 1000,
            "quota_type": "user",
            "enabled": True,
        }
    ]


def test_admin_update_s3_user_quota(monkeypatch, client: TestClient, db_session):
    endpoint = _seed_ceph_endpoint(db_session)
    fake_rgw = FakeRGWAdmin()
    monkeypatch.setattr(
        "app.services.s3_user_rgw_context_service.get_endpoint_admin_rgw_client",
        lambda _endpoint: fake_rgw,
    )

    monkeypatch.setattr("app.services.rgw_endpoint_clients.get_endpoint_admin_rgw_client", lambda endpoint: fake_rgw)
    monkeypatch.setattr("app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client", lambda endpoint: fake_rgw)

    create = client.post(
        "/api/admin/s3-users",
        json={"name": "quota-update", "rgw_tenant": "", "storage_endpoint_id": endpoint.id},
    )
    assert create.status_code == 201, create.text
    created = create.json()

    resp = client.patch(
        f"/api/admin/s3-users/{created['id']}",
        json={"quota_max_size_bytes": 50 * 1024**3 + 1024, "quota_max_objects": 500},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["quota_max_size_bytes"] == 50 * 1024**3 + 1024
    assert data["quota_max_objects"] == 500
