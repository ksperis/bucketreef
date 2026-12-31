# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations
from app.utils.storage_endpoint_features import parse_features_config

import json
from datetime import timedelta
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from sqlalchemy import event, select, text
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.db import AuthSession, StorageEndpoint, UiGroup, User, UserUiGroup
from app.db.openstack import OpenStackCloud, OpenStackConnection, OpenStackProjectContext, OpenStackProjectCredential, OpenStackSession
from app.db.s3_connection import S3Connection as DBS3Connection
from app.models.openstack import OpenStackAuthenticate, OpenStackCloudWrite, OpenStackPrivateConnectionCreate
from app.services.auth_session_service import AuthSessionError, AuthSessionService
from app.services import app_settings_service
from app.services.execution_context_catalog_service import ExecutionContextCatalogService
from app.services.effective_access_service import EffectiveAccessService
from app.services.keystone_client import KeystoneClient, KeystoneIdentity, OpenStackError
from app.services.openstack_service import OpenStackService
from app.services.user_associations_service import UserAssociationsService
from app.services.s3_execution_client import s3_execution_cache_key
from app.services.tags_service import TagsService
from app.services.browser.sts import browser_sts_enabled
from app.utils.time import utcnow
from tests.auth_test_utils import authenticate_ui_client, trusted_origin_headers
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture(autouse=True)
def enable_openstack_feature(db_session):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.openstack_enabled = True
    app_settings_service.save_app_settings_for_db(db_session, settings)


@pytest.fixture
def setup_cloud(db_session, monkeypatch):
    user = User(email="cloud@example.test", full_name="Cloud User", hashed_password="x", role="ui_user", is_active=True)
    db_session.add(user); db_session.commit()
    cloud = OpenStackService(db_session).save_cloud(OpenStackCloudWrite(
        name="Cloud A", auth_url="https://identity.example.test/v3", enabled=True,
        default_domain="People",
    ))
    UserAssociationsService(db_session).set_openstack_cloud_links(user, [cloud.id])
    db_session.commit()
    target = {
        "target_id": "catalog-s3-region-a",
        "region_id": "region-a",
        "interface": "public",
        "service_type": "s3",
        "service_name": "S3",
        "endpoint_url": "https://s3.example.test",
    }
    monkeypatch.setattr(OpenStackService, "_probe_iam", lambda *args: False)
    monkeypatch.setattr(KeystoneClient, "authenticate", lambda self, payload, domain: KeystoneIdentity(
        "PRIVATE-KEYSTONE-TOKEN", "keystone-user", "Person", utcnow() + timedelta(minutes=30),
    ))
    monkeypatch.setattr(KeystoneClient, "projects", lambda self, token: [{"id": "project-a", "name": "Project A", "domain_id": "domain-a"}])
    monkeypatch.setattr(KeystoneClient, "project_access", lambda self, identity, project: {
        "targets": [target.copy()],
        "credentials": [{
            "access": "EC2-ACCESS", "secret": "PRIVATE-EC2-SECRET", "expires_at": identity.expires_at,
        }],
    })
    return user, target, cloud


def authenticated(db, user):
    result = AuthSessionService(db).create_for_user(user, auth_type="test", ip_address=None, user_agent=None, mfa_verified=True)
    return db.scalar(select(AuthSession).where(AuthSession.user_id == user.id).order_by(AuthSession.created_at.desc())), result


def _connect(db, setup):
    user, target, cloud = setup
    auth, credentials = authenticated(db, user)
    service = OpenStackService(db)
    connection = service.authenticate(user, auth.id, OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"))
    ctx = service.activate(user, auth.id, connection.id, "project-a", target["target_id"], None)
    return service, user, auth, connection, ctx, credentials


def connect(db, setup):
    service, user, auth, connection, ctx, _credentials = _connect(db, setup)
    return service, user, auth, connection, ctx


def test_openstack_authentication_busy_retry_does_not_repeat_keystone(
    db_session,
    setup_cloud,
    monkeypatch,
):
    user, _, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    authenticate_calls = 0

    def authenticate(_client, _payload, _domain):
        nonlocal authenticate_calls
        authenticate_calls += 1
        assert db_session.in_transaction() is False
        return KeystoneIdentity(
            "PRIVATE-KEYSTONE-TOKEN",
            "keystone-user",
            "Person",
            utcnow() + timedelta(minutes=30),
        )

    monkeypatch.setattr(KeystoneClient, "authenticate", authenticate)
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO openstack_sessions",
    ) as matching_statements:
        connection = service.authenticate(
            user,
            auth.id,
            OpenStackAuthenticate(
                cloud_id=cloud.id,
                method="password",
                username="person",
                password="PRIVATE-PASSWORD",
            ),
        )

    assert authenticate_calls == 1
    assert len(matching_statements) == 2
    db_session.rollback()
    session = db_session.scalar(
        select(OpenStackSession).where(
            OpenStackSession.connection_id == connection.id,
            OpenStackSession.auth_session_id == auth.id,
        )
    )
    assert session is not None
    assert session.token == "PRIVATE-KEYSTONE-TOKEN"


def test_openstack_external_io_has_fresh_snapshot_and_busy_retry_does_not_repeat_it(
    db_session,
    setup_cloud,
    monkeypatch,
):
    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(
            cloud_id=cloud.id,
            method="password",
            username="person",
            password="PRIVATE-PASSWORD",
        ),
    )
    connection_id = str(connection.id)
    project_calls = 0
    access_calls = 0
    iam_probe_calls = 0

    def projects(_client, _token):
        nonlocal project_calls
        project_calls += 1
        assert db_session.in_transaction() is False
        return [{"id": "project-a", "name": "Project A", "domain_id": "domain-a"}]

    def project_access(_client, identity, _project_id):
        nonlocal access_calls
        access_calls += 1
        assert db_session.in_transaction() is False
        return {
            "targets": [target.copy()],
            "credentials": [
                {
                    "access": "EC2-ACCESS",
                    "secret": "PRIVATE-EC2-SECRET",
                    "expires_at": identity.expires_at,
                }
            ],
        }

    def probe_iam(*_args):
        nonlocal iam_probe_calls
        iam_probe_calls += 1
        assert db_session.in_transaction() is False
        return True

    monkeypatch.setattr(KeystoneClient, "projects", projects)
    monkeypatch.setattr(KeystoneClient, "project_access", project_access)
    monkeypatch.setattr(OpenStackService, "_probe_iam", staticmethod(probe_iam))
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE openstack_project_credentials SET",
    ) as matching_statements:
        context_ref = service.activate(
            user,
            auth.id,
            connection_id,
            "project-a",
            target["target_id"],
            None,
        )

    assert context_ref.startswith("os-")
    assert project_calls == 1
    assert access_calls == 1
    assert iam_probe_calls == 1
    assert len(matching_statements) == 2
    db_session.rollback()
    credential = db_session.scalar(
        select(OpenStackProjectCredential).where(
            OpenStackProjectCredential.context_id
            == context_ref.removeprefix("os-")
        )
    )
    assert credential is not None
    assert credential.can_manage_iam is True


def test_delete_cloud_cascades_project_state_without_parent_navigation(db_session, setup_cloud):
    service, _, _, connection, context_ref = connect(db_session, setup_cloud)
    connection_id = connection.id
    context_id = context_ref.removeprefix("os-")

    assert db_session.scalar(
        select(OpenStackProjectCredential.id).where(OpenStackProjectCredential.context_id == context_id)
    ) is not None

    service.delete_cloud(setup_cloud[2].id)

    assert db_session.scalar(
        select(OpenStackConnection.id).where(OpenStackConnection.id == connection_id)
    ) is None
    assert db_session.scalar(
        select(OpenStackProjectContext.id).where(OpenStackProjectContext.id == context_id)
    ) is None
    assert db_session.scalar(
        select(OpenStackProjectCredential.id).where(OpenStackProjectCredential.context_id == context_id)
    ) is None


def test_delete_cloud_retries_sqlite_busy(db_session, setup_cloud):
    cloud_id = setup_cloud[2].id

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "DELETE FROM openstack_clouds"
    ) as matching_statements:
        OpenStackService(db_session).delete_cloud(cloud_id)

    assert len(matching_statements) == 2
    assert db_session.get(OpenStackCloud, cloud_id) is None


def test_save_cloud_retries_sqlite_busy_without_duplicate(db_session):
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "INSERT INTO openstack_clouds"
    ) as matching_statements:
        cloud = OpenStackService(db_session).save_cloud(
            OpenStackCloudWrite(
                name="Busy cloud",
                auth_url="https://busy.example.test/v3",
            )
        )

    assert len(matching_statements) == 2
    assert db_session.scalar(
        select(OpenStackCloud.id).where(OpenStackCloud.name == "Busy cloud")
    ) == cloud.id


def test_save_cloud_rolls_back_when_commit_fails(db_session):
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            OpenStackService(db_session).save_cloud(
                OpenStackCloudWrite(
                    name="Commit failure",
                    auth_url="https://commit-failure.example.test/v3",
                )
            )

    db_session.rollback()
    assert db_session.scalar(
        select(OpenStackCloud).where(OpenStackCloud.name == "Commit failure")
    ) is None


def test_disconnect_retries_sqlite_busy_without_restoring_secrets(
    db_session, setup_cloud
):
    service, user, auth, connection, _ = connect(db_session, setup_cloud)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE openstack_sessions SET token="
    ) as matching_statements:
        service.disconnect(user, auth.id, connection.id)

    assert len(matching_statements) == 2
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None
    assert db_session.scalar(select(OpenStackSession.token)) is None


def test_connected_projects_are_candidates_and_reuse_previously_activated_context(db_session, setup_cloud):
    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )

    assert service.catalogue(user, auth.id) == []
    options = service.project_options(user, auth.id)
    assert options.warnings == []
    assert [row.model_dump() for row in options.options] == [{
        "connection_id": connection.id,
        "cloud_id": cloud.id,
        "cloud_name": "Cloud A",
        "identity_name": "Person",
        "keystone_user_id": "keystone-user",
        "project_id": "project-a",
        "project_name": "Project A",
        "project_domain_id": "domain-a",
    }]
    access = ExecutionContextCatalogService(db_session, auth.id).workspace_access(user)
    assert access.manager.available and access.manager.context_count == 1
    assert access.browser.available and access.browser.context_count == 1

    first_context = service.activate(user, auth.id, connection.id, "project-a", target["target_id"], None)
    assert service.project_options(user, auth.id).model_dump() == {"options": [], "warnings": []}
    assert [row.model_dump() for row in service.projects(user, auth.id, connection.id)] == [{
        "project_id": "project-a",
        "project_name": "Project A",
        "project_domain_id": "domain-a",
    }]
    catalogue = service.catalogue(user, auth.id)
    assert [row.id for row in catalogue] == [first_context]
    assert catalogue[0].display_name == "Project A"
    assert catalogue[0].openstack.model_dump() == {
        "connection_id": connection.id,
        "cloud_name": "Cloud A",
        "identity_name": "Person",
        "project_id": "project-a",
        "project_name": "Project A",
        "region_id": "region-a",
    }
    assert catalogue[0].endpoint_url == "https://s3.example.test"
    assert catalogue[0].endpoint_id is None
    project_access = service.project_access(user, auth.id, connection.id, "project-a")
    assert project_access.targets[0].allowed is True
    assert project_access.targets[0].storage_endpoint_id is None
    assert project_access.selected_access_key == "EC2-ACCESS"

    service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )
    assert service.catalogue(user, auth.id) == []
    assert [row.project_id for row in service.project_options(user, auth.id).options] == ["project-a"]
    second_context = service.activate(user, auth.id, connection.id, "project-a", target["target_id"], None)
    assert second_context == first_context
    assert len(db_session.scalars(select(OpenStackProjectContext)).all()) == 1


