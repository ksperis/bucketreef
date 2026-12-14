# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest
from fastapi import status
from pydantic import ValidationError

from app.main import app
from app.models.managed_private_access import (
    ManagedIAMPrivateAccessRequest,
    ManagedRGWUserPrivateAccessRequest,
)
from app.routers.manager.private_access import _translate_error
from app.services.managed_private_access_errors import ManagedPrivateAccessNotFound


@pytest.mark.parametrize(
    "forbidden_field,value",
    [
        ("access_key_id", "AK"),
        ("secret_access_key", "SECRET"),
        ("iam_username", "chosen-name"),
        ("endpoint_url", "https://other.example.test"),
        ("storage_endpoint_id", 42),
        ("region", "us-east-1"),
        ("provider_hint", "ceph"),
        ("force_path_style", True),
        ("verify_tls", False),
        ("user_id", 9),
        ("source_context_id", 11),
        ("access_browser", True),
        ("access_manager", True),
    ],
)
def test_iam_payload_forbids_server_derived_fields(forbidden_field, value):
    payload = {
        "connection_name": "private",
        "groups": [],
        "managed_policies": [],
        "inline_policies": [],
        forbidden_field: value,
    }
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ManagedIAMPrivateAccessRequest.model_validate(payload)


@pytest.mark.parametrize("flag", ["access_browser", "access_manager"])
def test_native_rgw_payload_cannot_select_connection_access_flags(flag):
    assert ManagedRGWUserPrivateAccessRequest(connection_name="private").connection_name == "private"
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ManagedRGWUserPrivateAccessRequest.model_validate({"connection_name": "private", flag: True})


def test_openapi_removes_manager_provisioning_and_self_service_but_preserves_cleanup():
    paths = app.openapi()["paths"]
    assert "/api/manager/private-access/iam" not in paths
    assert "/api/manager/private-access/rgw-user" not in paths
    assert "/api/manager/private-access/provisionings/{provisioning_id}/retry-cleanup" in paths
    assert "/api/manager/private-access/{connection_id}/retry-cleanup" in paths
    assert "/api/connections/managed-access" in paths
    assert "get" in paths["/api/connections/managed-access"]
    assert not any(path.endswith("/self-service") for path in paths)
    assert "delete" in paths["/api/admin/access-audit/managed-access/{user_id}/{provisioning_id}"]


def test_missing_cleanup_error_maps_to_not_found():
    translated = _translate_error(ManagedPrivateAccessNotFound("Managed cleanup not found"))

    assert translated.status_code == status.HTTP_404_NOT_FOUND
    assert translated.detail == "Managed cleanup not found"
