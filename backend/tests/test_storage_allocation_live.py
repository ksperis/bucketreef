# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Opt-in qualification against a disposable, loopback-only Ceph RGW lab."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import ClientError

from app.db import (
    Organization, S3Account, S3User, StorageAllocation, StorageAllocationOperation, StorageEndpoint,
    User, UserOrganizationAdminGrant,
)
from app.main import app
from app.models.s3_account import S3AccountCreate
from app.models.s3_user import S3UserCreate
from app.routers.dependencies import get_current_ui_admin
from app.services.app_settings_service import load_app_settings_for_db, save_app_settings_for_db
from app.services.rgw_endpoint_clients import get_endpoint_admin_rgw_client
from app.services.sns_client import get_sns_client
from app.services.storage_allocation_deletion_service import StorageAllocationDeletionService
from app.services.storage_allocation_ledger import allocation_budget
from app.services.storage_allocation_provisioning_service import StorageAllocationProvisioningService
from app.services.storage_allocation_quota_service import StorageAllocationQuotaService
from app.services.storage_allocation_reconciliation_service import StorageAllocationReconciliationService
from tests.auth_test_utils import authenticate_ui_client, trusted_origin_headers
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture
def live_allocation(db_session):
    endpoint_url = os.environ.get("BUCKETREEF_ALLOCATION_TEST_RGW_URL")
    key_file = os.environ.get("BUCKETREEF_ALLOCATION_TEST_RGW_ADMIN_JSON")
    if not endpoint_url or not key_file:
        pytest.skip("Set the URL and credential file for a disposable Ceph RGW lab")
    if urlsplit(endpoint_url).hostname not in ("127.0.0.1", "::1"):
        pytest.fail("The allocation qualification tests require a loopback-only lab")
    key = json.loads(Path(key_file).read_text())["keys"][0]
    endpoint = StorageEndpoint(
        name="Ceph lab", endpoint_url=endpoint_url, region="us-east-1", force_path_style=True, provider="ceph",
        admin_access_key=key["access_key"], admin_secret_key=key["secret_key"],
        features=persisted_endpoint_features(
            '{"features":{"admin":{"enabled":true},"account":{"enabled":true},"iam":{"enabled":true}}}',
        ),
    )
    admin = get_endpoint_admin_rgw_client(endpoint)
    endpoint.zone_id = admin.get_zone_configuration()["id"]
    org = Organization(name="Lab organization")
    actor = User(email="lab-operator@example.test", role="ui_admin")
    db_session.add_all([endpoint, org, actor])
    db_session.flush()
    allocation = StorageAllocation(
        organization_id=org.id, storage_endpoint_id=endpoint.id, capacity_bytes=200 * 1024**4,
        scope_kind="zone", scope_key=endpoint.zone_id,
    )
    db_session.add(allocation)
    db_session.commit()
    settings = load_app_settings_for_db(db_session)
    settings.general.organizations_enabled = True
    save_app_settings_for_db(db_session, settings)
    return endpoint.id, allocation.id, actor.id, admin