def test_project_options_keep_healthy_connections_when_one_keystone_is_unavailable(db_session, setup_cloud, monkeypatch):
    user, _, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    cloud_b = service.save_cloud(OpenStackCloudWrite(
        name="Cloud B", auth_url="https://identity-b.example.test/v3", enabled=True,
        default_domain="People",
    ))
    UserAssociationsService(db_session).set_openstack_cloud_links(user, [cloud.id, cloud_b.id])
    db_session.commit()
    connection_a = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )
    connection_b = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud_b.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )

    def projects(client, token):
        if client.auth_url == cloud.auth_url:
            raise OpenStackError("provider_unavailable", "Unavailable", 502)
        return [{"id": "project-b", "name": "Project B", "domain_id": "domain-b"}]

    monkeypatch.setattr(KeystoneClient, "projects", projects)
    result = service.project_options(user, auth.id)

    assert [row.model_dump() for row in result.warnings] == [{
        "connection_id": connection_a.id,
        "cloud_name": "Cloud A",
        "identity_name": "Person",
        "code": "provider_unavailable",
    }]
    assert [row.model_dump() for row in result.options] == [{
        "connection_id": connection_b.id,
        "cloud_id": cloud_b.id,
        "cloud_name": "Cloud B",
        "identity_name": "Person",
        "keystone_user_id": "keystone-user",
        "project_id": "project-b",
        "project_name": "Project B",
        "project_domain_id": "domain-b",
    }]


def test_managed_endpoint_is_associated_by_catalog_url_and_reused_by_execution(db_session, setup_cloud):
    endpoint = StorageEndpoint(
        name="Managed S3",
        endpoint_url="https://s3.example.test",
        region="managed-region",
        provider="ceph",
        features=persisted_endpoint_features("features:\n  usage:\n    enabled: true\n  metrics:\n    enabled: true\n"),
    )
    db_session.add(endpoint)
    db_session.commit()

    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )
    access = service.project_access(user, auth.id, connection.id, "project-a")
    assert access.targets[0].storage_endpoint_id == endpoint.id
    assert access.targets[0].storage_endpoint_name == "Managed S3"
    assert access.targets[0].allowed is True

    context_id = service.activate(user, auth.id, connection.id, "project-a", target["target_id"], None)
    execution = service.resolve(user, auth.id, context_id)
    assert execution.storage_endpoint_id == endpoint.id
    assert execution.storage_endpoint is endpoint
    assert execution.session_endpoint == target["endpoint_url"]
    assert execution.session_region == target["region_id"]

    context = service.catalogue(user, auth.id)[0]
    assert context.endpoint_id == endpoint.id
    assert context.endpoint_name == "Managed S3"
    assert context.endpoint_provider == "ceph"
    assert context.endpoint_url == target["endpoint_url"]
    assert context.storage_endpoint_capabilities["usage"] is True
    assert context.storage_endpoint_capabilities["metrics"] is True
    assert context.capabilities.admin_api_capable is False


def test_managed_endpoint_association_is_dynamic_for_existing_openstack_context(db_session, setup_cloud):
    service, user, auth, _, context_id = connect(db_session, setup_cloud)
    assert service.resolve(user, auth.id, context_id).storage_endpoint is None

    endpoint = StorageEndpoint(
        name="Managed later",
        endpoint_url="https://s3.example.test",
        region="region-a",
        provider="ceph",
        features=persisted_endpoint_features(),
    )
    db_session.add(endpoint)
    db_session.commit()

    execution = service.resolve(user, auth.id, context_id)
    assert execution.storage_endpoint_id == endpoint.id
    assert service.catalogue(user, auth.id)[0].endpoint_id == endpoint.id


def test_project_access_public_projection_contains_only_public_fields(db_session, setup_cloud):
    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )

    access = service.project_access(user, auth.id, connection.id, "project-a")

    assert access.model_dump() == {
        "targets": [{
            "target_id": target["target_id"],
            "region_id": target["region_id"],
            "interface": "public",
            "service_type": "s3",
            "service_name": "S3",
            "endpoint_url": target["endpoint_url"],
            "storage_endpoint_id": None,
            "storage_endpoint_name": None,
            "allowed": True,
        }],
        "access_keys": ["EC2-ACCESS"],
        "selected_access_key": None,
    }
    assert "PRIVATE-EC2-SECRET" not in access.model_dump_json()


def test_target_annotation_batches_canonical_managed_endpoints(db_session, setup_cloud):
    _, _, cloud = setup_cloud
    cloud.managed_endpoints_only = True
    endpoints = [StorageEndpoint(name=name, endpoint_url=f"https://{name}.example.test") for name in ("s3-a", "s3-b")]
    db_session.add_all(endpoints)
    db_session.commit()
    first_id, second_id = (endpoint.id for endpoint in endpoints)
    targets = [
        {
            "target_id": f"target-{index}",
            "region_id": "region",
            "interface": "public",
            "service_type": "s3",
            "service_name": "S3",
            "endpoint_url": url,
        }
        for index, url in enumerate((
            "https://S3-A.example.test/",
            "https://s3-b.example.test",
            "https://s3-a.example.test",
            "https://missing.example.test",
            "http://s3-a.example.test",
        ))
    ]
    queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "FROM storage_endpoints" in statement:
            queries.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        annotated = OpenStackService(db_session)._project_targets(cloud, targets)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert [row.storage_endpoint_id for row in annotated] == [first_id, second_id, first_id, None, None]
    assert [row.storage_endpoint_name for row in annotated] == ["s3-a", "s3-b", "s3-a", None, None]
    assert [row.allowed for row in annotated] == [True, True, True, False, False]
    assert len(queries) == 1, queries


def test_connection_list_batches_active_sessions(db_session, setup_cloud, monkeypatch):
    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    other_auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    denied_cloud = service.save_cloud(OpenStackCloudWrite(
        name="Denied cloud", auth_url="https://denied.example.test/v3", enabled=True,
    ))
    UserAssociationsService(db_session).set_openstack_cloud_links(user, [cloud.id, denied_cloud.id])
    db_session.commit()
    monkeypatch.setattr(KeystoneClient, "authenticate", lambda self, payload, domain: KeystoneIdentity(
        "PRIVATE-KEYSTONE-TOKEN", payload.username, payload.username, utcnow() + timedelta(minutes=30),
    ))

    connection_ids = {}
    for name in ("active", "expired", "stale", "denied", "other-session"):
        connection = service.authenticate(
            user, other_auth.id if name == "other-session" else auth.id,
            OpenStackAuthenticate(
                cloud_id=denied_cloud.id if name == "denied" else cloud.id,
                method="password", username=name, password="PRIVATE-PASSWORD",
            ),
        )
        connection_ids[name] = connection.id
        if name == "expired":
            service.activate(user, auth.id, connection.id, "project-a", target["target_id"], None)
    sessions = {
        row.connection_id: row for row in db_session.scalars(select(OpenStackSession))
    }
    sessions[connection_ids["expired"]].expires_at = utcnow() - timedelta(seconds=1)
    sessions[connection_ids["stale"]].cloud_version -= 1
    denied_cloud.enabled = False
    db_session.commit()
    user_id, auth_id, other_auth_id = user.id, auth.id, other_auth.id
    other_user = User(email="other-cloud@example.test", hashed_password="x", role="ui_user", is_active=True)
    db_session.add(other_user)
    db_session.flush()
    db_session.add(OpenStackConnection(
        user_id=other_user.id, cloud_id=cloud.id, keystone_user_id="foreign", display_name="Foreign",
    ))
    db_session.commit()
    db_session.expunge_all()
    user = db_session.get(User, user_id)
    monkeypatch.setattr(KeystoneClient, "project_access", Mock(side_effect=AssertionError("Unexpected Keystone call")))
    queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        rows = {row.id: row for row in service.user_connections(user, auth_id)}
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert set(rows) == set(connection_ids.values())
    assert {row.display_name for row in rows.values() if row.connected} == {"active"}
    assert all(row.expires_at is None for row in rows.values() if not row.connected)
    assert rows[connection_ids["active"]].expires_at is not None
    assert len([query for query in queries if "FROM openstack_sessions" in query]) == 3
    assert len([query for query in queries if "FROM openstack_connections" in query
                and "FROM openstack_sessions" not in query]) == 1
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None
    assert db_session.scalar(select(OpenStackSession.token).where(
        OpenStackSession.connection_id == connection_ids["expired"],
    )) is None
    assert {row.display_name for row in service.user_connections(user, other_auth_id)
            if row.connected} == {"other-session"}
    assert service.connection_read(
        db_session.get(OpenStackConnection, connection_ids["active"]), user, auth_id,
    ) == rows[connection_ids["active"]]
    AuthSessionService(db_session).revoke_session(auth_id, "test")
    assert all(not row.connected for row in service.user_connections(user, auth_id))
    assert {row.display_name for row in service.user_connections(user, other_auth_id)
            if row.connected} == {"other-session"}


