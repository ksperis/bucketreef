# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.feature_policy_fixtures import manager_settings_fixture
from app.db import ManagerAccessKeyMetadata, S3Account, S3User, StorageEndpoint
from app.core.domain_enums import StorageProvider
from app.models.access_key_metadata import AccessKeyMetadataInput
from app.models.feature_policy import FeaturePolicy, ManagerFeaturePolicies
from app.models.iam import AccessKey
from app.models.s3_user import S3UserAccessKey, S3UserGeneratedKey
from app.services import access_key_metadata_service
from app.services.access_key_metadata_service import AccessKeyMetadataService
from app.services.s3_execution_context import S3ExecutionContext
from app.utils.time import utcnow

def _set_global_feature(monkeypatch, enabled: bool) -> None:
    settings = manager_settings_fixture(
        access_key_metadata=enabled,
        access_key_expiration=False,
    )
    monkeypatch.setattr(
        access_key_metadata_service,
        "load_app_settings_for_db",
        lambda _db: settings,
    )


def _storage_endpoint(db_session) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name="metadata-endpoint",
        endpoint_url="https://metadata.example.test",
        provider=StorageProvider.CEPH.value,
    )
    db_session.add(endpoint)
    db_session.flush()
    return endpoint


def _account(db_session, endpoint: StorageEndpoint, *, enabled: bool) -> S3Account:
    account = S3Account(
        name="metadata-account",
        rgw_account_id="80000000000000001",
        rgw_user_uid="80000000000000001-admin",
        storage_endpoint_id=endpoint.id,
        feature_overrides={"access_key_metadata": enabled},
    )
    db_session.add(account)
    db_session.flush()
    return account


def _s3_user(db_session, endpoint: StorageEndpoint, *, enabled: bool) -> S3User:
    user = S3User(
        name="metadata-user",
        rgw_user_uid="metadata-user",
        rgw_access_key="AK-ROOT",
        rgw_secret_key="SK-ROOT",
        storage_endpoint_id=endpoint.id,
        feature_overrides={"access_key_metadata": enabled},
    )
    db_session.add(user)
    db_session.flush()
    return user


def test_access_key_metadata_requires_global_and_resource_opt_in(db_session, monkeypatch):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=False)
    s3_user = _s3_user(db_session, endpoint, enabled=False)
    db_session.commit()

    service = AccessKeyMetadataService(db_session)
    account_context = S3ExecutionContext.from_account(account)
    user_context = S3ExecutionContext.from_s3_user(s3_user)

    _set_global_feature(monkeypatch, False)
    account.feature_overrides = {"access_key_metadata": True}
    s3_user.feature_overrides = {"access_key_metadata": True}
    db_session.commit()
    assert service.availability_for_context(account_context).metadata is False
    assert service.availability_for_context(user_context).metadata is False

    _set_global_feature(monkeypatch, True)
    account.feature_overrides = {"access_key_metadata": False}
    s3_user.feature_overrides = {"access_key_metadata": False}
    db_session.commit()
    assert service.availability_for_context(account_context).metadata is False
    assert service.availability_for_context(user_context).metadata is False

    account.feature_overrides = {"access_key_metadata": True}
    s3_user.feature_overrides = {"access_key_metadata": True}
    db_session.commit()
    assert service.availability_for_context(account_context).metadata is True
    assert service.availability_for_context(user_context).metadata is True


def test_iam_metadata_round_trip_clear_and_principal_cleanup(db_session):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=True)
    db_session.commit()

    service = AccessKeyMetadataService(db_session)
    saved = service.set_iam_metadata(
        account.id,
        "alice",
        "AK-1",
        AccessKeyMetadataInput(name=" backup-service ", notes=" Nightly backup "),
    )

    assert saved is not None
    assert saved.name == "backup-service"
    assert saved.notes == "Nightly backup"

    key = AccessKey(access_key_id="AK-1", status="Active")
    service.apply_metadata([key], service.iam_metadata(account.id, "alice"))
    assert key.name == "backup-service"
    assert key.notes == "Nightly backup"

    service.set_iam_metadata(
        account.id,
        "alice",
        "AK-2",
        AccessKeyMetadataInput(name="video-uploader"),
    )
    assert db_session.scalar(select(func.count()).select_from(ManagerAccessKeyMetadata)) == 2

    service.set_iam_metadata(
        account.id,
        "alice",
        "AK-1",
        AccessKeyMetadataInput(name="   ", notes="\n"),
    )
    assert set(service.iam_metadata(account.id, "alice")) == {"AK-2"}

    service.delete_iam_principal_metadata(account.id, "alice")
    assert service.iam_metadata(account.id, "alice") == {}


def test_iam_metadata_follows_principal_rename(db_session):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=True)
    db_session.commit()
    service = AccessKeyMetadataService(db_session)
    service.set_iam_metadata(
        account.id,
        "alice",
        "AK-1",
        AccessKeyMetadataInput(name="backup", notes="renamed principal"),
    )

    service.rename_iam_principal_metadata(account.id, "alice", "alice-renamed")

    assert service.iam_metadata(account.id, "alice") == {}
    renamed = service.iam_metadata(account.id, "alice-renamed")
    assert renamed["AK-1"].name == "backup"
    assert renamed["AK-1"].notes == "renamed principal"


