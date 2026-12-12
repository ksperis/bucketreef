# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from fastapi.testclient import TestClient

from app.models.s3_user import S3UserAccessKey


def test_admin_s3_user_key_listing_injects_request_database_session(monkeypatch, client: TestClient, db_session):
    constructed_with = []

    class FakeS3UserKeyManagementService:
        def __init__(self, db):
            constructed_with.append(db)

        def list_keys(self, user_id: int) -> list[S3UserAccessKey]:
            assert user_id == 42
            return [S3UserAccessKey(access_key_id="AK-TEST", status="enabled")]

    monkeypatch.setattr(
        "app.routers.admin.s3_users.S3UserKeyManagementService",
        FakeS3UserKeyManagementService,
    )

    response = client.get("/api/admin/s3-users/42/keys")

    assert response.status_code == 200, response.text
    keys = response.json()
    assert len(keys) == 1
    assert keys[0]["access_key_id"] == "AK-TEST"
    assert keys[0]["status"] == "enabled"
    assert constructed_with == [db_session]