def test_workspace_context_count_batches_active_project_checks(db_session, setup_cloud, monkeypatch):
    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    monkeypatch.setattr(KeystoneClient, "authenticate", lambda self, payload, domain: KeystoneIdentity(
        "PRIVATE-KEYSTONE-TOKEN", payload.username, payload.username, utcnow() + timedelta(minutes=30),
    ))
    for index in range(6):
        target.update(
            target_id=f"target-{index}",
            region_id=f"region-{index}",
            endpoint_url=f"https://s3-{index}.example.test",
        )
        if index != 3:
            db_session.add(StorageEndpoint(
                name=f"Managed {index}", endpoint_url=target["endpoint_url"], features=persisted_endpoint_features(),
            ))
            db_session.commit()
        connection = service.authenticate(user, auth.id, OpenStackAuthenticate(
            cloud_id=cloud.id, method="password", username=f"person-{index}", password="PRIVATE-PASSWORD",
        ))
        if index == 5:
            continue  # Connected identity without an activated project.
        context_id = service.activate(user, auth.id, connection.id, "project-a", target["target_id"], None)
        if index == 2:
            credential = db_session.scalar(select(OpenStackProjectCredential).where(
                OpenStackProjectCredential.context_id == context_id.removeprefix("os-"),
            ))
            credential.expires_at = utcnow() - timedelta(seconds=1)
            db_session.commit()
        if index == 4:
            session = db_session.scalar(select(OpenStackSession).where(OpenStackSession.connection_id == connection.id))
            session.expires_at = utcnow() - timedelta(seconds=1)
            db_session.commit()
    cloud.managed_endpoints_only = True
    db_session.commit()
    user_id, auth_id = user.id, auth.id
    db_session.expunge_all()
    user = db_session.get(User, user_id)
    monkeypatch.setattr(KeystoneClient, "project_access", Mock(side_effect=AssertionError("Unexpected Keystone call")))
    queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        context_count = service.workspace_context_count(user, auth_id)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert context_count == 5  # Two active contexts and three identities awaiting activation.
    assert len([query for query in queries if "FROM openstack_project_credentials" in query]) == 1
    assert len([query for query in queries if "FROM storage_endpoints" in query]) == 1
    assert len([query for query in queries if "FROM openstack_sessions" in query]) == 3
    assert not any("storage_endpoint_tags" in query or "tag_definitions" in query for query in queries)


def test_catalogue_batches_visible_endpoint_tags_for_active_session(db_session, setup_cloud, monkeypatch):
    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )
    expected = {}
    for index in range(3):
        target.update(
            target_id=f"catalog-region-{index}",
            region_id=f"region-{index}",
            endpoint_url=f"https://s3-{index}.example.test",
        )
        labels = []
        if index < 2:
            endpoint = StorageEndpoint(
                name=f"Managed {index}", endpoint_url=target["endpoint_url"], region=target["region_id"],
                provider="ceph", features=persisted_endpoint_features(),
            )
            db_session.add(endpoint)
            db_session.flush()
            labels = [f"z-{index}", f"a-{index}"]
            TagsService(db_session).replace_storage_endpoint_tags(endpoint, [
                {"label": labels[0]},
                {"label": f"hidden-{index}", "scope": "administrative"},
                {"label": labels[1]},
            ])
            db_session.commit()
        context_id = service.activate(user, auth.id, connection.id, "project-a", target["target_id"], None)
        expected[context_id] = labels

    other_auth, _ = authenticated(db_session, user)
    other_connection = service.authenticate(
        user,
        other_auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )
    target.update(target_id="other-session", region_id="other-region", endpoint_url="https://other.example.test")
    service.activate(user, other_auth.id, other_connection.id, "project-a", target["target_id"], None)

    for credential in db_session.scalars(select(OpenStackProjectCredential)):
        credential.validated_at = utcnow() - timedelta(minutes=5)
    db_session.commit()
    user_id, auth_id = user.id, auth.id
    db_session.expunge_all()
    user = db_session.get(User, user_id)
    monkeypatch.setattr(KeystoneClient, "project_access", Mock(side_effect=AssertionError("Unexpected Keystone call")))
    queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        catalogue = service.catalogue(user, auth_id)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert {row.id: [tag.label for tag in row.endpoint_tags] for row in catalogue} == expected
    tag_queries = [
        query for query in queries if "storage_endpoint_tags" in query or "tag_definitions" in query
    ]
    assert len(tag_queries) == 1, tag_queries
    assert len([query for query in queries if "FROM openstack_project_credentials" in query]) == 1
    assert len([query for query in queries if "FROM storage_endpoints" in query]) == 2
    assert len([query for query in queries if "FROM openstack_sessions" in query]) == 2
    assert service.workspace_context_count(user, auth_id) == len(expected)
    metadata = service.resolve(user, auth_id, next(iter(expected)), metadata_only=True)
    assert metadata.access_key is None
    assert metadata.secret_key is None


def test_private_connection_import_preserves_managed_endpoint_association(db_session, setup_cloud, monkeypatch):
    endpoint = StorageEndpoint(
        name="Managed S3",
        endpoint_url="https://s3.example.test",
        region="region-a",
        provider="ceph",
        features=persisted_endpoint_features(),
    )
    db_session.add(endpoint)
    db_session.commit()
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *args: False,
    )

    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )

    created = service.create_private_connection(
        user,
        auth.id,
        connection.id,
        "project-a",
        OpenStackPrivateConnectionCreate(
            connection_name="Project A durable",
            target_id=target["target_id"],
            access_manager=False,
            access_browser=True,
        ),
    )

    assert created.storage_endpoint_id == endpoint.id
    assert created.endpoint_url == endpoint.endpoint_url
    assert created.region == endpoint.region
    row = db_session.get(DBS3Connection, created.id)
    assert row is not None
    assert row.storage_endpoint_id == endpoint.id
    assert row.custom_endpoint_url is None
    assert row.custom_region is None


@pytest.mark.parametrize("managed", [False, True])
def test_private_connection_import_probes_once_outside_replayable_write(
    db_session, setup_cloud, monkeypatch, managed,
):
    user, target, cloud = setup_cloud
    if managed:
        db_session.add(StorageEndpoint(
            name="Managed S3", endpoint_url=target["endpoint_url"], region=target["region_id"],
            provider="ceph", features=persisted_endpoint_features("features: {iam: {enabled: true}}"),
        ))
        db_session.commit()
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user, auth.id, OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )
    probe_calls = []

    def iam_client(**kwargs):
        assert not db_session.in_transaction()
        probe_calls.append(kwargs)
        return Mock()

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.get_iam_client", iam_client)
    with fail_next_sqlite_statement_with_busy_snapshot(db_session, "INSERT INTO s3_connections") as statements:
        created = service.create_private_connection(
            user, auth.id, connection.id, "project-a", OpenStackPrivateConnectionCreate(
                connection_name="Project A", target_id=target["target_id"], access_manager=True, access_browser=True,
            ),
        )

    assert len(statements) == 2
    assert len(probe_calls) == 1
    assert probe_calls[0]["endpoint"] == target["endpoint_url"]
    assert probe_calls[0]["access_key"] == "EC2-ACCESS"
    assert created.capabilities["can_manage_iam"] is True
    assert (created.storage_endpoint_id is not None) is managed
    assert len(db_session.scalars(select(DBS3Connection)).all()) == 1


def test_private_connection_import_revalidates_session_after_iam_probe(
    db_session, setup_cloud, monkeypatch,
):
    user, target, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user, auth.id, OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )
    auth_id = str(auth.id)

    def iam_client(**_kwargs):
        assert not db_session.in_transaction()
        AuthSessionService(db_session).revoke_session(auth_id, "test")
        return Mock()

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.get_iam_client", iam_client)
    with pytest.raises(OpenStackError) as caught:
        service.create_private_connection(
            user, auth_id, connection.id, "project-a", OpenStackPrivateConnectionCreate(
                connection_name="Project A", target_id=target["target_id"], access_manager=True, access_browser=True,
            ),
        )
    assert caught.value.code == "reauthentication_required"
    assert db_session.scalars(select(DBS3Connection)).all() == []


def test_private_connection_import_rejects_changed_managed_endpoint_configuration(
    db_session, setup_cloud, monkeypatch,
):
    user, target, cloud = setup_cloud
    endpoint = StorageEndpoint(
        name="Managed S3", endpoint_url=target["endpoint_url"], region=target["region_id"],
        provider="ceph", features=persisted_endpoint_features("features: {iam: {enabled: true}}"),
    )
    db_session.add(endpoint)
    db_session.commit()
    endpoint_id = endpoint.id
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user, auth.id, OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )

    def iam_client(**_kwargs):
        assert not db_session.in_transaction()
        db_session.get(StorageEndpoint, endpoint_id).verify_tls = False
        db_session.commit()
        return Mock()

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.get_iam_client", iam_client)
    with pytest.raises(ValueError, match="Storage endpoint configuration changed"):
        service.create_private_connection(
            user, auth.id, connection.id, "project-a", OpenStackPrivateConnectionCreate(
                connection_name="Project A", target_id=target["target_id"], access_manager=True, access_browser=True,
            ),
        )
    assert db_session.scalars(select(DBS3Connection)).all() == []


def test_managed_endpoints_only_keeps_unmanaged_target_visible_but_rejects_activation(db_session, setup_cloud):
    user, target, cloud = setup_cloud
    cloud.managed_endpoints_only = True
    db_session.commit()
    auth, _ = authenticated(db_session, user)
    service = OpenStackService(db_session)
    connection = service.authenticate(
        user,
        auth.id,
        OpenStackAuthenticate(cloud_id=cloud.id, method="password", username="person", password="PRIVATE-PASSWORD"),
    )

    access = service.project_access(user, auth.id, connection.id, "project-a")
    assert len(access.targets) == 1
    assert access.targets[0].allowed is False
    assert access.targets[0].storage_endpoint_id is None
    with pytest.raises(OpenStackError) as caught:
        service.activate(user, auth.id, connection.id, "project-a", target["target_id"], None)
    assert caught.value.code == "endpoint_not_allowed"
    with pytest.raises(OpenStackError) as caught:
        service.create_private_connection(
            user,
            auth.id,
            connection.id,
            "project-a",
            OpenStackPrivateConnectionCreate(
                connection_name="Project A",
                target_id=target["target_id"],
                access_manager=False,
                access_browser=True,
            ),
        )
    assert caught.value.code == "endpoint_not_allowed"


def test_removed_managed_endpoint_makes_project_available_for_reactivation(db_session, setup_cloud):
    user, target, cloud = setup_cloud
    cloud.managed_endpoints_only = True
    endpoint = StorageEndpoint(
        name="Managed S3", endpoint_url=target["endpoint_url"], region=target["region_id"],
        provider="ceph", features=persisted_endpoint_features(),
    )
    db_session.add(endpoint)
    db_session.commit()
    service, user, auth, _, context_id = connect(db_session, setup_cloud)
    assert [row.id for row in service.catalogue(user, auth.id)] == [context_id]
    assert service.workspace_context_count(user, auth.id) == 1
    assert service.project_options(user, auth.id).model_dump() == {"options": [], "warnings": []}

    db_session.delete(endpoint)
    db_session.commit()

    assert service.catalogue(user, auth.id) == []
    assert service.workspace_context_count(user, auth.id) == 1
    assert [row.project_id for row in service.project_options(user, auth.id).options] == ["project-a"]
    access = ExecutionContextCatalogService(db_session, auth.id).workspace_access(user)
    assert access.manager.available and access.manager.context_count == 1
    assert access.browser.available and access.browser.context_count == 1
    with pytest.raises(OpenStackError) as caught:
        service.resolve(user, auth.id, context_id)
    assert caught.value.code == "endpoint_not_allowed"

    db_session.add(StorageEndpoint(
        name="Managed again", endpoint_url=target["endpoint_url"], region=target["region_id"],
        provider="ceph", features=persisted_endpoint_features(),
    ))
    db_session.commit()
    assert [row.id for row in service.catalogue(user, auth.id)] == [context_id]
    assert service.workspace_context_count(user, auth.id) == 1
    assert service.project_options(user, auth.id).model_dump() == {"options": [], "warnings": []}