def test_set_iam_metadata_rolls_back_when_commit_fails(db_session):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=True)
    db_session.commit()

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            AccessKeyMetadataService(db_session).set_iam_metadata(
                account.id,
                "alice",
                "AK-ROLLBACK",
                AccessKeyMetadataInput(name="temporary"),
            )

    assert db_session.scalar(select(func.count()).select_from(ManagerAccessKeyMetadata)) == 0


def test_set_iam_metadata_retries_sqlite_busy(db_session):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=True)
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO manager_access_key_metadata",
    ) as matching_statements:
        saved = AccessKeyMetadataService(db_session).set_iam_metadata(
            account.id,
            "alice",
            "AK-BUSY",
            AccessKeyMetadataInput(name="retry-safe"),
        )

    assert saved is not None
    assert saved.name == "retry-safe"
    assert len(matching_statements) == 2
    assert db_session.scalar(select(func.count()).select_from(ManagerAccessKeyMetadata)) == 1


def test_rename_iam_principal_metadata_retries_sqlite_busy(db_session):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=True)
    db_session.commit()
    service = AccessKeyMetadataService(db_session)
    service.set_iam_metadata(
        account.id,
        "alice",
        "AK-BUSY-RENAME",
        AccessKeyMetadataInput(name="retry-rename"),
    )

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE manager_access_key_metadata",
    ) as matching_statements:
        service.rename_iam_principal_metadata(account.id, "alice", "alice-renamed")

    assert len(matching_statements) == 2
    assert service.iam_metadata(account.id, "alice") == {}
    assert service.iam_metadata(account.id, "alice-renamed")["AK-BUSY-RENAME"].name == "retry-rename"


@pytest.mark.parametrize("key_type,extra_fields", [
    (AccessKey, {"secret_access_key": "SK-GENERATED", "status": "Active"}),
    (S3UserAccessKey, {"status": "Active", "is_ui_managed": True}),
    (S3UserGeneratedKey, {"secret_access_key": "SK-GENERATED"}),
])
@pytest.mark.parametrize("include_labels", [True, False])
def test_access_key_metadata_projection(key_type, extra_fields, include_labels):
    now = utcnow()
    key = key_type(access_key_id="AK-GENERATED", **extra_fields)
    unlisted_key = key_type(access_key_id="AK-UNLISTED", **extra_fields)
    unlisted_before = unlisted_key.model_dump()
    row = SimpleNamespace(
        name="worker",
        notes="Generated key",
        expires_at=now - timedelta(hours=1),
        expiration_state="enforced",
        expiration_enforced_at=now,
        expiration_last_attempt_at=now,
        expiration_last_error=None,
    )

    AccessKeyMetadataService.apply_metadata(
        [key, unlisted_key], {key.access_key_id: row}, include_labels=include_labels,
    )

    expected = AccessKeyMetadataService.to_api(row).model_dump()
    assert expected == vars(row)
    if not include_labels:
        expected.update(name=None, notes=None)
    assert key.model_dump(include=set(expected)) == expected
    assert key.access_key_id == "AK-GENERATED"
    assert key.model_dump(include=set(extra_fields)) == extra_fields
    assert unlisted_key.model_dump() == unlisted_before
    assert all(value is None for value in AccessKeyMetadataService.to_api(None).model_dump().values())


def test_s3_user_metadata_round_trip_and_delete(db_session):
    endpoint = _storage_endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint, enabled=True)
    db_session.commit()

    service = AccessKeyMetadataService(db_session)
    saved = service.set_s3_user_metadata(
        s3_user.id,
        "AK-SECONDARY",
        AccessKeyMetadataInput(name="sync-agent", notes="External replication client"),
    )

    assert saved is not None
    assert saved.name == "sync-agent"
    assert service.s3_user_metadata(s3_user.id)["AK-SECONDARY"].notes == "External replication client"

    service.delete_s3_user_metadata(s3_user.id, "AK-SECONDARY")
    assert service.s3_user_metadata(s3_user.id) == {}


def test_delete_s3_user_metadata_rolls_back_when_commit_fails(db_session):
    endpoint = _storage_endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint, enabled=True)
    db_session.commit()
    service = AccessKeyMetadataService(db_session)
    service.set_s3_user_metadata(
        s3_user.id,
        "AK-ROLLBACK",
        AccessKeyMetadataInput(name="preserved"),
    )

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.delete_s3_user_metadata(s3_user.id, "AK-ROLLBACK")

    assert service.s3_user_metadata(s3_user.id)["AK-ROLLBACK"].name == "preserved"


def test_delete_s3_user_metadata_retries_sqlite_busy(db_session):
    endpoint = _storage_endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint, enabled=True)
    db_session.commit()
    service = AccessKeyMetadataService(db_session)
    service.set_s3_user_metadata(
        s3_user.id,
        "AK-BUSY-DELETE",
        AccessKeyMetadataInput(name="retry-delete"),
    )

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "DELETE FROM manager_access_key_metadata",
    ) as matching_statements:
        service.delete_s3_user_metadata(s3_user.id, "AK-BUSY-DELETE")

    assert len(matching_statements) == 2
    assert service.s3_user_metadata(s3_user.id) == {}


