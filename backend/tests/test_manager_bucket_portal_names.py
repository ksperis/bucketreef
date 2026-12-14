# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from unittest.mock import Mock

import pytest

from app.db import PortalStorageSpaceMetadata, StorageEndpoint, User, UserS3Account
from app.main import app
from app.models.bucket import Bucket
from app.routers import dependencies
from app.routers.manager import buckets as manager_buckets
from app.services import app_settings_service
from app.services.bucket_listing_cache import invalidate_bucket_listing_cache
from app.services.portal_service import PortalService
from tests.s3_account_factory import make_s3_account
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture
def manager_inventory(client, db_session, monkeypatch):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.manager_enabled = True
    settings.general.portal_enabled = True
    app_settings_service.save_app_settings_for_db(db_session, settings)

    endpoint = StorageEndpoint(
        name="Portal Ceph", endpoint_url="https://s3.example.test", provider="ceph",
        features=persisted_endpoint_features('{"features": {"iam": {"enabled": true}}}'),
    )
    account = make_s3_account(
        db_session, name="documents", rgw_access_key="test-ak", rgw_secret_key="test-sk", storage_endpoint=endpoint,
    )
    other_account = make_s3_account(
        db_session, name="other-project", rgw_access_key="other-ak", rgw_secret_key="other-sk", storage_endpoint=endpoint,
    )
    owner = User(email="owner@example.test", hashed_password="x", role="ui_user")
    colleague = User(email="colleague@example.test", hashed_password="x", role="ui_user")
    db_session.add_all([account, other_account, owner, colleague])
    db_session.flush()
    db_session.add_all([
        UserS3Account(account_id=target.id, user_id=user.id, manager_role="account_administrator", portal_role="portal_user")
        for target in (account, other_account)
        for user in (owner, colleague)
    ])
    db_session.add_all([
        PortalStorageSpaceMetadata(
            account_id=account.id, bucket_name="space-a1b2c3", display_name="Project Documents",
            owner_user_id=owner.id, origin="portal_generic", name_editable=True,
        ),
        PortalStorageSpaceMetadata(
            account_id=other_account.id, bucket_name="space-a1b2c3", display_name="Other Project",
            owner_user_id=owner.id,
        ),
    ])
    db_session.commit()

    storage = Mock()
    storage.list_buckets.return_value = [Bucket(name="space-a1b2c3"), Bucket(name="plain-bucket")]
    overrides = app.dependency_overrides
    monkeypatch.setitem(overrides, manager_buckets.BucketsService, lambda: storage)
    monkeypatch.setitem(overrides, dependencies.get_current_actor, lambda: owner)
    monkeypatch.setitem(overrides, dependencies.get_current_account_admin, lambda: owner)
    monkeypatch.setattr(PortalService, "_sync_storage_space_access_projection", Mock())
    monkeypatch.setattr(PortalService, "get_bucket_stats", Mock(return_value=Bucket(name="space-a1b2c3")))
    invalidate_bucket_listing_cache()
    yield account, other_account, colleague, storage
    invalidate_bucket_listing_cache()


def _bucket_labels(response):
    assert response.status_code == 200, response.text
    return {bucket["name"]: bucket["portal_space_name"] for bucket in response.json()}