@pytest.mark.parametrize("field", ["access_manager", "access_browser"])
def test_private_connection_import_requires_explicit_workspace_access(field):
    payload = {
        "connection_name": "Project A",
        "target_id": "target-a",
        "access_manager": False,
        "access_browser": True,
    }

    missing = dict(payload)
    missing.pop(field)
    with pytest.raises(ValidationError):
        OpenStackPrivateConnectionCreate.model_validate(missing)

    null_value = {**payload, field: None}
    with pytest.raises(ValidationError):
        OpenStackPrivateConnectionCreate.model_validate(null_value)


def test_context_is_explicit_private_session_bound_and_secrets_are_encrypted(db_session, setup_cloud):
    service, user, auth, connection, ctx = connect(db_session, setup_cloud)
    execution = service.resolve(user, auth.id, ctx)
    assert execution.context_kind == "openstack_project"
    assert execution.source_account is execution.source_connection is None
    assert execution.rgw_account_id is execution.rgw_user_uid is execution.rgw_tenant is None
    assert execution.execution_auth_session_id == auth.id
    assert execution.access_key == "EC2-ACCESS"
    assert execution.secret_key == "PRIVATE-EC2-SECRET"
    assert not browser_sts_enabled(execution)
    catalog = ExecutionContextCatalogService(db_session, auth.id)
    for workspace in ("browser", "manager"):
        rows = catalog.list_contexts(user, workspace=workspace)
        assert [row.id for row in rows] == [ctx]
        serialized = json.dumps([row.model_dump() for row in rows])
        assert "PRIVATE-" not in serialized
        assert rows[0].capabilities.admin_api_capable is False
        assert rows[0].storage_endpoint_capabilities["sts"] is False
    assert catalog.workspace_access(user).browser.available
    assert catalog.workspace_access(user).manager.available
    assert not catalog.workspace_access(user).portal.available
    user.can_access_storage_ops = True
    db_session.commit()
    assert catalog.workspace_access(user).storage_ops.context_count == 0
    assert not catalog.workspace_access(user).storage_ops.available
    raw = db_session.execute(text("select secret_key from openstack_project_credentials")).scalar_one()
    assert "PRIVATE-EC2-SECRET" not in raw
    assert "PRIVATE-KEYSTONE-TOKEN" not in db_session.execute(text("select token from openstack_sessions")).scalar_one()


def test_credential_rotation_reencrypts_openstack_tokens_and_keys(db_session, setup_cloud, monkeypatch):
    from app.core.security import clear_credential_keys_override, decrypt_secret, set_credential_keys_override
    from app.scripts import rotate_credential_keys

    connect(db_session, setup_cloud)
    monkeypatch.setattr(rotate_credential_keys, "SessionLocal", sessionmaker(bind=db_session.bind))
    assert rotate_credential_keys.rotate_credentials(new_key="openstack-test-rotation") == 2
    set_credential_keys_override(["openstack-test-rotation"])
    try:
        db_session.rollback()
        token = db_session.execute(text("select token from openstack_sessions")).scalar_one()
        secret = db_session.execute(text("select secret_key from openstack_project_credentials")).scalar_one()
        assert decrypt_secret(token) == "PRIVATE-KEYSTONE-TOKEN"
        assert decrypt_secret(secret) == "PRIVATE-EC2-SECRET"
    finally:
        clear_credential_keys_override()


def test_other_session_other_user_and_bearer_catalog_cannot_reuse_credentials(db_session, setup_cloud):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    second, _ = authenticated(db_session, user)
    assert service.catalogue(user, None) == []
    assert service.catalogue(user, second.id) == []
    with pytest.raises(OpenStackError, match="Reconnect"):
        service.resolve(user, second.id, ctx)
    other = User(email="other@example.test", hashed_password="x", role="ui_user", is_active=True)
    db_session.add(other); db_session.commit()
    other_auth, _ = authenticated(db_session, other)
    with pytest.raises(OpenStackError) as caught:
        service.resolve(other, other_auth.id, ctx)
    assert caught.value.status == 404
    first = service.resolve(user, auth.id, ctx)
    first.execution_auth_session_id = second.id
    assert s3_execution_cache_key(first) != s3_execution_cache_key(service.resolve(user, auth.id, ctx))


@pytest.mark.parametrize("invalidated_by", ["revocation", "idle", "absolute", "version", "inactive"])
def test_ui_and_openstack_session_validation_share_invalidation_rules(db_session, setup_cloud, invalidated_by):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    auth_id = auth.id
    now = utcnow()
    if invalidated_by == "revocation":
        auth.revoked_at = now
    elif invalidated_by == "idle":
        auth.idle_expires_at = now
    elif invalidated_by == "absolute":
        auth.absolute_expires_at = now
    elif invalidated_by == "version":
        user.auth_version += 1
    else:
        user.is_active = False
    db_session.commit()
    before_activity = auth.last_activity_at
    before_idle_expiry = auth.idle_expires_at
    before_revocation = auth.revoked_at

    assert service.catalogue(user, auth_id) == []
    with pytest.raises(OpenStackError, match="no longer active"):
        service.resolve(user, auth_id, ctx)
    db_session.refresh(auth)
    assert auth.last_activity_at == before_activity
    assert auth.idle_expires_at == before_idle_expiry
    assert auth.revoked_at == before_revocation

    with pytest.raises(AuthSessionError, match="Session expired or invalid"):
        AuthSessionService(db_session).validate_access(auth_id, expected_type="ui_access")


def test_endpoint_service_identities_never_enrich_or_administer_openstack_contexts(db_session, setup_cloud, monkeypatch):
    from app.services.bucket_quota_service import BucketQuotaService
    from app.services.buckets_service import BucketsService
    from app.services.rgw_principal_scope import resolve_target_admin_uid
    from app.services.rgw_supervision import get_supervision_credentials

    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    endpoint = StorageEndpoint(
        name="Managed S3",
        endpoint_url="https://s3.example.test",
        region="region-a",
        provider="ceph",
        features=persisted_endpoint_features(),
    )
    db_session.add(endpoint)
    db_session.commit()
    execution = service.resolve(user, auth.id, ctx)
    assert execution.storage_endpoint_id == endpoint.id
    # Even unrelated endpoint identities or accidental RGW metadata must not
    # turn an associated OpenStack project into a managed Ceph identity.
    execution.rgw_user_uid = "must-not-be-used"
    execution.rgw_account_id = "RGW99999999999999999"
    acquire = Mock(side_effect=AssertionError("Endpoint service credentials must not be acquired"))
    monkeypatch.setattr("app.services.buckets_service.get_endpoint_runtime_rgw_client", acquire)
    monkeypatch.setattr("app.services.bucket_quota_service.get_endpoint_admin_rgw_client", acquire)
    monkeypatch.setattr("app.services.rgw_supervision._supervision_credentials_from_endpoint", acquire)
    assert resolve_target_admin_uid(execution) is None
    assert BucketsService()._admin_bucket_list(execution) == []
    assert get_supervision_credentials(execution) is None
    with pytest.raises(RuntimeError, match="OpenStack"):
        BucketsService()._rgw_runtime_for_context(execution)
    with pytest.raises(RuntimeError, match="OpenStack"):
        BucketQuotaService()._rgw_bucket_quota_admin_for_context(execution)
    acquire.assert_not_called()


@pytest.mark.parametrize("revoke", ["one", "all", "family", "expired", "disconnect", "forget", "cloud"])
def test_every_revocation_path_erases_secrets(db_session, setup_cloud, revoke):
    service, user, auth, connection, ctx, credentials = _connect(db_session, setup_cloud)
    sessions = AuthSessionService(db_session)
    if revoke == "one": sessions.revoke_session(auth.id, "test")
    elif revoke == "all": sessions.revoke_all_for_user(user, "test")
    elif revoke == "family": sessions.revoke_by_refresh_token(credentials.refresh_token, "test")
    elif revoke == "expired":
        auth.idle_expires_at = utcnow() - timedelta(seconds=1); db_session.commit(); sessions.cleanup_expired()
    elif revoke == "disconnect": service.disconnect(user, auth.id, connection.id)
    elif revoke == "forget": service.disconnect(user, auth.id, connection.id, forget=True)
    else:
        user, _, cloud = setup_cloud
        service.save_cloud(OpenStackCloudWrite(name=cloud.name, auth_url=cloud.auth_url, enabled=False), cloud.id)
        db_session.commit()
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None
    assert not db_session.scalars(select(OpenStackSession.token)).all() or all(token is None for token in db_session.scalars(select(OpenStackSession.token)).all())
    assert service.catalogue(user, auth.id) == []


def test_group_admission_and_revocation_use_current_database(db_session, setup_cloud):
    service, user, auth, connection, ctx = connect(db_session, setup_cloud)
    cloud = setup_cloud[2]
    group = UiGroup(name="Team")
    db_session.add(group); db_session.flush()
    cloud.users = []; cloud.groups = [group]
    db_session.add(UserUiGroup(user_id=user.id, group_id=group.id)); db_session.commit()
    assert service.resolve(user, auth.id, ctx)
    db_session.delete(db_session.scalar(select(UserUiGroup))); db_session.commit()
    assert service.catalogue(user, auth.id) == []
    with pytest.raises(OpenStackError): service.resolve(user, auth.id, ctx)


def test_expired_revalidation_fails_closed_and_never_switches_key(db_session, setup_cloud, monkeypatch):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    credential = db_session.scalar(select(OpenStackProjectCredential))
    credential.validated_at = utcnow() - timedelta(seconds=61); db_session.commit()
    monkeypatch.setattr(KeystoneClient, "project_access", Mock(side_effect=OpenStackError("provider_unavailable", "Unavailable", 502)))
    with pytest.raises(OpenStackError) as caught: service.resolve(user, auth.id, ctx)
    assert caught.value.status == 502
    monkeypatch.setattr(KeystoneClient, "project_access", lambda *args: {
        "targets": [setup_cloud[1].copy()],
        "credentials": [{"access": "OTHER", "secret": "other", "expires_at": utcnow() + timedelta(minutes=10)}],
    })
    with pytest.raises(OpenStackError): service.resolve(user, auth.id, ctx)
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None


