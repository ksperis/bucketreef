# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Qualify the durable Storage Space creation journal.

`create_storage_space` used to keep its recovery state in the request only:
an interruption between the successful S3 bucket creation and the metadata
commit left an untraceable bucket, and a failed compensation was reduced to
a log line. The journal now records the secret-free intent before the first
remote effect and confirms each step afterwards, so the next creation attempt
for the account recovers partial states without publishing an incomplete
space and without deleting a bucket whose origin stays uncertain.
"""
from __future__ import annotations

import pytest
import sqlalchemy as sa
from botocore.exceptions import ClientError

from app.core.domain_enums import PortalAccountRole
from app.db import PortalStorageSpaceCreationIntent, PortalStorageSpaceMetadata, User
from app.services.access_context_contracts import AccountAccess, AccountCapabilities
from app.services.portal.exceptions import PortalOperationError
from app.services.portal_service import PortalService
from app.services.rgw_admin import RGWAdminError
from tests.feature_policy_fixtures import portal_settings_fixture
from tests.portal_storage_space_factory import portal_storage_space_summary
from tests.s3_account_factory import make_s3_account


class _SimulatedCrash(BaseException):
    """Escape `except Exception` handlers like a real process interruption."""


def _setup(monkeypatch, db_session, suffix: str):
    account = make_s3_account(
        db_session,
        name=f"portal-storage-{suffix}",
        rgw_access_key="ROOT-AK",
        rgw_secret_key="ROOT-SK",
    )
    user = User(email=f"portal-storage-{suffix}@example.com", hashed_password="x", role="ui_user")
    db_session.add_all([account, user])
    db_session.commit()
    access = AccountAccess(
        account=account,
        actor=user,
        membership=None,
        portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        capabilities=AccountCapabilities(
            can_manage_buckets=True,
            can_manage_portal_users=True,
            can_manage_iam=False,
            can_view_root_key=False,
            using_root_key=False,
        ),
    )
    service = PortalService(db_session)
    created_buckets: list[str] = []
    monkeypatch.setattr(
        service,
        "get_effective_portal_settings",
        lambda _account: portal_settings_fixture(allow_private_storage_space_create=True),
    )
    monkeypatch.setattr(service, "list_storage_spaces", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        service,
        "create_bucket",
        lambda _user, _access, bucket_name, **_kwargs: created_buckets.append(bucket_name),
    )
    monkeypatch.setattr(
        service,
        "sync_storage_space_server_access_logging",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        service,
        "get_storage_space",
        lambda _user, _access, bucket_name: portal_storage_space_summary(
            id=bucket_name,
            name="Journal Space",
            role="Owner",
            internal_bucket_name=bucket_name,
            name_editable=True,
        ),
    )
    return service, user, access, created_buckets


def _create(service, user, access, name: str):
    return service.create_storage_space(
        user,
        access,
        name=name,
        naming_mode="generic_uuid",
        visibility="private",
        share_scope="restricted",
        account_member_role=None,
        initial_shares=[],
    )


def _intents(db_session):
    return list(
        db_session.execute(
            sa.select(PortalStorageSpaceCreationIntent).order_by(
                PortalStorageSpaceCreationIntent.id
            )
        ).scalars()
    )


def _metadata_count(db_session) -> int:
    return db_session.scalar(
        sa.select(sa.func.count()).select_from(PortalStorageSpaceMetadata)
    )


def test_create_storage_space_completes_the_creation_journal(monkeypatch, db_session):
    service, user, access, created_buckets = _setup(monkeypatch, db_session, "journal-happy")
    projection_calls: list[str] = []
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda _account, metadata: projection_calls.append(metadata.bucket_name),
    )

    space = _create(service, user, access, "Journal")

    assert space.id == created_buckets[0]
    assert created_buckets == projection_calls
    assert _intents(db_session) == []
    assert _metadata_count(db_session) == 1


def test_create_storage_space_crash_after_bucket_creation_is_recovered(monkeypatch, db_session):
    service, user, access, created_buckets = _setup(monkeypatch, db_session, "journal-bucket")

    def crash_logging(*_args, **_kwargs):
        raise _SimulatedCrash

    monkeypatch.setattr(service, "sync_storage_space_server_access_logging", crash_logging)
    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, "Interrupted")

    intents = _intents(db_session)
    assert len(intents) == 1
    orphan_bucket = intents[0].bucket_name
    assert orphan_bucket == created_buckets[0]
    assert intents[0].steps == {"bucket_created": True}
    assert intents[0].request["name"] == "Interrupted"
    assert intents[0].cleanup_error is None
    assert _metadata_count(db_session) == 0

    deleted: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        service,
        "delete_bucket",
        lambda _user, _access, bucket_name, **kwargs: deleted.append((bucket_name, kwargs)),
    )
    monkeypatch.setattr(service, "sync_storage_space_server_access_logging", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda _account, metadata: None,
    )

    _create(service, user, access, "Retry")

    assert deleted == [(orphan_bucket, {"use_root": True})]
    assert created_buckets[0] == orphan_bucket
    assert created_buckets[1] != orphan_bucket
    assert _intents(db_session) == []
    assert _metadata_count(db_session) == 1


def test_create_storage_space_crash_after_metadata_completes_projection_on_retry(monkeypatch, db_session):
    service, user, access, created_buckets = _setup(monkeypatch, db_session, "journal-metadata")

    def crash_projection(_account, _metadata):
        raise _SimulatedCrash

    monkeypatch.setattr(service, "_sync_storage_space_access_projection", crash_projection)
    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, "Halfway")

    intents = _intents(db_session)
    assert len(intents) == 1
    orphan_bucket = intents[0].bucket_name
    assert orphan_bucket == created_buckets[0]
    assert intents[0].steps["bucket_created"] is True
    assert isinstance(intents[0].steps["metadata_id"], int)
    assert _metadata_count(db_session) == 1

    deleted: list[str] = []
    monkeypatch.setattr(
        service,
        "delete_bucket",
        lambda _user, _access, bucket_name, **_kwargs: deleted.append(bucket_name),
    )
    synced: list[str] = []
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda _account, metadata: synced.append(metadata.bucket_name),
    )

    _create(service, user, access, "Retry")

    # The interrupted space was completed in place; nothing was destroyed.
    assert synced[0] == orphan_bucket
    assert len(synced) == 2
    assert deleted == []
    assert _intents(db_session) == []
    assert _metadata_count(db_session) == 2


def test_create_storage_space_crash_after_projection_clears_stale_journal(monkeypatch, db_session):
    service, user, access, created_buckets = _setup(monkeypatch, db_session, "journal-projection")
    synced: list[str] = []
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda _account, metadata: synced.append(metadata.bucket_name),
    )
    real_complete = service._complete_storage_space_creation_intent
    complete_calls: list[str] = []

    def flaky_complete(account_id: int, bucket_name: str) -> None:
        complete_calls.append(bucket_name)
        if len(complete_calls) == 1:
            raise _SimulatedCrash
        real_complete(account_id, bucket_name)

    monkeypatch.setattr(service, "_complete_storage_space_creation_intent", flaky_complete)
    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, "Almost")

    intents = _intents(db_session)
    assert len(intents) == 1
    assert intents[0].bucket_name == created_buckets[0]
    assert intents[0].steps["bucket_created"] is True
    assert intents[0].steps["projection_confirmed"] is True
    assert _metadata_count(db_session) == 1

    deleted: list[str] = []
    monkeypatch.setattr(
        service,
        "delete_bucket",
        lambda _user, _access, bucket_name, **_kwargs: deleted.append(bucket_name),
    )

    _create(service, user, access, "Retry")

    # The fully materialised stale space is kept; only the journal entry is cleared.
    assert deleted == []
    assert synced == [created_buckets[0], created_buckets[1]]
    assert _intents(db_session) == []
    assert _metadata_count(db_session) == 2


def test_create_storage_space_cleanup_failure_is_journaled_and_repaired_on_retry(monkeypatch, db_session):
    service, user, access, created_buckets = _setup(monkeypatch, db_session, "journal-cleanup")

    def failing_projection(_account, _metadata):
        raise RuntimeError("projection down")

    monkeypatch.setattr(service, "_sync_storage_space_access_projection", failing_projection)
    delete_attempts: list[str] = []

    def failing_delete(_user, _access, bucket_name, **_kwargs):
        delete_attempts.append(bucket_name)
        if len(delete_attempts) == 1:
            raise RuntimeError("rgw delete failed")

    monkeypatch.setattr(service, "delete_bucket", failing_delete)
    with pytest.raises(RuntimeError, match="projection down"):
        _create(service, user, access, "Broken")

    intents = _intents(db_session)
    assert len(intents) == 1
    orphan_bucket = intents[0].bucket_name
    assert orphan_bucket == created_buckets[0]
    # The metadata step was confirmed before the projection failed; the inner
    # compensation removed the metadata row but the journal keeps the trail.
    assert intents[0].steps["bucket_created"] is True
    assert isinstance(intents[0].steps["metadata_id"], int)
    assert "rgw delete failed" in intents[0].cleanup_error
    assert delete_attempts == [orphan_bucket]
    assert _metadata_count(db_session) == 0

    deleted: list[str] = []
    monkeypatch.setattr(
        service,
        "delete_bucket",
        lambda _user, _access, bucket_name, **_kwargs: deleted.append(bucket_name),
    )
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda _account, metadata: None,
    )

    _create(service, user, access, "Retry")
    assert deleted == [orphan_bucket]
    assert _intents(db_session) == []
    assert _metadata_count(db_session) == 1


def test_create_storage_space_unconfirmed_creation_refuses_unknown_origin_bucket(monkeypatch, db_session):
    service, user, access, created_buckets = _setup(monkeypatch, db_session, "journal-unconfirmed")

    def crash_create_bucket(*_args, **_kwargs):
        raise _SimulatedCrash

    monkeypatch.setattr(service, "create_bucket", crash_create_bucket)
    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, "Unknown")

    intents = _intents(db_session)
    assert len(intents) == 1
    assert intents[0].steps == {}
    assert created_buckets == []

    deleted: list[str] = []
    monkeypatch.setattr(
        service,
        "delete_bucket",
        lambda _user, _access, bucket_name, **_kwargs: deleted.append(bucket_name),
    )
    probed: list[str] = []
    monkeypatch.setattr(
        service,
        "_probe_storage_space_bucket_exists",
        lambda _account, bucket_name: (probed.append(bucket_name), True)[1],
    )

    with pytest.raises(PortalOperationError, match="not confirmed"):
        _create(service, user, access, "Unknown retry")

    # The pre-existing bucket of uncertain origin is never removed blindly.
    assert probed == [intents[0].bucket_name]
    assert deleted == []
    assert "Verify its ownership" in _intents(db_session)[0].cleanup_error

    monkeypatch.setattr(
        service,
        "_probe_storage_space_bucket_exists",
        lambda _account, bucket_name: False,
    )
    monkeypatch.setattr(
        service,
        "create_bucket",
        lambda _user, _access, bucket_name, **_kwargs: created_buckets.append(bucket_name),
    )
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda _account, metadata: None,
    )

    _create(service, user, access, "Retry")

    assert deleted == []
    assert _intents(db_session) == []
    assert _metadata_count(db_session) == 1


def test_create_storage_space_existing_bucket_name_clears_the_journal(monkeypatch, db_session):
    service, user, access, created_buckets = _setup(monkeypatch, db_session, "journal-existing-name")

    def existing_bucket_error(*_args, **_kwargs):
        raise ClientError(
            {"Error": {"Code": "BucketAlreadyExists", "Message": "bucket already exists"}},
            "CreateBucket",
        )

    monkeypatch.setattr(service, "create_bucket", existing_bucket_error)
    with pytest.raises(ClientError):
        _create(service, user, access, "Taken Name")

    # The bucket demonstrably pre-dated this attempt: no partial state of
    # ours needs recovery and the next attempt is not blocked.
    assert _intents(db_session) == []

    monkeypatch.setattr(
        service,
        "create_bucket",
        lambda _user, _access, bucket_name, **_kwargs: created_buckets.append(bucket_name),
    )
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda _account, metadata: None,
    )
    _create(service, user, access, "Retry")
    assert _intents(db_session) == []
    assert _metadata_count(db_session) == 1


def test_probe_storage_space_bucket_exists_maps_admin_probe(monkeypatch, db_session):
    account = make_s3_account(
        db_session,
        name="portal-storage-probe",
        rgw_access_key="ROOT-AK",
        rgw_secret_key="ROOT-SK",
    )
    user = User(email="portal-storage-probe@example.com", hashed_password="x", role="ui_user")
    db_session.add_all([account, user])
    db_session.commit()
    service = PortalService(db_session)

    class _FakeAdmin:
        def __init__(self, result=None, error=None):
            self.result = result
            self.error = error
            self.calls = []

        def get_bucket_info(self, bucket, **kwargs):
            self.calls.append((bucket, kwargs))
            if self.error is not None:
                raise self.error
            return self.result

    admin = _FakeAdmin(result={"name": "space-bucket"})
    monkeypatch.setattr(service, "_runtime_read_for_account", lambda _account: admin)
    assert service._probe_storage_space_bucket_exists(account, "space-bucket") is True
    assert admin.calls == [
        ("space-bucket", {"allow_not_found": True, "uid": account.rgw_user_uid})
    ]

    absent_admin = _FakeAdmin(result=None)
    monkeypatch.setattr(service, "_runtime_read_for_account", lambda _account: absent_admin)
    assert service._probe_storage_space_bucket_exists(account, "space-bucket") is False

    broken_admin = _FakeAdmin(error=RGWAdminError("admin transport down"))
    monkeypatch.setattr(service, "_runtime_read_for_account", lambda _account: broken_admin)
    with pytest.raises(PortalOperationError, match="still exists"):
        service._probe_storage_space_bucket_exists(account, "space-bucket")