def test_manager_reads_portal_rename_with_warm_s3_cache(client, manager_inventory):
    account, _, _, storage = manager_inventory
    params = {"context_id": account.id}
    first = client.get("/api/manager/buckets", params=params)
    assert _bucket_labels(first) == {"space-a1b2c3": "Project Documents", "plain-bucket": None}

    renamed = client.patch(
        "/api/portal/storage-spaces/space-a1b2c3",
        params={"account_id": account.id},
        json={"name": "Project Archive"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["id"] == "space-a1b2c3"

    second = client.get("/api/manager/buckets", params=params)
    assert _bucket_labels(second) == {"space-a1b2c3": "Project Archive", "plain-bucket": None}
    storage.list_buckets.assert_called_once()


def test_manager_portal_names_follow_account_and_space_visibility(client, manager_inventory, monkeypatch):
    account, other_account, colleague, _ = manager_inventory
    other = client.get("/api/manager/buckets", params={"context_id": other_account.id})
    assert _bucket_labels(other)["space-a1b2c3"] == "Other Project"

    params = {"context_id": account.id}
    assert _bucket_labels(client.get("/api/manager/buckets", params=params))["space-a1b2c3"] == "Project Documents"
    monkeypatch.setitem(app.dependency_overrides, dependencies.get_current_actor, lambda: colleague)
    monkeypatch.setitem(app.dependency_overrides, dependencies.get_current_account_admin, lambda: colleague)
    assert _bucket_labels(client.get("/api/manager/buckets", params=params)) == {
        "space-a1b2c3": None, "plain-bucket": None,
    }


def test_manager_protects_hidden_portal_bucket_and_allows_ordinary_deletion(
    client, manager_inventory, monkeypatch
):
    account, _, colleague, storage = manager_inventory
    monkeypatch.setitem(app.dependency_overrides, dependencies.get_current_actor, lambda: colleague)
    monkeypatch.setitem(app.dependency_overrides, dependencies.get_current_account_admin, lambda: colleague)
    params = {"context_id": account.id}
    response = client.get("/api/manager/buckets", params=params)
    assert response.status_code == 200, response.text
    rows = {bucket["name"]: bucket for bucket in response.json()}
    assert rows["space-a1b2c3"]["portal_space_name"] is None
    assert rows["space-a1b2c3"]["management_source"] == "portal"
    assert rows["plain-bucket"]["management_source"] is None
    assert client.delete("/api/manager/buckets/space-a1b2c3", params=params).status_code == 409
    storage.delete_bucket.assert_not_called()
    assert client.delete("/api/manager/buckets/plain-bucket", params=params).status_code == 204
    storage.delete_bucket.assert_called_once()


def test_manager_portal_config_preserves_managed_entries(client, manager_inventory, monkeypatch):
    from app.models.bucket import BucketLifecycleConfig
    from app.services.bucket_configuration_service import BucketConfigurationService
    from app.services.managed_resource_naming import (
        PORTAL_STORAGE_SPACE_ACCESS_SID, PORTAL_LIFECYCLE_RULE_IDS,
    )

    account, _, _, _ = manager_inventory
    config = Mock(spec=BucketConfigurationService)
    boundary = {"Sid": PORTAL_STORAGE_SPACE_ACCESS_SID, "Effect": "Deny", "Action": "s3:*", "Resource": "*", "Principal": "*"}
    extra = {"Sid": "External", "Effect": "Allow", "Action": "s3:GetObject", "Resource": "*", "Principal": "*"}
    policy = {"Version": "2012-10-17", "Statement": [boundary]}
    config.get_policy.return_value = policy
    rule = {"ID": sorted(PORTAL_LIFECYCLE_RULE_IDS)[0], "Status": "Enabled", "Expiration": {"ExpiredObjectDeleteMarker": True}}
    external_rule = {"ID": "external", "Status": "Enabled", "Expiration": {"Days": 365}}
    config.get_lifecycle.return_value = BucketLifecycleConfig(rules=[rule])
    config.set_lifecycle.return_value = BucketLifecycleConfig(rules=[rule, external_rule])
    monkeypatch.setitem(app.dependency_overrides, BucketConfigurationService, lambda: config)
    base = "/api/manager/buckets/space-a1b2c3"
    params = {"context_id": account.id}
    assert client.delete(f"{base}/policy", params=params).status_code == 409
    assert client.put(f"{base}/policy", params=params, json={"policy": {**policy, "Statement": [extra]}}).status_code == 409
    assert client.put(f"{base}/policy", params=params, json={"policy": {**policy, "Statement": [{**boundary, "Effect": "Allow"}]}}).status_code == 409
    config.put_policy.assert_not_called()
    config.delete_policy.assert_not_called()
    response = client.put(f"{base}/policy", params=params, json={"policy": {**policy, "Statement": [boundary, extra]}})
    assert response.status_code == 200, response.text
    config.put_policy.assert_called_once()
    assert client.delete(f"{base}/lifecycle", params=params).status_code == 409
    assert client.put(f"{base}/lifecycle", params=params, json={"rules": [{**rule, "Status": "Disabled"}]}).status_code == 409
    config.delete_lifecycle.assert_not_called()
    config.set_lifecycle.assert_not_called()
    response = client.put(f"{base}/lifecycle", params=params, json={"rules": [rule, external_rule]})
    assert response.status_code == 200, response.text
    config.set_lifecycle.assert_called_once()
    assert client.put(f"{base}/versioning", params=params, json={"enabled": False}).status_code == 409
    assert client.delete(f"{base}/logging", params=params).status_code == 409


def test_manager_protects_archived_imported_space_and_renamed_log_bucket(client, db_session, manager_inventory, monkeypatch):
    from app.services.managed_resource_naming import portal_access_log_bucket_name
    from app.services.bucket_configuration_service import BucketConfigurationService
    from app.utils.time import utcnow

    account, _, colleague, storage = manager_inventory
    log_name = portal_access_log_bucket_name(account.id, account.rgw_account_id, account.name)
    account.name = "renamed-account"
    row = db_session.query(PortalStorageSpaceMetadata).filter_by(account_id=account.id).one()
    row.origin = "imported"
    row.archived_at = utcnow()
    db_session.commit()
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.portal_enabled = False
    app_settings_service.save_app_settings_for_db(db_session, settings)
    storage.list_buckets.return_value = [Bucket(name=row.bucket_name), Bucket(name=log_name), Bucket(name="plain-bucket")]
    params = {"context_id": account.id}
    response = client.get("/api/manager/buckets", params=params)
    assert response.status_code == 200, response.text
    sources = {bucket["name"]: bucket["management_source"] for bucket in response.json()}
    assert sources == {row.bucket_name: "portal", log_name: "portal_logs", "plain-bucket": None}
    assert client.delete(f"/api/manager/buckets/{log_name}", params=params).status_code == 409
    assert client.delete(f"/api/manager/buckets/{row.bucket_name}", params=params).status_code == 409
    config = Mock(spec=BucketConfigurationService)
    monkeypatch.setitem(app.dependency_overrides, BucketConfigurationService, lambda: config)
    assert client.delete(f"/api/manager/buckets/{log_name}/lifecycle", params=params).status_code == 409
    config.delete_lifecycle.assert_not_called()
    storage.delete_bucket.assert_not_called()


def test_manager_purge_rejects_all_targets_if_one_is_portal_managed(client, manager_inventory, monkeypatch):
    from app.routers.manager import purge

    account, _, colleague, storage = manager_inventory
    monkeypatch.setitem(app.dependency_overrides, dependencies.require_bucket_purge_enabled, lambda: colleague)
    stream = Mock()
    monkeypatch.setattr(purge, "stream_audited_resolved_bucket_purge", stream)
    delete_stream = Mock()
    monkeypatch.setattr(manager_buckets, "stream_bucket_purge", delete_stream)
    params = {"context_id": account.id}
    response = client.post("/api/manager/bucket-purge/stream", params=params, json={
        "targets": ["plain-bucket", "space-a1b2c3"], "confirmation": "PURGE 2 BUCKETS",
    })
    assert response.status_code == 409, response.text
    response = client.post("/api/manager/buckets/space-a1b2c3/delete/stream", params=params,
                           json={"confirmation": "DELETE BUCKET space-a1b2c3"})
    assert response.status_code == 409, response.text
    stream.assert_not_called()
    delete_stream.assert_not_called()
    storage.delete_bucket.assert_not_called()