def test_revalidation_delete_retries_sqlite_busy_without_repeating_keystone(
    db_session, setup_cloud, monkeypatch
):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    credential = db_session.scalar(select(OpenStackProjectCredential))
    credential.validated_at = utcnow() - timedelta(seconds=61)
    db_session.commit()
    access_calls = 0

    def project_access(_client, identity, _project):
        nonlocal access_calls
        access_calls += 1
        return {
            "targets": [setup_cloud[1].copy()],
            "credentials": [
                {
                    "access": "OTHER",
                    "secret": "other",
                    "expires_at": identity.expires_at,
                }
            ],
        }

    monkeypatch.setattr(KeystoneClient, "project_access", project_access)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "DELETE FROM openstack_project_credentials"
    ) as matching_statements:
        with pytest.raises(OpenStackError, match="EC2 credential changed"):
            service.resolve(user, auth.id, ctx)

    assert access_calls == 1
    assert len(matching_statements) == 2
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None


def test_revalidation_update_retries_sqlite_busy_without_repeating_keystone(
    db_session, setup_cloud, monkeypatch
):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    credential = db_session.scalar(select(OpenStackProjectCredential))
    credential.validated_at = utcnow() - timedelta(seconds=61)
    db_session.commit()
    access_calls = 0

    def project_access(_client, identity, _project):
        nonlocal access_calls
        access_calls += 1
        return {
            "targets": [setup_cloud[1].copy()],
            "credentials": [
                {
                    "access": "EC2-ACCESS",
                    "secret": "PRIVATE-EC2-SECRET",
                    "expires_at": identity.expires_at,
                }
            ],
        }

    monkeypatch.setattr(KeystoneClient, "project_access", project_access)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE openstack_project_credentials SET"
    ) as matching_statements:
        execution = service.resolve(user, auth.id, ctx)

    assert execution.access_key == "EC2-ACCESS"
    assert access_calls == 1
    assert len(matching_statements) == 2


def test_key_selection_and_catalog_target_are_explicit(db_session, setup_cloud, monkeypatch):
    service, user, auth, connection, _ = connect(db_session, setup_cloud)
    monkeypatch.setattr(KeystoneClient, "project_access", lambda self, identity, project: {
        "targets": [setup_cloud[1].copy()],
        "credentials": [
            {"access": key, "secret": key, "expires_at": identity.expires_at} for key in ("A", "B")
        ],
    })
    with pytest.raises(OpenStackError) as caught: service.activate(user, auth.id, connection.id, "project-a", setup_cloud[1]["target_id"], None)
    assert caught.value.code == "credential_selection_required"
    with pytest.raises(OpenStackError): service.activate(user, auth.id, connection.id, "project-a", "missing-target", "A")
    with pytest.raises(OpenStackError): service.activate(user, auth.id, connection.id, "different-project", setup_cloud[1]["target_id"], "A")
    assert service.activate(user, auth.id, connection.id, "project-a", setup_cloud[1]["target_id"], "B").startswith("os-")


def test_logout_during_authentication_cannot_restore_token(db_session, setup_cloud, monkeypatch):
    user, _, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    def authenticate(*args):
        AuthSessionService(db_session).revoke_session(auth.id, "test")
        return KeystoneIdentity("late-token", "ks-user", "Name", utcnow() + timedelta(minutes=10))
    monkeypatch.setattr(KeystoneClient, "authenticate", authenticate)
    with pytest.raises(OpenStackError):
        OpenStackService(db_session).authenticate(user, auth.id, OpenStackAuthenticate(cloud_id=cloud.id, method="token", token="supplied"))
    assert db_session.scalar(select(OpenStackSession.id)) is None


def test_cloud_configuration_change_during_authentication_cannot_restore_token(db_session, setup_cloud, monkeypatch):
    user, _, cloud = setup_cloud
    auth, _ = authenticated(db_session, user)
    def authenticate(*args):
        OpenStackService(db_session).save_cloud(OpenStackCloudWrite(name=cloud.name, auth_url=cloud.auth_url, enabled=True), cloud.id)
        db_session.commit()
        return KeystoneIdentity("late-token", "ks-user", "Name", utcnow() + timedelta(minutes=10))
    monkeypatch.setattr(KeystoneClient, "authenticate", authenticate)
    with pytest.raises(OpenStackError) as caught:
        OpenStackService(db_session).authenticate(user, auth.id, OpenStackAuthenticate(cloud_id=cloud.id, method="token", token="supplied"))
    assert caught.value.code == "configuration_changed"
    assert db_session.scalar(select(OpenStackSession.id)) is None


def test_openstack_all_users_group_grants_implicit_access(db_session):
    cloud = OpenStackService(db_session).save_cloud(OpenStackCloudWrite(
        name="Global Cloud",
        auth_url="https://global-identity.example.test/v3",
        enabled=True,
    ))
    group = UiGroup(name="All users", system_key="all_users")
    eligible = User(
        email="implicit@example.test",
        hashed_password="x",
        role="ui_user",
        is_active=True,
    )
    inactive = User(
        email="inactive@example.test",
        hashed_password="x",
        role="ui_user",
        is_active=False,
    )
    ui_none = User(
        email="none@example.test",
        hashed_password="x",
        role="ui_none",
        is_active=True,
    )
    db_session.add_all([group, eligible, inactive, ui_none])
    db_session.flush()
    from app.db.openstack import cloud_groups

    db_session.execute(cloud_groups.insert().values(cloud_id=cloud.id, group_id=group.id))
    db_session.commit()

    service = EffectiveAccessService(db_session)
    openstack = OpenStackService(db_session)
    assert openstack.cloud(eligible, cloud.id) is cloud
    assert openstack.allowed_clouds(eligible) == [cloud]
    for denied in (inactive, ui_none):
        assert openstack.allowed_clouds(denied) == []
        with pytest.raises(OpenStackError) as caught:
            openstack.cloud(denied, cloud.id)
        assert caught.value.code == "cloud_not_found"
    assert db_session.scalar(
        select(UserUiGroup.id).where(
            UserUiGroup.user_id == eligible.id,
            UserUiGroup.group_id == group.id,
        )
    ) is None
    assert group.id in service.resolve_user(eligible).group_ids


def test_cloud_discovery_batches_direct_and_group_admission(db_session, setup_cloud):
    user, _, direct = setup_cloud
    member_group = UiGroup(name="Team")
    implicit_group = UiGroup(name="All users", system_key="all_users")
    unrelated_group = UiGroup(name="Other team")
    db_session.add_all([member_group, implicit_group, unrelated_group])
    db_session.flush()
    db_session.add(UserUiGroup(user_id=user.id, group_id=member_group.id))
    direct.groups = [member_group]
    clouds = [
        OpenStackCloud(name="A group", auth_url="https://group.example.test/v3", enabled=True, groups=[member_group]),
        OpenStackCloud(name="B implicit", auth_url="https://implicit.example.test/v3", enabled=True, groups=[implicit_group]),
        OpenStackCloud(name="Denied", auth_url="https://denied.example.test/v3", enabled=True, groups=[unrelated_group]),
        OpenStackCloud(name="Disabled", auth_url="https://disabled.example.test/v3", enabled=False, users=[user]),
    ]
    db_session.add_all(clouds)
    db_session.commit()
    allowed_ids = [clouds[0].id, clouds[1].id, direct.id]
    denied_ids = [clouds[2].id, clouds[3].id]
    user_id = user.id
    db_session.expunge_all()
    user = db_session.get(User, user_id)
    service = OpenStackService(db_session)
    admission_queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and (
            "openstack_cloud_users" in statement or "openstack_cloud_groups" in statement
        ):
            admission_queries.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        assert [cloud.id for cloud in service.allowed_clouds(user)] == allowed_ids
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)
    assert len(admission_queries) == 1, admission_queries
    for cloud_id in allowed_ids:
        assert service.cloud(user, cloud_id).id == cloud_id
    for cloud_id in denied_ids:
        with pytest.raises(OpenStackError) as caught:
            service.cloud(user, cloud_id)
        assert caught.value.code == "cloud_not_found"


def test_removing_direct_openstack_access_invalidates_session(db_session, setup_cloud):
    service, user, _, _, _ = connect(db_session, setup_cloud)
    session = db_session.scalar(select(OpenStackSession))
    assert session is not None and session.token is not None

    cloud = setup_cloud[2]
    UserAssociationsService(db_session).set_openstack_cloud_links(user, [cloud.id, cloud.id])
    db_session.commit()
    db_session.refresh(session)
    assert session.token is not None

    UserAssociationsService(db_session).set_openstack_cloud_links(user, [])
    db_session.commit()
    db_session.refresh(session)

    assert session.token is None


@pytest.mark.parametrize("membership_owner", ["user", "group"])
def test_changing_openstack_group_membership_invalidates_session(
    db_session,
    setup_cloud,
    membership_owner,
):
    from app.db.openstack import cloud_groups
    from app.models.ui_group import UiGroupUpdate
    from app.services.ui_groups_service import UiGroupsService

    user, _, cloud = setup_cloud
    group = UiGroup(name=f"OpenStack {membership_owner} membership")
    db_session.add(group)
    db_session.flush()
    db_session.add(UserUiGroup(user_id=user.id, group_id=group.id))
    db_session.execute(
        cloud_groups.insert().values(cloud_id=cloud.id, group_id=group.id)
    )
    db_session.commit()

    connect(db_session, setup_cloud)
    session = db_session.scalar(select(OpenStackSession))
    assert session is not None and session.token is not None

    if membership_owner == "user":
        UserAssociationsService(db_session).set_group_links(user, [])
        db_session.commit()
    else:
        UiGroupsService(db_session).update_group(
            group.id,
            UiGroupUpdate(user_ids=[]),
        )
    db_session.refresh(session)

    assert session.token is None


def test_changing_group_openstack_cloud_links_invalidates_member_session(
    db_session,
    setup_cloud,
):
    from app.db.openstack import cloud_groups
    from app.models.ui_group import UiGroupUpdate
    from app.services.ui_groups_service import UiGroupsService

    user, _, cloud = setup_cloud
    group = UiGroup(name="OpenStack cloud membership")
    db_session.add(group)
    db_session.flush()
    db_session.add(UserUiGroup(user_id=user.id, group_id=group.id))
    db_session.commit()

    connect(db_session, setup_cloud)
    session = db_session.scalar(select(OpenStackSession))
    assert session is not None and session.token is not None

    UiGroupsService(db_session).update_group(
        group.id,
        UiGroupUpdate(openstack_cloud_ids=[cloud.id]),
    )
    db_session.refresh(session)

    assert session.token is None
    assert db_session.scalar(
        select(cloud_groups.c.cloud_id).where(
            cloud_groups.c.group_id == group.id,
            cloud_groups.c.cloud_id == cloud.id,
        )
    ) == cloud.id


