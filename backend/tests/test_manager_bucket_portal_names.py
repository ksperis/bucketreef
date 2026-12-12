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
    monkeypatch.setitem(overrides, manager_buckets.get_buckets_service, lambda: storage)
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
