# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from fastapi.testclient import TestClient

from app.routers.admin import key_rotation as key_rotation_router


def test_key_rotation_route_injects_request_database_session_and_actor(
    monkeypatch,
    client: TestClient,
    db_session,
):
    constructed_with = []

    class FakeKeyRotationService:
        def __init__(self, db, *, actor=None):
            constructed_with.append((db, actor))

        def rotate_keys(self, payload):
            assert payload.endpoint_ids == [7]
            raise ValueError("Invalid rotation request")

    monkeypatch.setattr(key_rotation_router, "KeyRotationService", FakeKeyRotationService)

    response = client.post(
        "/api/admin/key-rotation",
        json={"endpoint_ids": [7], "key_types": ["account"]},
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Invalid rotation request"
    assert len(constructed_with) == 1
    injected_db, actor = constructed_with[0]
    assert injected_db is db_session
    assert actor.id == 999
    assert actor.email == "admin@example.com"