def test_expiration_update_preserves_existing_name_and_notes(db_session):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=True)
    db_session.commit()
    service = AccessKeyMetadataService(db_session)
    service.set_iam_metadata(
        account.id,
        "alice",
        "AK-1",
        AccessKeyMetadataInput(name="backup", notes="nightly"),
    )
    expires_at = utcnow() + timedelta(hours=2)

    saved = service.set_iam_metadata(
        account.id,
        "alice",
        "AK-1",
        AccessKeyMetadataInput(expires_at=expires_at),
    )

    assert saved is not None
    assert saved.name == "backup"
    assert saved.notes == "nightly"
    assert saved.expires_at == expires_at
    assert saved.expiration_state == "scheduled"

    cleared = service.set_iam_metadata(
        account.id,
        "alice",
        "AK-1",
        AccessKeyMetadataInput(expires_at=None),
    )
    assert cleared is not None
    assert cleared.name == "backup"
    assert cleared.notes == "nightly"
    assert cleared.expires_at is None
    assert cleared.expiration_state is None


def test_expiration_requires_global_resource_and_scheduler_opt_in(db_session, monkeypatch):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=True)
    account.feature_overrides = {"access_key_metadata": True, "access_key_expiration": True}
    s3_user = _s3_user(db_session, endpoint, enabled=True)
    s3_user.feature_overrides = {
        "access_key_metadata": True,
        "access_key_expiration": True,
        "ceph_s3_user_keys": True,
    }
    db_session.commit()
    service = AccessKeyMetadataService(db_session)
    account_context = S3ExecutionContext.from_account(account)
    user_context = S3ExecutionContext.from_s3_user(s3_user)

    monkeypatch.setattr(
        access_key_metadata_service,
        "get_settings",
        lambda: SimpleNamespace(scheduled_jobs_enabled=True),
    )
    monkeypatch.setattr(
        access_key_metadata_service,
        "load_app_settings_for_db",
        lambda _db: manager_settings_fixture(
            access_key_metadata=True,
            access_key_expiration=True,
        ),
    )
    assert service.availability_for_context(account_context).expiration is True
    assert service.availability_for_context(user_context).expiration is True

    s3_user.feature_overrides = {
        "access_key_metadata": True,
        "access_key_expiration": True,
        "ceph_s3_user_keys": False,
    }
    db_session.commit()
    assert service.availability_for_context(user_context).expiration is False

    account.feature_overrides = {"access_key_metadata": True, "access_key_expiration": False}
    db_session.commit()
    assert service.availability_for_context(account_context).expiration is False

    account.feature_overrides = {"access_key_metadata": True, "access_key_expiration": True}
    db_session.commit()
    monkeypatch.setattr(
        access_key_metadata_service,
        "get_settings",
        lambda: SimpleNamespace(scheduled_jobs_enabled=False),
    )
    assert service.availability_for_context(account_context).expiration is False


def test_access_key_availability_resolves_independent_gates_from_one_snapshot(db_session, monkeypatch):
    endpoint = _storage_endpoint(db_session)
    account = _account(db_session, endpoint, enabled=True)
    account.feature_overrides = {"access_key_metadata": True, "access_key_expiration": True}
    db_session.commit()
    context = S3ExecutionContext.from_account(account)
    policies = ManagerFeaturePolicies(
        access_key_metadata=FeaturePolicy.DISABLED,
        access_key_expiration=FeaturePolicy.TARGETED,
    )
    monkeypatch.setattr(access_key_metadata_service, "get_settings", lambda: SimpleNamespace(scheduled_jobs_enabled=True))
    gets = []
    original_get = db_session.get

    def get_resource(model, identifier):
        gets.append((model, identifier))
        return original_get(model, identifier)

    def unexpected_settings_load(_db):
        pytest.fail("Provided policy snapshot must be reused")

    monkeypatch.setattr(db_session, "get", get_resource)
    monkeypatch.setattr(access_key_metadata_service, "load_app_settings_for_db", unexpected_settings_load)
    service = AccessKeyMetadataService(db_session)

    availability = service.availability_for_context(context, policies=policies)

    assert availability.metadata is False
    assert availability.expiration is True
    assert gets == [(S3Account, account.id)]

    policies.access_key_metadata = FeaturePolicy.DEFAULT_ON
    endpoint.provider = StorageProvider.AWS.value
    availability = service.availability_for_context(context, policies=policies)
    assert availability.metadata is True
    assert availability.expiration is False

    context.context_kind = "session"
    gets.clear()
    availability = service.availability_for_context(context, policies=policies)
    assert availability.metadata is False
    assert availability.expiration is False
    assert gets == []


def test_expiration_rejects_naive_datetime():
    with pytest.raises(ValidationError, match="timezone"):
        AccessKeyMetadataInput(expires_at=datetime(2026, 10, 7, 21, 0))