def test_catalog_target_change_requires_explicit_reactivation(db_session, setup_cloud, monkeypatch):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    credential = db_session.scalar(select(OpenStackProjectCredential))
    credential.validated_at = utcnow() - timedelta(seconds=61)
    db_session.commit()
    changed = {**setup_cloud[1], "endpoint_url": "https://moved-s3.example.test"}
    monkeypatch.setattr(KeystoneClient, "project_access", lambda self, identity, project: {
        "targets": [changed],
        "credentials": [{
            "access": "EC2-ACCESS", "secret": "PRIVATE-EC2-SECRET", "expires_at": identity.expires_at,
        }],
    })
    with pytest.raises(OpenStackError) as caught:
        service.resolve(user, auth.id, ctx)
    assert caught.value.code == "reauthentication_required"
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None


@pytest.mark.parametrize("revoke", ["family", "one", "all"])
def test_ui_revocation_precedes_erasure_and_blocks_late_authentication(db_session, setup_cloud, monkeypatch, revoke):
    from app.services.openstack_sessions import erase_openstack_sessions

    _service, user, auth, _, _, credentials = _connect(db_session, setup_cloud)
    user_id = int(user.id)
    auth_id = str(auth.id)
    cloud_id = int(setup_cloud[2].id)

    def erase_after_revocation(db, auth_ids):
        late_user = db.get(User, user_id)
        assert late_user is not None
        with pytest.raises(OpenStackError, match="no longer active"):
            OpenStackService(db).authenticate(late_user, auth_id, OpenStackAuthenticate(
                cloud_id=cloud_id, method="token", token="late-token",
            ))
        erase_openstack_sessions(db, auth_ids)
    monkeypatch.setattr("app.services.auth_session_service.erase_openstack_sessions", erase_after_revocation)
    sessions = AuthSessionService(db_session)
    if revoke == "family":
        sessions.revoke_by_refresh_token(credentials.refresh_token, "refresh_replay")
    elif revoke == "one":
        sessions.revoke_session(auth_id, "test")
    else:
        sessions.revoke_all_for_user(user, "test")
    assert db_session.scalar(select(OpenStackSession.token)) is None
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None


def test_long_running_guard_stops_after_logout_and_migration_resolves_same_session(db_session, setup_cloud):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    execution = service.resolve(user, auth.id, ctx)
    execution.access_validator()
    from app.services.bucket_migration_service import BucketMigrationService
    from app.services.effective_access_service import EffectiveAccessService
    assert ctx in EffectiveAccessService(db_session).build_bucket_migration_scope(user, auth_session_id=auth.id).allowed_context_ids
    migration = BucketMigrationService(db_session, execution_auth_session_id=auth.id)
    assert migration._context_to_execution_context(ctx).execution_auth_session_id == auth.id
    AuthSessionService(db_session).revoke_session(auth.id, "test")
    with pytest.raises(OpenStackError): execution.access_validator()
    with pytest.raises(OpenStackError): migration._context_to_execution_context(ctx)
    assert ctx not in EffectiveAccessService(db_session).build_bucket_migration_scope(user, auth_session_id=auth.id).allowed_context_ids


@pytest.mark.parametrize(
    ("command", "status", "item_status", "workflow_field", "queued_state"),
    [
        ("request_precheck", "draft", "pending", "preparation_status", "checking"),
        ("start_migration", "draft", "pending", "status", "queued"),
        ("resume_migration", "paused", "paused", "status", "queued"),
        ("continue_after_presync", "awaiting_cutover", "awaiting_cutover", "status", "queued"),
        ("retry_item", "failed", "failed", "status", "queued"),
        ("retry_failed_items", "failed", "failed", "status", "queued"),
        ("request_maintenance", "completed", "completed", "maintenance_status", "queued"),
    ],
)
def test_migration_commands_bind_reconnected_openstack_session(
    db_session, setup_cloud, command, status, item_status, workflow_field, queued_state,
):
    from app.db import BucketMigration, BucketMigrationItem
    from app.services.bucket_migration_service import BucketMigrationService
    from app.services.bucket_migration.runtime import build_bucket_migration_service
    from app.services.effective_access_service import EffectiveAccessService

    _, user, original, _, ctx = connect(db_session, setup_cloud)
    migration = BucketMigration(
        source_context_id=ctx,
        target_context_id=ctx,
        created_by_user_id=user.id,
        execution_auth_session_id=original.id,
        status=status,
        preparation_status="ready" if command == "start_migration" else "unverified",
        precheck_checked_at=utcnow() if command == "start_migration" else None,
    )
    item = BucketMigrationItem(
        source_bucket="source",
        target_bucket="target",
        status=item_status,
        execution_strategy="current_only",
        read_only_applied=command == "request_maintenance",
    )
    migration.items.append(item)
    db_session.add(migration)
    db_session.commit()
    migration_id, item_id = migration.id, item.id
    AuthSessionService(db_session).revoke_session(original.id, "test")
    _, _, replacement, _, reconnected_ctx = connect(db_session, setup_cloud)
    assert reconnected_ctx == ctx
    replacement_id = replacement.id

    scope = EffectiveAccessService(db_session).build_bucket_migration_scope(user, auth_session_id=replacement_id)
    service = build_bucket_migration_service(db_session, scope)
    service._precheck_can_list_bucket = Mock()
    service._inspector.inspect_bucket_state = Mock(return_value={})
    service._precheck_bucket_exists = Mock(return_value=False)
    args = {
        "start_migration": {"configuration_revision": 1},
        "continue_after_presync": {"confirmed": True},
        "retry_item": {"item_id": item_id},
        "request_maintenance": {"operation": "restore_access", "confirmed": True},
    }
    with fail_next_sqlite_statement_with_busy_snapshot(db_session, "UPDATE bucket_migrations"):
        getattr(service, command)(migration_id, **args.get(command, {}))

    queued = service.get_migration(migration_id)
    assert getattr(queued, workflow_field) == queued_state
    assert queued.execution_auth_session_id == replacement_id
    worker = BucketMigrationService(db_session)
    worker._assert_migration_creator_access(worker.get_migration(migration_id))
    assert worker._context_to_execution_context(ctx).execution_auth_session_id == replacement_id


def test_migration_scope_filters_expired_openstack_credentials_without_session_cleanup(db_session, setup_cloud):
    from app.services.effective_access_service import EffectiveAccessService

    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    credential = db_session.scalar(select(OpenStackProjectCredential))
    credential.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()
    credential_id = credential.id

    scope = EffectiveAccessService(db_session).build_bucket_migration_scope(user, auth_session_id=auth.id)
    assert ctx not in scope.allowed_context_ids
    assert db_session.get(OpenStackProjectCredential, credential_id) is not None

    assert service.catalogue(user, auth.id) == []
    assert db_session.get(OpenStackProjectCredential, credential_id) is None


def test_kill_switch_blocks_routes_catalogues_and_running_executors_without_deleting_configuration(
    client,
    db_session,
    setup_cloud,
):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    execution = service.resolve(user, auth.id, ctx)
    execution.access_validator()

    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.openstack_enabled = False
    app_settings_service.save_app_settings_for_db(db_session, settings)

    assert service.allowed_clouds(user) == []
    assert service.catalogue(user, auth.id) == []
    access = ExecutionContextCatalogService(db_session, auth.id).workspace_access(user)
    assert access.openstack_connect_available is False
    assert access.manager.context_count == 0
    assert access.browser.context_count == 0
    with pytest.raises(OpenStackError) as caught:
        service.resolve(user, auth.id, ctx)
    assert caught.value.code == "feature_disabled"
    with pytest.raises(OpenStackError) as caught:
        execution.access_validator()
    assert caught.value.code == "feature_disabled"
    with pytest.raises(OpenStackError) as caught:
        UserAssociationsService(db_session).set_openstack_cloud_links(user, [])
    assert caught.value.code == "feature_disabled"
    with pytest.raises(OpenStackError) as caught:
        service.save_cloud(OpenStackCloudWrite(name="Blocked", auth_url="https://blocked.example.test/v3"))
    assert caught.value.code == "feature_disabled"

    authenticate_ui_client(client, db_session, user)
    assert client.get("/api/me/openstack/clouds").status_code == 403
    assert client.get("/api/manager/context", params={"context_id": ctx}).status_code == 403

    assert db_session.scalar(select(OpenStackCloud.id)) is not None
    assert db_session.scalar(select(OpenStackSession.token)) is not None
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is not None


def test_running_executor_is_invalidated_after_reauthentication(db_session, setup_cloud):
    service, user, auth, connection, ctx = connect(db_session, setup_cloud)
    original = service.resolve(user, auth.id, ctx)
    original_fingerprint = s3_execution_cache_key(original)
    original.access_validator()
    service.disconnect(user, auth.id, connection.id)
    connection = service.authenticate(user, auth.id, OpenStackAuthenticate(
        cloud_id=setup_cloud[2].id, method="token", token="new-authentication",
    ))
    next_ctx = service.activate(user, auth.id, connection.id, "project-a", setup_cloud[1]["target_id"], None)
    assert next_ctx == ctx
    assert s3_execution_cache_key(service.resolve(user, auth.id, next_ctx)) != original_fingerprint
    with pytest.raises(OpenStackError, match="restart"):
        original.access_validator()


def test_region_activation_preserves_existing_context_until_navigation(db_session, setup_cloud, monkeypatch):
    service, user, auth, connection, ctx = connect(db_session, setup_cloud)
    original = service.resolve(user, auth.id, ctx)
    original_fingerprint = s3_execution_cache_key(original)
    original.access_validator()
    region_b = {
        **setup_cloud[1],
        "target_id": "catalog-s3-region-b",
        "region_id": "region-b",
        "endpoint_url": "https://s3-b.example.test",
    }
    monkeypatch.setattr(KeystoneClient, "project_access", lambda self, identity, project: {
        "targets": [setup_cloud[1].copy(), region_b],
        "credentials": [{
            "access": "EC2-ACCESS", "secret": "PRIVATE-EC2-SECRET", "expires_at": identity.expires_at,
        }],
    })

    next_ctx = service.activate(user, auth.id, connection.id, "project-a", region_b["target_id"], None)

    assert next_ctx != ctx
    assert s3_execution_cache_key(service.resolve(user, auth.id, next_ctx)) != original_fingerprint
    assert s3_execution_cache_key(service.resolve(user, auth.id, ctx)) == original_fingerprint
    credentials = db_session.scalars(select(OpenStackProjectCredential)).all()
    assert len(credentials) == 2
    original.access_validator()