@pytest.mark.parametrize("kind", ["account", "s3_user"])
def test_native_provisioning_quota_and_recovery(client, db_session, live_allocation, monkeypatch, kind):
    endpoint_id, allocation_id, actor_id, admin = live_allocation
    suffix = uuid4().hex[:12]
    name = f"Allocation Lab {suffix}"
    bucket = f"bkr-allocation-{suffix}"
    mib = 1024**2
    payload_type, model = (S3AccountCreate, S3Account) if kind == "account" else (S3UserCreate, S3User)
    payload = payload_type(
        name=name, rgw_tenant="", storage_endpoint_id=endpoint_id, quota_max_size_bytes=2 * mib,
        quota_max_objects=77,
    )
    monkeypatch.delitem(app.dependency_overrides, get_current_ui_admin)
    credentials = authenticate_ui_client(client, db_session, db_session.get(User, actor_id))
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    organization_id = db_session.get(StorageAllocation, allocation_id).organization_id
    resources = "accounts" if kind == "account" else "s3-users"
    url = f"/api/admin/organizations/{organization_id}/allocations/{allocation_id}/{resources}"
    body = {"operation": {"request_id": str(uuid4())}, "payload": payload.model_dump(mode="json")}
    assert client.post(url, headers=headers, json={**body, "unknown": True}).status_code == 422
    created = client.post(url, headers=headers, json=body)
    assert created.status_code == 200 and created.json()["state"] == "confirmed", created.json()
    retry = client.post(url, headers=headers, json=body)
    assert retry.status_code == 200 and retry.json()["id"] == created.json()["id"], retry.json()
    resource_id = created.json()["resource_id"]
    resource = db_session.get(model, resource_id)
    identifier = created.json()["rgw_identifier"]
    s3 = boto3.client(
        "s3", endpoint_url=admin.endpoint, region_name="us-east-1", config=Config(s3={"addressing_style": "path"}),
        aws_access_key_id=resource.rgw_access_key, aws_secret_access_key=resource.rgw_secret_key,
    )
    topic_arn = None
    sns = None
    try:
        s3.create_bucket(Bucket=bucket)
        s3.put_object(Bucket=bucket, Key="one", Body=b"1" * mib)
        with pytest.raises(ClientError, match="QuotaExceeded"):
            s3.put_object(Bucket=bucket, Key="over-limit", Body=b"2" * (2 * mib))

        blocked_delete = uuid4()
        with pytest.raises(ValueError, match=r"still has attached|still owns \d+ bucket"):
            StorageAllocationDeletionService(db_session).delete(allocation_id, kind, resource_id, actor_id, blocked_delete)
        assert db_session.get(StorageAllocationOperation, str(blocked_delete)).state == "failed"
        assert allocation_budget(db_session, db_session.get(StorageAllocation, allocation_id)).assigned_bytes == 2 * mib

        service = StorageAllocationQuotaService(db_session)
        args = dict(allocation_id=allocation_id, kind=kind, resource_id=resource_id, actor_id=actor_id)
        with pytest.raises(ValueError, match="quota is lower than current RGW usage"):
            service.change(**args, request_id=uuid4(), target_bytes=mib // 2)

        change_id = uuid4()
        write_method = "set_account_quota" if kind == "account" else "set_user_quota"
        original_set_quota = getattr(type(admin), write_method)
        writes = []

        def lose_reply(rgw, resource, **kwargs):
            writes.append(resource)
            original_set_quota(rgw, resource, **kwargs)
            raise TimeoutError("simulated loss of the successful RGW reply")

        with monkeypatch.context() as patch:
            patch.setattr(type(admin), write_method, lose_reply)
            with pytest.raises(TimeoutError):
                service.change(**args, request_id=change_id, target_bytes=40 * 1024**4)
            pending = allocation_budget(db_session, db_session.get(StorageAllocation, allocation_id))
            assert pending.assigned_bytes == 2 * mib
            assert pending.reserved_bytes == 40 * 1024**4 - 2 * mib
            assert service.change(**args, request_id=change_id, target_bytes=40 * 1024**4).state == "uncertain"
            StorageAllocationReconciliationService(db_session).run()
        assert writes == [identifier]
        assert service.change(**args, request_id=change_id, target_bytes=40 * 1024**4).state == "confirmed"
        native_quota = admin.get_account_quota(identifier) if kind == "account" else admin.get_user_quota(identifier)
        assert native_quota == (40 * 1024**4, 77)
        if kind == "account":
            sns = get_sns_client(
                resource.rgw_access_key, resource.rgw_secret_key, endpoint=admin.endpoint, region="us-east-1",
            )
            topic_arn = sns.create_topic(Name=f"allocation-{suffix}")["TopicArn"]
    finally:
        s3.delete_object(Bucket=bucket, Key="one")
        s3.delete_object(Bucket=bucket, Key="over-limit")
        s3.delete_bucket(Bucket=bucket)
        if topic_arn is not None:
            blocked_delete = uuid4()
            try:
                with pytest.raises(ValueError, match=r"topics=1"):
                    StorageAllocationDeletionService(db_session).delete(
                        allocation_id, kind, resource_id, actor_id, blocked_delete,
                    )
                assert db_session.get(StorageAllocationOperation, str(blocked_delete)).state == "failed"
            finally:
                sns.delete_topic(TopicArn=topic_arn)
        deleted = StorageAllocationDeletionService(db_session).delete(allocation_id, kind, resource_id, actor_id, uuid4())
        assert deleted.state == "confirmed"
        assert allocation_budget(db_session, db_session.get(StorageAllocation, allocation_id)).assigned_bytes == 0


def test_attach_existing_user_and_recover_native_deletion(db_session, live_allocation, monkeypatch):
    endpoint_id, allocation_id, actor_id, admin = live_allocation
    uid = f"allocation-attach-{uuid4().hex[:12]}"
    native = admin.create_user(uid=uid, display_name=uid)
    key = admin.extract_keys(native)[0]
    admin.set_user_quota(uid, max_size_bytes=4 * 1024**2)
    db_user = S3User(
        name=uid, rgw_user_uid=uid, storage_endpoint_id=endpoint_id,
        rgw_access_key=key["access_key"], rgw_secret_key=key["secret_key"],
    )
    db_session.add(db_user)
    db_session.commit()
    resource_id = db_user.id
    try:
        result = StorageAllocationQuotaService(db_session).attach(
            allocation_id=allocation_id, kind="s3_user", resource_id=resource_id, actor_id=actor_id,
            request_id=uuid4(), validate_attachment=lambda *_: None,
        )
        assert result.state == "confirmed"
        original_get = type(admin).get_user

        def rehomed_user(rgw, identifier, **kwargs):
            user = original_get(rgw, identifier, **kwargs)
            if user is not None and identifier == uid:
                return {**user, "account_id": "RGW00000000000000001"}
            return user

        blocked_delete = uuid4()
        service = StorageAllocationDeletionService(db_session)
        with monkeypatch.context() as patch:
            patch.setattr(type(admin), "get_user", rehomed_user)
            with pytest.raises(ValueError, match="allocated RGW user belongs to an account"):
                service.delete(allocation_id, "s3_user", resource_id, actor_id, blocked_delete)
        assert db_session.get(StorageAllocationOperation, str(blocked_delete)).state == "failed"
        assert admin.get_user(uid) is not None
        assert allocation_budget(db_session, db_session.get(StorageAllocation, allocation_id)).assigned_bytes == 4 * 1024**2

        request_id = uuid4()
        original_delete = type(admin).delete_user

        def lose_reply(rgw, identifier, **kwargs):
            original_delete(rgw, identifier, **kwargs)
            raise TimeoutError("simulated loss of the successful RGW reply")

        with monkeypatch.context() as patch:
            patch.setattr(type(admin), "delete_user", lose_reply)
            with pytest.raises(TimeoutError):
                service.delete(allocation_id, "s3_user", resource_id, actor_id, request_id)
        allocation = db_session.get(StorageAllocation, allocation_id)
        assert allocation_budget(db_session, allocation).assigned_bytes == 4 * 1024**2
        StorageAllocationReconciliationService(db_session).run()
        assert service.delete(allocation_id, "s3_user", resource_id, actor_id, request_id).state == "confirmed"
        assert allocation_budget(db_session, allocation).assigned_bytes == 0
        assert db_session.get(S3User, resource_id) is None
    finally:
        if admin.get_user(uid, allow_not_found=True) is not None:
            admin.delete_user(uid)


def test_provider_verifies_external_removal_after_partial_provisioning(db_session, live_allocation, monkeypatch):
    endpoint_id, allocation_id, actor_id, admin = live_allocation
    request_id = uuid4()
    payload = S3UserCreate(
        name=f"Interrupted allocation {request_id.hex[:12]}", rgw_tenant="",
        storage_endpoint_id=endpoint_id, quota_max_size_bytes=1024**2,
    )
    provision = StorageAllocationProvisioningService(db_session)
    original_set_quota = type(admin).set_user_quota

    def lose_reply(rgw, uid, **kwargs):
        original_set_quota(rgw, uid, **kwargs)
        raise TimeoutError("simulated loss of the provisioning response")

    with monkeypatch.context() as patch:
        patch.setattr(type(admin), "set_user_quota", lose_reply)
        with pytest.raises(TimeoutError):
            provision.create(allocation_id, actor_id, request_id, payload)

    allocation = db_session.get(StorageAllocation, allocation_id)
    pending = db_session.get(StorageAllocationOperation, str(request_id))
    uid = pending.rgw_identifier
    try:
        assert pending.state == "uncertain" and pending.resource_id is None
        assert allocation_budget(db_session, allocation).reserved_bytes == 1024**2
        reconcile = StorageAllocationReconciliationService(db_session)
        with pytest.raises(ValueError, match="has not confirmed deletion"):
            reconcile.resolve_reverted_operation(allocation_id, str(request_id))
        admin.delete_user(uid)
        assert reconcile.resolve_reverted_operation(allocation_id, str(request_id)).state == "failed"
        assert allocation_budget(db_session, allocation).reserved_bytes == 0
    finally:
        if admin.get_user(uid, allow_not_found=True) is not None:
            admin.delete_user(uid)


@pytest.mark.parametrize("kind", ["account", "s3_user"])
def test_delegate_provisions_and_polls_verified_native_quota(client, db_session, live_allocation, monkeypatch, kind):
    endpoint_id, allocation_id, provider_id, admin = live_allocation
    organization_id = db_session.get(StorageAllocation, allocation_id).organization_id
    delegate = User(email="native-delegate@example.test", role="ui_user")
    member = User(email="native-member@example.test", role="ui_user", organization_id=organization_id)
    db_session.add_all([delegate, member])
    db_session.flush()
    db_session.add(UserOrganizationAdminGrant(organization_id=organization_id, user_id=delegate.id))
    db_session.commit()
    credentials = authenticate_ui_client(client, db_session, delegate)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    base = f"/api/organizations/{organization_id}/allocations/{allocation_id}"
    listing = "accounts" if kind == "account" else "s3-users"
    request_id = str(uuid4())
    payload = {"name": f"Delegated {request_id[:8]}", "quota_bytes": 2 * 1024**2, "request_id": request_id}
    for fields in ({"storage_endpoint_id": endpoint_id}, {"rgw_tenant": "forbidden"}, {"quota_max_objects": -1}):
        assert client.post(f"{base}/{listing}", headers=headers, json=payload | fields).status_code == 422

    response = client.post(f"{base}/{listing}", headers=headers, json=payload)
    assert response.status_code == 200 and response.json()["state"] == "confirmed", response.text
    result = response.json()
    resource_id = result["resource_id"]
    assert client.post(f"{base}/{listing}", headers=headers, json=payload).json() == result
    assert client.get(f"{base}/operations/{request_id}").json() == result
    assert not ({"rgw_secret_key", "rgw_access_key", "endpoint_url"} & result.keys())

    write_method = "set_account_quota" if kind == "account" else "set_user_quota"
    original_write = getattr(type(admin), write_method)

    def lose_reply(rgw, identifier, **kwargs):
        original_write(rgw, identifier, **kwargs)
        raise TimeoutError("simulated loss of the successful RGW reply")

    quota_id = str(uuid4())
    path = f"{base}/resources/{kind}/{resource_id}/quota"
    try:
        with monkeypatch.context() as patch:
            patch.setattr(type(admin), write_method, lose_reply)
            response = client.put(path, headers=headers, json={"quota_bytes": 3 * 1024**2, "request_id": quota_id})
            assert response.status_code == 202
            assert response.json()["state"] == "uncertain" and response.json()["reserved_bytes"] == 1024**2
        StorageAllocationReconciliationService(db_session).run()
        assert client.get(f"{base}/operations/{quota_id}").json()["state"] == "confirmed"
        assert allocation_budget(db_session, db_session.get(StorageAllocation, allocation_id)).assigned_bytes == 3 * 1024**2
        grant_path = f"{base}/resources/{kind}/{resource_id}/grants/user/{member.id}"
        grant = {"manager_role": "account_administrator", "portal_role": None} if kind == "account" else {
            "manager_access": True,
        }
        assert client.put(grant_path, headers=headers, json={**grant, "browser_mode": None}).status_code == 204
        assert client.get("/api/me/execution-contexts?workspace=manager").json() == []
        authenticate_ui_client(client, db_session, member)
        workspace = client.get("/api/me/workspace-access").json()
        assert workspace["organization"]["available"] is False
        assert workspace["manager"]["available"] is True
        contexts = client.get("/api/me/execution-contexts?workspace=manager").json()
        context_id = str(resource_id) if kind == "account" else f"s3u-{resource_id}"
        assert [row["id"] for row in contexts] == [context_id]
    finally:
        StorageAllocationDeletionService(db_session).delete(allocation_id, kind, resource_id, provider_id, uuid4())


def test_squid_rejects_account_quota_provisioning_before_creation(db_session, live_allocation, monkeypatch):
    if os.environ.get("BUCKETREEF_ALLOCATION_TEST_RGW_RELEASE") != "squid":
        pytest.skip("This admission denial applies to the Squid lab")
    endpoint_id, allocation_id, actor_id, admin = live_allocation
    request_id = uuid4()
    payload = S3AccountCreate(
        name=f"Unsupported account {request_id.hex[:8]}", rgw_tenant="",
        storage_endpoint_id=endpoint_id, quota_max_size_bytes=1024**2,
    )
    def unexpected_account_write(*_args, **_kwargs):
        pytest.fail("The backend did not prove support for allocated Account writes")

    monkeypatch.setattr(type(admin), "create_account", unexpected_account_write)
    with pytest.raises(ValueError, match="qualified umbrella release"):
        StorageAllocationProvisioningService(db_session).create(allocation_id, actor_id, request_id, payload)
    operation = db_session.get(StorageAllocationOperation, str(request_id))
    assert operation.state == "failed" and operation.reserved_bytes == 0