def test_cloud_expiration_erases_secrets_on_access(db_session, setup_cloud):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    session = db_session.scalar(select(OpenStackSession))
    session.expires_at = utcnow() - timedelta(seconds=1); db_session.commit()
    with pytest.raises(OpenStackError): service.resolve(user, auth.id, ctx)
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None
    assert db_session.scalar(select(OpenStackSession.token)) is None


@pytest.mark.parametrize("cleanup", ["disconnect", "revocation", "access", "catalogue", "scheduled"])
def test_session_secret_erasure_preserves_other_ui_sessions(db_session, setup_cloud, cleanup):
    service, user, auth, connection, ctx = connect(db_session, setup_cloud)
    _, _, other_auth, other_connection, other_ctx = connect(db_session, setup_cloud)
    assert other_connection.id == connection.id
    assert other_ctx == ctx
    sessions = {
        row.auth_session_id: row
        for row in db_session.scalars(select(OpenStackSession))
    }
    session_id = sessions[auth.id].id
    other_session_id = sessions[other_auth.id].id
    if cleanup in {"access", "catalogue", "scheduled"}:
        sessions[auth.id].expires_at = utcnow() - timedelta(seconds=1)
        db_session.commit()
        if cleanup == "access":
            with pytest.raises(OpenStackError, match="Reconnect"):
                service.resolve(user, auth.id, ctx)
        elif cleanup == "catalogue":
            assert service.catalogue(user, auth.id) == []
        else:
            AuthSessionService(db_session).cleanup_expired()
    elif cleanup == "disconnect":
        service.disconnect(user, auth.id, connection.id)
    else:
        AuthSessionService(db_session).revoke_session(auth.id, "test")

    assert db_session.get(OpenStackSession, session_id, populate_existing=True).token is None
    assert db_session.scalar(select(OpenStackProjectCredential.id).where(
        OpenStackProjectCredential.session_id == session_id
    )) is None
    assert db_session.get(OpenStackSession, other_session_id, populate_existing=True).token is not None
    assert service.resolve(user, other_auth.id, other_ctx).secret_key == "PRIVATE-EC2-SECRET"


def test_cloud_expiration_cleanup_retries_sqlite_busy(db_session, setup_cloud):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    session = db_session.scalar(select(OpenStackSession))
    session.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE openstack_sessions SET token="
    ) as matching_statements:
        with pytest.raises(OpenStackError):
            service.resolve(user, auth.id, ctx)

    assert len(matching_statements) == 2
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None
    assert db_session.scalar(select(OpenStackSession.token)) is None


@pytest.mark.parametrize("cleanup", ["access", "catalogue", "scheduled"])
def test_project_credential_expiration_erases_secret_without_ending_ui_session(db_session, setup_cloud, cleanup):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    credential = db_session.scalar(select(OpenStackProjectCredential))
    credential.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()
    if cleanup == "scheduled":
        AuthSessionService(db_session).cleanup_expired()
    elif cleanup == "catalogue":
        assert service.catalogue(user, auth.id) == []
    else:
        with pytest.raises(OpenStackError, match="Reconnect"):
            service.resolve(user, auth.id, ctx)
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None
    assert db_session.get(AuthSession, auth.id).revoked_at is None
    assert db_session.scalar(select(OpenStackSession.token)) is not None


def test_project_credential_expiration_cleanup_retries_sqlite_busy(
    db_session, setup_cloud
):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    credential = db_session.scalar(select(OpenStackProjectCredential))
    credential.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "DELETE FROM openstack_project_credentials"
    ) as matching_statements:
        with pytest.raises(OpenStackError, match="Reconnect"):
            service.resolve(user, auth.id, ctx)

    assert len(matching_statements) == 2
    assert db_session.scalar(select(OpenStackProjectCredential.id)) is None
    assert db_session.get(AuthSession, auth.id).revoked_at is None
    assert db_session.scalar(select(OpenStackSession.token)) is not None


@pytest.mark.parametrize("multipart", [True, False])
def test_presigned_urls_are_bounded_and_rejected_after_logout_or_expiration(db_session, setup_cloud, monkeypatch, multipart):
    from app.models.browser import PresignRequest, PresignPartRequest
    from app.services.browser_service import BrowserService

    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    execution = service.resolve(user, auth.id, ctx)
    execution.credential_expires_at = utcnow() + timedelta(seconds=40)
    browser = BrowserService()
    client = Mock()
    client.generate_presigned_url.return_value = "https://s3.example.test/fixture"
    monkeypatch.setattr(browser, "_client", lambda *args, **kwargs: client)
    def presign():
        if multipart:
            return browser.presign_part("bucket", execution, PresignPartRequest(key="fixture", upload_id="upload", part_number=1))
        return browser.presign("bucket", execution, PresignRequest(key="fixture", operation="get_object"))
    assert 0 < presign().expires_in <= 40
    assert client.generate_presigned_url.call_args.kwargs["ExpiresIn"] <= 40
    client.generate_presigned_url.reset_mock()
    AuthSessionService(db_session).revoke_session(auth.id, "test")
    with pytest.raises(OpenStackError):
        presign()
    client.generate_presigned_url.assert_not_called()
    execution.credential_expires_at = utcnow() - timedelta(seconds=1)
    with pytest.raises(OpenStackError) as caught:
        presign()
    assert caught.value.code == "reauthentication_required"


def test_routes_return_metadata_only_and_resolve_both_workspaces(client, db_session, setup_cloud, monkeypatch):
    user, target, cloud = setup_cloud
    credentials = authenticate_ui_client(client, db_session, user)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    response = client.post("/api/me/openstack/connections", json={"cloud_id": cloud.id, "method": "password", "username": "p", "password": "secret"}, headers=headers)
    assert response.status_code == 200, response.text
    connection_id = response.json()["id"]
    assert "PRIVATE-" not in response.text
    connection_list = client.get("/api/me/openstack/connections")
    assert connection_list.status_code == 200, connection_list.text
    assert connection_list.json() == [response.json()]
    project_options = client.get("/api/me/openstack/project-options")
    assert project_options.status_code == 200, project_options.text
    assert project_options.json() == {
        "options": [{
            "connection_id": connection_id,
            "cloud_id": cloud.id,
            "cloud_name": "Cloud A",
            "identity_name": "Person",
            "keystone_user_id": "keystone-user",
            "project_id": "project-a",
            "project_name": "Project A",
            "project_domain_id": "domain-a",
        }],
        "warnings": [],
    }
    access = client.get(f"/api/me/openstack/connections/{connection_id}/projects/project-a/access")
    assert access.status_code == 200, access.text
    assert access.json() == {
        "targets": [{
            **target,
            "storage_endpoint_id": None,
            "storage_endpoint_name": None,
            "allowed": True,
        }],
        "access_keys": ["EC2-ACCESS"],
        "selected_access_key": None,
    }
    activation = client.post(f"/api/me/openstack/connections/{connection_id}/contexts", json={"project_id": "project-a", "target_id": target["target_id"]}, headers=headers)
    assert activation.status_code == 200, activation.text
    ctx = activation.json()["context_id"]
    for workspace in ("manager", "browser"):
        response = client.get("/api/me/execution-contexts", params={"workspace": workspace})
        assert response.status_code == 200, response.text
        assert response.json()[0]["id"] == ctx
        assert "PRIVATE-" not in response.text
    response = client.get("/api/manager/context", params={"context_id": ctx})
    assert response.status_code == 200, response.text
    assert response.json()["access_mode"] == "openstack_project"
    assert "manager_private_access_enabled" not in response.json()
    assert not response.json()["manager_stats_enabled"]
    assert not response.json()["manager_bucket_quota_enabled"]
    assert not response.json()["manager_ceph_keys_enabled"]
    list_buckets = Mock(return_value=[{"name": "project-fixture"}])
    monkeypatch.setattr("app.services.buckets_service.s3_client.list_buckets", list_buckets)
    response = client.get("/api/manager/buckets", params={"context_id": ctx})
    assert response.status_code == 200, response.text
    assert "project-fixture" in response.text
    assert list_buckets.call_args.kwargs["access_key"] == "EC2-ACCESS"
    assert list_buckets.call_args.kwargs["secret_key"] == "PRIVATE-EC2-SECRET"
    assert list_buckets.call_args.kwargs["endpoint"] == target["endpoint_url"]
    assert list_buckets.call_args.kwargs["region"] == target["region_id"]


def test_private_connection_import_is_durable_encrypted_and_metadata_only(client, db_session, setup_cloud, monkeypatch):
    user, target, cloud = setup_cloud
    user.can_create_manual_private_connections = True
    db_session.commit()
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *args: False,
    )
    credentials = authenticate_ui_client(client, db_session, user)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    response = client.post(
        "/api/me/openstack/connections",
        json={"cloud_id": cloud.id, "method": "password", "username": "p", "password": "secret"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    connection_id = response.json()["id"]

    projects = client.get(f"/api/me/openstack/connections/{connection_id}/projects")
    assert projects.status_code == 200, projects.text
    assert projects.json() == [{
        "project_id": "project-a",
        "project_name": "Project A",
        "project_domain_id": "domain-a",
    }]

    created = client.post(
        f"/api/me/openstack/connections/{connection_id}/projects/project-a/private-connections",
        json={
            "connection_name": "Project A durable",
            "target_id": target["target_id"],
            "access_browser": True,
            "access_manager": False,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert "PRIVATE-EC2-SECRET" not in created.text
    assert created.json()["name"] == "Project A durable"
    assert created.json()["region"] == "region-a"
    assert created.json()["endpoint_url"] == "https://s3.example.test"
    connection = db_session.scalar(select(DBS3Connection).where(DBS3Connection.id == created.json()["id"]))
    assert connection is not None
    assert connection.access_key_id == "EC2-ACCESS"
    assert connection.secret_access_key == "PRIVATE-EC2-SECRET"
    raw_secret = db_session.execute(
        text("select secret_access_key from s3_connections where id = :id"),
        {"id": connection.id},
    ).scalar_one()
    assert "PRIVATE-EC2-SECRET" not in raw_secret

    duplicate = client.post(
        f"/api/me/openstack/connections/{connection_id}/projects/project-a/private-connections",
        json={
            "connection_name": "Project A durable",
            "target_id": target["target_id"],
            "access_browser": True,
            "access_manager": False,
        },
        headers=headers,
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"] == "An S3 connection with this name already exists"

    disconnected = client.delete(
        f"/api/me/openstack/connections/{connection_id}/session",
        headers=headers,
    )
    assert disconnected.status_code == 204, disconnected.text
    assert db_session.get(DBS3Connection, connection.id) is not None
    private_connections = client.get("/api/connections")
    assert private_connections.status_code == 200, private_connections.text
    assert [item["id"] for item in private_connections.json()] == [connection.id]


def test_private_connection_import_requires_manual_creation_permission(client, db_session, setup_cloud):
    user, target, cloud = setup_cloud
    credentials = authenticate_ui_client(client, db_session, user)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    response = client.post(
        "/api/me/openstack/connections",
        json={"cloud_id": cloud.id, "method": "password", "username": "p", "password": "secret"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    connection_id = response.json()["id"]

    created = client.post(
        f"/api/me/openstack/connections/{connection_id}/projects/project-a/private-connections",
        json={
            "connection_name": "Denied",
            "target_id": target["target_id"],
            "access_browser": True,
            "access_manager": False,
        },
        headers=headers,
    )
    assert created.status_code == 403, created.text
    assert db_session.scalar(select(DBS3Connection.id)) is None


class FakeResponse:
    def __init__(self, payload, status=200, token=None):
        self.payload, self.status_code = payload, status
        self.headers = {"X-Subject-Token": token} if token else {}
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def iter_content(self, chunk_size): yield json.dumps(self.payload).encode()


def test_keystone_http_refuses_redirects_and_never_leaks_upstream_error(monkeypatch):
    monkeypatch.setattr("app.services.keystone_client.validate_outbound_url", lambda *args, **kwargs: None)
    request = Mock(return_value=FakeResponse({"error": "PRIVATE-ERROR"}, 302))
    monkeypatch.setattr("app.services.keystone_client.requests.request", request)
    with pytest.raises(OpenStackError) as caught: KeystoneClient("https://identity/v3").projects("PRIVATE-TOKEN")
    assert "PRIVATE" not in str(caught.value)
    assert request.call_args.kwargs["allow_redirects"] is False
    assert request.call_args.kwargs["verify"] is not False


def test_keystone_catalog_prefers_s3_and_public_per_region(monkeypatch):
    monkeypatch.setattr(
        "app.services.keystone_client.validate_openstack_catalog_s3_endpoint",
        lambda value: value.rstrip("/"),
    )
    catalog = [
        {
            "type": "object-store",
            "name": "Swift compatibility",
            "endpoints": [{
                "id": "object-region-c", "region_id": "region-c", "interface": "public",
                "url": "https://object.example.test",
            }],
        },
        {
            "type": "s3",
            "name": "S3 API",
            "endpoints": [
                {"id": "internal-a", "region_id": "region-a", "interface": "internal", "url": "https://internal-a.example.test"},
                {"id": "public-a", "region_id": "region-a", "interface": "public", "url": "https://public-a.example.test/"},
                {"id": "public-b", "region_id": "region-b", "interface": "public", "url": "https://public-b.example.test"},
            ],
        },
    ]

    assert KeystoneClient._catalog_targets(catalog) == [
        {
            "target_id": "public-a", "region_id": "region-a", "interface": "public",
            "service_type": "s3", "service_name": "S3 API", "endpoint_url": "https://public-a.example.test",
        },
        {
            "target_id": "public-b", "region_id": "region-b", "interface": "public",
            "service_type": "s3", "service_name": "S3 API", "endpoint_url": "https://public-b.example.test",
        },
    ]


def test_keystone_catalog_object_store_fallback_rejects_swift_paths(monkeypatch):
    monkeypatch.setattr(
        "app.services.keystone_client.validate_openstack_catalog_s3_endpoint",
        lambda value: value.rstrip("/"),
    )
    catalog = [{
        "type": "object-store",
        "name": "Object Storage",
        "endpoints": [
            {"id": "swift", "region_id": "swift-region", "interface": "public", "url": "https://object.example.test/v1/AUTH_project"},
            {"id": "direct", "region_id": "s3-region", "interface": "public", "url": "https://s3-compatible.example.test"},
        ],
    }]

    assert KeystoneClient._catalog_targets(catalog) == [{
        "target_id": "direct", "region_id": "s3-region", "interface": "public",
        "service_type": "object-store", "service_name": "Object Storage", "endpoint_url": "https://s3-compatible.example.test",
    }]


def test_keystone_catalog_trusts_admin_configured_private_s3_target():
    catalog = [{
        "type": "s3",
        "name": "Internal S3",
        "endpoints": [{
            "id": "internal-s3", "region_id": "private-region", "interface": "internal",
            "url": "https://10.42.0.15:9443/",
        }],
    }]

    assert KeystoneClient._catalog_targets(catalog) == [{
        "target_id": "internal-s3", "region_id": "private-region", "interface": "internal",
        "service_type": "s3", "service_name": "Internal S3", "endpoint_url": "https://10.42.0.15:9443",
    }]


def test_keystone_catalog_still_rejects_non_https_s3_target():
    catalog = [{
        "type": "s3",
        "name": "S3",
        "endpoints": [{
            "id": "insecure-s3", "region_id": "region-a", "interface": "public",
            "url": "http://s3.example.test",
        }],
    }]

    assert KeystoneClient._catalog_targets(catalog) == []


@pytest.mark.parametrize("method", ["password", "token"])
def test_keystone_http_authenticates_primary_users_without_extending_source_lifetime(monkeypatch, method):
    monkeypatch.setattr("app.services.keystone_client.validate_outbound_url", lambda *args, **kwargs: None)
    source_end = utcnow() + timedelta(minutes=5)
    response_end = utcnow() + timedelta(minutes=30)
    def payload(end):
        return {"token": {"methods": ["password"], "user": {"id": "user", "name": "Person"}, "expires_at": end.isoformat()}}
    responses = [FakeResponse(payload(source_end)), FakeResponse(payload(response_end), 201, "derived-token")] if method == "token" else [FakeResponse(payload(response_end), 201, "derived-token")]
    request = Mock(side_effect=responses)
    monkeypatch.setattr("app.services.keystone_client.requests.request", request)
    result = KeystoneClient("https://identity/v3").authenticate(OpenStackAuthenticate(cloud_id=1, method=method, username="person", password="password", token="source-token", domain="People"), None)
    assert result.user_id == "user"
    assert result.expires_at == (source_end if method == "token" else response_end)
    body = request.call_args.kwargs["json"]
    assert body["auth"]["scope"] == "unscoped"
    if method == "password":
        assert body["auth"]["identity"]["password"]["user"]["domain"] == {"name": "People"}
    else:
        assert request.call_args_list[0].kwargs["headers"]["X-Subject-Token"] == "source-token"


@pytest.mark.parametrize("domain_is_id", [True, False])
def test_keystone_password_supports_distinct_domains_and_rejects_wrong_explicit_user(monkeypatch, domain_is_id):
    payload = {"token": {"methods": ["password"], "user": {"id": "returned-user"}, "expires_at": (utcnow() + timedelta(minutes=5)).isoformat()}}
    request = Mock(return_value=(payload, "provider-token"))
    monkeypatch.setattr(KeystoneClient, "_request", request)
    client = KeystoneClient("https://identity/v3")
    client.authenticate(OpenStackAuthenticate(cloud_id=1, method="password", username="person", password="secret", domain="other-domain", domain_is_id=domain_is_id), "People")
    assert request.call_args.kwargs["body"]["auth"]["identity"]["password"]["user"]["domain"] == {"id" if domain_is_id else "name": "other-domain"}
    with pytest.raises(OpenStackError) as caught:
        client.authenticate(OpenStackAuthenticate(cloud_id=1, method="password", user_id="requested-user", password="secret"), None)
    assert caught.value.code == "identity_mismatch"


def test_validation_never_echoes_submitted_authentication_material(client, db_session, setup_cloud):
    user, _, cloud = setup_cloud
    credentials = authenticate_ui_client(client, db_session, user)
    response = client.post("/api/me/openstack/connections", json={"cloud_id": cloud.id, "method": "password", "password": "DO-NOT-ECHO-SECRET"}, headers=trusted_origin_headers(csrf_token=credentials.csrf_token))
    assert response.status_code == 422
    assert "DO-NOT-ECHO-SECRET" not in response.text
    assert response.headers["cache-control"] == "no-store"


def test_bearer_tokens_cannot_use_cloud_routes_or_session_contexts(client, db_session, setup_cloud):
    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    user.role = "ui_superadmin"; db_session.commit()
    from app.services.api_token_service import ApiTokenService
    token, _ = ApiTokenService(db_session).create_for_user(user, name="test", scopes=["profile:read", "manager:read"])
    client.cookies.clear()
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/me/openstack/clouds", headers=headers).status_code == 403
    assert client.get("/api/manager/context", params={"context_id": ctx}, headers=headers).status_code == 403


@pytest.mark.parametrize("path,headers", [
    ("/api/storage-ops/buckets", []), ("/api/ceph-admin/buckets", []),
    ("/api/portal/buckets", []), ("/api/admin/buckets", []),
    ("/api/browser/buckets", [(b"x-s3-workspace", b"portal")]),
])
def test_external_project_context_cannot_cross_workspace_authority(db_session, setup_cloud, path, headers):
    from fastapi import HTTPException
    from starlette.requests import Request
    from app.routers.dependencies_internal.execution_context import resolve_s3_execution_context

    service, user, auth, _, ctx = connect(db_session, setup_cloud)
    assert service.resolve(user, auth.id, ctx)
    request = Request({"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": headers})
    with pytest.raises(HTTPException) as caught:
        resolve_s3_execution_context(request, ctx, user, db_session)
    assert caught.value.status_code == 403


def test_keystone_rejects_foreign_identity_credentials_and_pagination(monkeypatch):
    client = KeystoneClient("https://identity/v3")
    identity = KeystoneIdentity("token", "user", "Name", utcnow() + timedelta(minutes=10))
    monkeypatch.setattr(KeystoneClient, "scoped", lambda *args: identity)
    monkeypatch.setattr(KeystoneClient, "_request", lambda *args, **kwargs: ({"credentials": [{"user_id": "foreign", "tenant_id": "project", "access": "x", "secret": "secret"}]}, None))
    with pytest.raises(OpenStackError) as caught: client.credentials(identity, "project")
    assert caught.value.code == "identity_mismatch"
    monkeypatch.setattr(KeystoneClient, "_request", lambda *args, **kwargs: ({"projects": [], "links": {"next": "https://evil.test/v3/auth/projects"}}, None))
    with pytest.raises(OpenStackError): client.projects("token")


@pytest.mark.parametrize("methods", [["application_credential"], ["ec2credential"], [], ["password", "site-custom"]])
def test_delegated_or_unknown_authentication_tokens_are_not_promoted(methods):
    with pytest.raises(OpenStackError) as caught:
        KeystoneClient._identity({"token": {"methods": methods, "user": {"id": "user"}, "expires_at": (utcnow() + timedelta(minutes=10)).isoformat()}}, "token")
    assert caught.value.code == "unsupported_token"
