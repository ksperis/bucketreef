# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from contextlib import nullcontext
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

from app.db import (
    AppSetting,
    AuditLog,
    OnboardingJourney,
    OnboardingPreference,
    S3Account,
    S3Connection,
    StorageEndpoint,
    User,
    UserS3Account,
)
from app.core.domain_enums import UserRole
from app.models.app_settings import AppSettings
from app.models.onboarding import OnboardingApply, OnboardingDraft, OnboardingSave
from app.models.storage_endpoint import (
    StorageEndpointAdminOpsPermissions,
    StorageEndpointCredentialCheck,
    StorageEndpointCredentialChecks,
    StorageEndpointFeatureDetectionResult,
)
from app.services import app_settings_service as settings_service
from app.services import onboarding_setup_service as setup_service
from app.services import portal_role_sync as portal_role_sync_module
from app.services.managed_resource_naming import onboarding_sample_account_name
from app.services.onboarding_endpoint_setup_service import OnboardingEndpointSetupService
from app.services.onboarding_contracts import (
    REQUIRED_FEATURES,
    required_onboarding_feature_fields,
)
from app.services.onboarding_service import OnboardingError, OnboardingService
from app.services.storage_endpoint_query_service import StorageEndpointQueryService
from app.services.storage_endpoints_service import StorageEndpointsService
from app.utils.storage_endpoint_features import resolve_feature_flags
from app.utils.time import utcnow
from tests.service_identity_helpers import service_identity
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.s3_account_factory import make_s3_account
from tests.storage_endpoint_features import persisted_endpoint_features
from tests.test_endpoint_service_identities import FakeRGW, SERVICE_CAPS


@pytest.fixture
def guided(db_session, monkeypatch):
    app_settings = db_session.get(AppSetting, "default")
    assert app_settings is not None
    settings = AppSettings()
    settings.general.private_s3_connections_enabled = True
    app_settings.payload = settings.model_dump(mode="json")
    db_session.commit()
    monkeypatch.setattr(
        settings_service,
        "_open_settings_session",
        sessionmaker(bind=db_session.get_bind()),
    )
    rgw = FakeRGW()
    rgw.users["operator"]["caps"] = "users=read,write;accounts=read,write"
    original_lookup = rgw.get_user_by_access_key
    rgw.get_user_by_access_key = lambda key, **kwargs: rgw.users["operator"] if key == "admin-ak" else original_lookup(key, **kwargs)
    for kind, access, secret in [("runtime", "runtime-ak", "runtime-sk"), ("supervision", "supervision-ak", "supervision-sk"), ("ceph_admin", "ceph-ak", "ceph-sk")]:
        rgw.users[kind] = {"user_id": kind, "caps": SERVICE_CAPS.get(kind, ""), "admin": kind == "ceph_admin", "system": False, "keys": [{"access_key": access, "secret_key": secret}]}
    monkeypatch.setattr("app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client", lambda endpoint: rgw)
    monkeypatch.setattr("app.services.storage_endpoints_service.get_rgw_admin_client", lambda **kwargs: rgw)
    monkeypatch.setattr("app.services.rgw_admin.get_rgw_admin_client", lambda **kwargs: rgw.signed(kwargs["access_key"]))
    return OnboardingService(db_session)


def actor(db, *, role=UserRole.UI_SUPERADMIN.value, **values):
    user = User(
        email=f"{uuid4().hex}@example.test",
        full_name="Pilot",
        hashed_password="test-only",
        role=role,
        is_active=True,
        **values,
    )
    db.add(user)
    db.commit()
    return user


def endpoint(db, **values):
    provider = values.pop("provider", "ceph")
    raw_features = values.pop("features", None)
    service_identities = values.pop(
        "service_identities",
        [service_identity("runtime", mode="managed")] if provider == "ceph" else [],
    )
    row = StorageEndpoint(
        name=f"Endpoint {uuid4().hex[:8]}",
        endpoint_url=f"https://{uuid4().hex[:8]}.example.test",
        provider=provider,
        verify_tls=True,
        is_editable=True,
        service_identities=service_identities,
        features=(
            persisted_endpoint_features(
                provider=provider,
                raw=raw_features,
            )
            if raw_features is not None
            else persisted_endpoint_features(provider=provider)
        ),
        **values,
    )
    db.add(row)
    db.commit()
    return row


def detection(
    *,
    admin=True,
    account=True,
    supervision="valid",
    admin_ops_permissions=None,
    ceph_admin="valid",
):
    permissions = admin_ops_permissions or StorageEndpointAdminOpsPermissions(
        users_read=True,
        users_write=True,
        buckets_read=True,
        buckets_write=False,
        accounts_read=True,
        accounts_write=True,
        usage_read=False,
        usage_write=False,
    )
    return StorageEndpointFeatureDetectionResult(
        admin=admin,
        account=account,
        usage=True,
        metrics=True,
        admin_ops_permissions=permissions,
        credential_checks=StorageEndpointCredentialChecks(
            ceph_admin=StorageEndpointCredentialCheck(status=ceph_admin),
            admin=StorageEndpointCredentialCheck(
                status="valid" if admin else "denied"
            ),
            supervision=StorageEndpointCredentialCheck(status=supervision),
        ),
    )


def save(service, user, **values):
    return service.save(
        user,
        uuid4(),
        OnboardingSave(draft=OnboardingDraft(**values)),
    )


def _fail_commit_and_track_rollback(db_session, monkeypatch) -> list[None]:
    rollback_calls: list[None] = []
    original_rollback = db_session.rollback

    def rollback() -> None:
        rollback_calls.append(None)
        original_rollback()

    def commit() -> None:
        raise RuntimeError("commit failed")

    monkeypatch.setattr(db_session, "rollback", rollback)
    monkeypatch.setattr(db_session, "commit", commit)
    return rollback_calls


def apply(service, user, journey, *, service_identity_mode, **credentials):
    return service.apply(
        user,
        journey.id,
        OnboardingApply(
            revision=journey.revision,
            confirmed=True,
            review_token=journey.preview.review_token,
            service_identity_mode=service_identity_mode,
            **credentials,
        ),
    )


def test_onboarding_dismiss_rolls_back_when_commit_fails(guided, db_session, monkeypatch):
    user = actor(db_session)

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            guided.dismiss(user)

    assert db_session.get(OnboardingPreference, user.id) is None


def test_onboarding_save_rolls_back_when_commit_fails(guided, db_session, monkeypatch):
    user = actor(db_session)
    monkeypatch.setattr(guided, "editing", lambda _actor: nullcontext())

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            save(guided, user, manager=True)

    assert db_session.scalar(sa.select(sa.func.count()).select_from(OnboardingJourney)) == 0


def test_onboarding_dismiss_retries_sqlite_busy(guided, db_session):
    user = actor(db_session)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO onboarding_preferences",
    ) as matching_statements:
        status = guided.dismiss(user)

    assert len(matching_statements) == 2
    assert status.dismissed is True


def test_onboarding_save_retries_sqlite_busy(guided, db_session, monkeypatch):
    user = actor(db_session)
    monkeypatch.setattr(guided, "editing", lambda _actor: nullcontext())

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO onboarding_journeys",
    ) as matching_statements:
        journey = save(guided, user, manager=True)

    assert len(matching_statements) == 2
    assert journey.draft.manager is True


def test_onboarding_checkpoint_rolls_back_when_commit_fails(guided, db_session, monkeypatch):
    user = actor(db_session)
    journey = save(guided, user, manager=True)
    row = guided.get(user, journey.id)

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            guided.checkpoint(row, account_id=42)

    db_session.expire_all()
    persisted = guided.get(user, journey.id)
    assert persisted.resources == {}


def test_onboarding_checkpoint_retries_sqlite_busy(guided, db_session):
    user = actor(db_session)
    journey = save(guided, user, manager=True)
    row = guided.get(user, journey.id)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE onboarding_journeys"
    ) as matching_statements:
        guided.checkpoint(row, rgw_account_id="RGW80000000000000001")

    assert len(matching_statements) == 2
    assert row.resources["rgw_account_id"] == "RGW80000000000000001"
    db_session.expire_all()
    persisted = guided.get(user, journey.id)
    assert persisted.resources["rgw_account_id"] == "RGW80000000000000001"


def test_onboarding_endpoint_checkpoint_retries_sqlite_busy(guided, db_session):
    user = actor(db_session)
    journey = save(
        guided,
        user,
        endpoint_url="https://storage.example.test",
        private_connection=True,
    )
    row = guided.get(user, journey.id)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE onboarding_journeys"
    ) as matching_statements:
        guided.checkpoint_endpoint(row, 42)

    assert len(matching_statements) == 2
    assert row.draft["endpoint_id"] == 42
    assert row.draft["endpoint_url"] == ""
    assert row.resources["endpoint_created"] is True


def test_onboarding_account_pending_step_retries_before_remote_provisioning(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(db_session)
    journey = save(guided, user, endpoint_id=ep.id, manager=True)
    row = guided.get(user, journey.id)
    guided.checkpoint(
        row,
        rgw_account_id="RGW80000000000000001",
        account_name="sample-account",
    )
    account = make_s3_account(
        db_session,
        name="sample-account",
        storage_endpoint_id=ep.id,
        rgw_account_id="RGW80000000000000001",
    )
    db_session.add(account)
    db_session.commit()
    provision_calls = 0

    def ensure_account(_payload, _rgw_account_id):
        nonlocal provision_calls
        provision_calls += 1
        return account

    monkeypatch.setattr(
        setup_service,
        "S3AccountProvisioningService",
        lambda _db: SimpleNamespace(ensure_provisioned_account=ensure_account),
    )

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE onboarding_journeys"
    ) as matching_statements:
        setup_service.OnboardingSetupService(guided)._account(user, row, ep)

    assert len(matching_statements) >= 3
    assert provision_calls == 1
    persisted = db_session.get(OnboardingJourney, journey.id, populate_existing=True)
    assert persisted.pending_step is None
    assert persisted.resources["account_id"] == account.id


def test_onboarding_manager_browser_access_retries_sqlite_busy_without_reassigning(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(db_session)
    account = make_s3_account(
        db_session,
        name="sample-account",
        storage_endpoint_id=ep.id,
        rgw_account_id="RGW80000000000000002",
    )
    db_session.add(account)
    db_session.flush()
    link = UserS3Account(
        user_id=user.id,
        account_id=account.id,
        manager_role="account_administrator",
        allow_manager_browser_data_access=False,
    )
    db_session.add(link)
    db_session.commit()
    assignment_calls = 0
    service = setup_service.OnboardingSetupService(guided)

    def assign_account(*_args, **_kwargs):
        nonlocal assignment_calls
        assignment_calls += 1

    monkeypatch.setattr(service.user_associations, "assign_account", assign_account)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE user_s3_accounts"
    ) as matching_statements:
        service._assign_account_access(
            user,
            SimpleNamespace(id=str(uuid4())),
            SimpleNamespace(manager=True, portal=False),
            account,
        )

    assert len(matching_statements) == 2
    assert assignment_calls == 1
    persisted = db_session.get(UserS3Account, link.id, populate_existing=True)
    assert persisted.allow_manager_browser_data_access is True


def test_onboarding_mark_configured_retries_sqlite_busy(guided, db_session):
    user = actor(db_session)
    journey = save(guided, user, manager=True)
    row = guided.get(user, journey.id)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE onboarding_journeys"
    ) as matching_statements:
        setup_service.OnboardingSetupService(guided)._mark_configured(row)

    assert len(matching_statements) == 2
    persisted = db_session.get(OnboardingJourney, journey.id, populate_existing=True)
    assert persisted.configured_at is not None
    assert persisted.pending_step is None


def test_apply_requires_explicit_service_identity_mode():
    with pytest.raises(ValidationError, match="service_identity_mode"):
        OnboardingApply(
            revision=1,
            confirmed=True,
            review_token="x" * 64,
        )


def lock_feature(db, field):
    from app.models.deployment_configuration import DeploymentManifest
    from app.services.deployment_configuration_service import DeploymentConfigurationService

    DeploymentConfigurationService(db).apply(
        DeploymentManifest(schema_version=1, revision=1, features={field: False})
    )


def account_feature_config(*, iam=True):
    return (
        "features:\n"
        "  admin:\n    enabled: true\n"
        "  account:\n    enabled: true\n"
        f"  iam:\n    enabled: {'true' if iam else 'false'}\n"
    )


def test_status_is_per_user_and_latest_journey_controls_completion(guided, db_session):
    user = actor(db_session)
    other = actor(db_session)
    configured = save(
        guided,
        user,
        endpoint_url="https://configured.example.test",
        private_connection=True,
    )
    configured_row = db_session.get(OnboardingJourney, configured.id)
    configured_row.configured_at = utcnow()
    db_session.commit()

    assert guided.status(user).complete is True
    assert guided.status(user).journeys[0].id == configured.id
    assert guided.status(other).complete is False

    draft = save(
        guided,
        user,
        endpoint_url="https://new.example.test",
        private_connection=True,
    )
    assert guided.status(user).complete is False
    assert guided.status(user).journeys[0].id == draft.id
    assert guided.dismiss(user).dismissed is True
    assert guided.status(other).dismissed is False
    assert guided.dismiss(user, False).dismissed is False


def test_preview_is_secret_free_and_does_not_mutate_storage(guided, db_session):
    preview = guided.preview_draft(
        actor(db_session),
        OnboardingDraft(
            endpoint_url="https://storage.example.test",
            private_connection=True,
        ),
    )

    assert "create_ceph_endpoint" in preview.changes
    assert "create_private_connection" in preview.changes
    assert preview.blockers == []
    assert len(preview.review_token) == 64
    assert db_session.scalar(sa.select(sa.func.count()).select_from(OnboardingJourney)) == 0
    assert db_session.scalar(sa.select(sa.func.count()).select_from(StorageEndpoint)) == 0
    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Connection)) == 0
    assert db_session.scalar(sa.select(sa.func.count()).select_from(AuditLog)) == 0
    assert "secret" not in preview.model_dump_json().lower()


def test_preview_blocks_private_connections_when_global_feature_is_disabled(
    guided,
    db_session,
):
    settings = settings_service.load_app_settings_for_db(db_session)
    settings.general.private_s3_connections_enabled = False
    settings_service.save_app_settings_for_db(db_session, settings)

    preview = guided.preview_draft(
        actor(db_session),
        OnboardingDraft(
            endpoint_url="https://storage.example.test",
            private_connection=True,
            ceph_admin=True,
        ),
    )

    assert "private_s3_connections_disabled" in preview.blockers
    assert "create_private_connection" not in preview.changes
    assert "grant_ceph_admin_access" in preview.changes


def test_preview_requires_a_selected_setup_option(guided, db_session):
    result = guided.preview_draft(
        actor(db_session),
        OnboardingDraft(endpoint_url="https://storage.example.test"),
    )
    assert result.blockers == ["selection_required"]


def test_preview_does_not_block_editable_ceph_choices_when_credentials_are_missing(
    guided, db_session
):
    user = actor(db_session)
    ep = endpoint(db_session)

    result = guided.preview_draft(
        user,
        OnboardingDraft(
            endpoint_id=ep.id,
            manager=True,
            supervision=True,
            ceph_admin=True,
        ),
    )

    assert result.blockers == []
    assert "validate_ceph_account_api" in result.changes
    assert "validate_supervision" in result.changes
    assert "configure_ceph_admin_credentials" in result.changes


def test_preview_blocks_locked_ceph_account_when_credentials_and_features_are_missing(
    guided, db_session
):
    user = actor(db_session)
    ep = endpoint(
        db_session,
        features=("features:\n"
            "  admin:\n    enabled: false\n"
            "  account:\n    enabled: false\n"
            "  iam:\n    enabled: false\n"),
    )
    ep.is_editable = False
    db_session.commit()

    result = guided.preview_draft(
        user,
        OnboardingDraft(endpoint_id=ep.id, manager=True),
    )

    assert result.changes[:2] == [
        "configure_endpoint_service_identities",
        "validate_ceph_account_api",
    ]
    assert result.blockers == [
        "endpoint_credentials_locked",
        "endpoint_features_locked",
    ]


def test_endpoint_prepare_rejects_missing_selected_endpoint(guided, db_session):
    missing_endpoint_id = (
        db_session.scalar(sa.select(sa.func.max(StorageEndpoint.id))) or 0
    ) + 1
    setup = OnboardingEndpointSetupService(guided)
    draft = OnboardingDraft(endpoint_id=missing_endpoint_id, manager=True)
    payload = OnboardingApply(
        revision=1,
        confirmed=True,
        review_token="x" * 64,
        service_identity_mode="managed",
    )

    with pytest.raises(OnboardingError, match="endpoint_unavailable"):
        setup.prepare(
            SimpleNamespace(),
            SimpleNamespace(resources={}),
            draft,
            payload,
        )


@pytest.mark.parametrize("option", ["manager", "portal", "supervision", "ceph_admin"])
def test_endpoint_prepare_rejects_non_ceph_endpoint_for_ceph_workflows(
    guided, db_session, option
):
    ep = endpoint(db_session, provider="other")
    setup = OnboardingEndpointSetupService(guided)
    draft = OnboardingDraft(endpoint_id=ep.id, **{option: True})
    payload = OnboardingApply(
        revision=1,
        confirmed=True,
        review_token="x" * 64,
        service_identity_mode="managed",
    )

    with pytest.raises(OnboardingError, match="ceph_endpoint_required"):
        setup.prepare(
            SimpleNamespace(),
            SimpleNamespace(resources={}),
            draft,
            payload,
        )


def test_environment_lock_blocks_before_setup_runs(guided, db_session, monkeypatch):
    user = actor(db_session)
    lock_feature(db_session, "browser_enabled")
    journey = save(
        guided,
        user,
        endpoint_url="https://storage.example.test",
        private_connection=True,
    )
    monkeypatch.setattr(
        setup_service.OnboardingSetupService,
        "configure",
        lambda *_args, **_kwargs: pytest.fail("blocked setup ran"),
    )

    with pytest.raises(OnboardingError, match="deployment_locked"):
        apply(
            guided,
            user,
            journey,
            service_identity_mode="managed",
            private_access_key="private-ak",
            private_secret_key="private-sk",
        )
    assert db_session.scalar(sa.select(sa.func.count()).select_from(StorageEndpoint)) == 0


def test_admin_profile_onboarding_respects_installation_feature_locks(guided, db_session):
    lock_feature(db_session, "portal_enabled")
    result = guided.preview_draft(
        actor(db_session),
        OnboardingDraft(endpoint_url="https://storage.example.test", portal=True),
    )

    assert "deployment_locked:portal_enabled" in result.blockers


def test_admin_profile_keeps_shared_user_workspace_settings_in_onboarding_requirements():
    draft = OnboardingDraft(
        manager=True,
        portal=True,
        private_connection=True,
    )

    assert required_onboarding_feature_fields(draft) == (
        "manager_enabled",
        "browser_enabled",
        "browser_manager_enabled",
        "portal_enabled",
        "browser_portal_enabled",
        "browser_root_enabled",
    )


def test_private_only_new_endpoint_does_not_configure_admin_credentials(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_args, **_kwargs: detection(admin=False, account=False),
    )
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)
    original_serialize = StorageEndpointQueryService.serialize_endpoint
    monkeypatch.setattr(
        StorageEndpointQueryService,
        "serialize_endpoint",
        lambda self, row, **_kwargs: original_serialize(
            self, row, include_admin_ops_permissions=False
        ),
    )
    journey = save(
        guided,
        user,
        endpoint_url="https://private-only.example.test",
        private_connection=True,
    )

    result = apply(
        guided,
        user,
        journey,
        service_identity_mode="managed",
        private_access_key="private-ak",
        private_secret_key="private-sk",
    )

    assert result.configured
    assert result.draft.endpoint_id is not None
    ep = db_session.get(StorageEndpoint, result.draft.endpoint_id)
    progress = db_session.get(OnboardingJourney, journey.id)
    assert progress.resources["endpoint_created"] is True
    assert "endpoint_id" not in progress.resources
    assert "endpoint_name" not in progress.resources
    assert ep.admin_access_key is None and ep.admin_secret_key is None
    connection = db_session.get(S3Connection, progress.resources["connection_id"])
    assert connection.created_by_user_id == user.id
    assert connection.is_shared is False
    assert connection.access_browser and connection.access_manager
    assert user.can_create_manual_private_connections

    assert progress.draft["endpoint_id"] == ep.id
    assert progress.draft["endpoint_url"] == ""
    serialized = " ".join(
        [
            result.model_dump_json(),
            json.dumps(progress.draft, sort_keys=True),
            json.dumps(progress.resources, sort_keys=True),
            *[
                str(row.audit_metadata or {})
                for row in db_session.scalars(sa.select(AuditLog)).all()
            ],
        ]
    )
    for secret in ("private-ak", "private-sk"):
        assert secret not in serialized


def test_manager_and_portal_share_one_sample_account_with_independent_roles(
    guided, db_session, monkeypatch
):
    settings = AppSettings()
    settings.general.rgw_account_id_prefix = "7"
    db_session.execute(
        sa.update(AppSetting)
        .where(AppSetting.key == "default")
        .values(payload=settings.model_dump(mode="json"))
    )
    db_session.commit()
    monkeypatch.setattr("app.utils.rgw_identifiers.secrets.randbelow", lambda _limit: 42)
    user = actor(db_session)
    ep = endpoint(
        db_session,
        features=account_feature_config(iam=True),
    )
    monkeypatch.setattr(guided.endpoints, "detect_features", lambda *_args, **_kwargs: detection())
    monkeypatch.setattr(
        portal_role_sync_module,
        "sync_portal_role_promotions",
        lambda *_args, **_kwargs: None,
    )

    def ensure_account(payload, rgw_account_id):
        row = make_s3_account(
            db_session,
            name=payload.name,
            storage_endpoint_id=payload.storage_endpoint_id,
            rgw_account_id=rgw_account_id,
            rgw_access_key="root-ak",
            rgw_secret_key="root-sk",
        )
        db_session.add(row)
        db_session.commit()
        return row

    monkeypatch.setattr(
        setup_service,
        "S3AccountProvisioningService",
        lambda _db: SimpleNamespace(ensure_provisioned_account=ensure_account),
    )
    monkeypatch.setattr(
        setup_service,
        "PortalService",
        lambda _db: SimpleNamespace(
            get_portal_credentials=lambda *_args, **_kwargs: ("portal-ak", "portal-sk")
        ),
    )

    result = apply(
        guided,
        user,
        save(guided, user, endpoint_id=ep.id, manager=True, portal=True),
        service_identity_mode="managed",
        admin_access_key="admin-ak",
        admin_secret_key="admin-sk",
    )

    assert result.configured
    db_session.refresh(ep)
    assert ep.admin_access_key == "admin-ak"
    assert ep.admin_secret_key == "admin-sk"
    assert ep.service_identity("ceph_admin") is None
    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Account)) == 1
    progress = db_session.get(OnboardingJourney, result.id)
    account = db_session.get(S3Account, progress.resources["account_id"])
    assert "rgw_account_id" not in progress.resources
    assert "account_name" not in progress.resources
    assert account.rgw_account_id == "RGW70000000000000042"
    assert account.name == onboarding_sample_account_name(account.rgw_account_id)
    link = db_session.scalars(
        sa.select(UserS3Account).where(
            UserS3Account.user_id == user.id,
            UserS3Account.account_id == account.id,
        )
    ).one()
    assert link.manager_role == "account_administrator"
    assert link.portal_role == "portal_manager"
    assert link.allow_manager_browser_data_access is True
    app_settings = settings_service.load_app_settings_for_db(db_session)
    assert app_settings.general.manager_enabled is True
    assert app_settings.general.browser_enabled is True
    assert app_settings.general.browser_manager_enabled is True
    assert result.links["manager"] == f"/manager/buckets?ctx={account.id}"
    assert result.links["portal"] == f"/portal/storage-spaces?project={account.id}"


def test_onboarding_rejects_admin_ops_without_required_provisioning_caps(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(
        db_session,
        admin_access_key="admin-ak",
        admin_secret_key="admin-sk",
        features=account_feature_config(iam=True),
    )
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_args, **_kwargs: detection(
            admin_ops_permissions=StorageEndpointAdminOpsPermissions(
                users_read=True,
                users_write=True,
                accounts_read=True,
                accounts_write=False,
                buckets_read=True,
                buckets_write=True,
                usage_read=False,
                usage_write=False,
            )
        ),
    )

    journey = save(guided, user, endpoint_id=ep.id, manager=True)
    with pytest.raises(OnboardingError, match="admin_ops_permissions_insufficient"):
        apply(guided, user, journey, service_identity_mode="managed")


@pytest.mark.parametrize(
    "manager,portal,expected_manager,expected_portal",
    [
        (True, False, "account_administrator", None),
        (False, True, None, "portal_manager"),
    ],
)
def test_manager_and_portal_role_axes_remain_independent(
    guided,
    db_session,
    monkeypatch,
    manager,
    portal,
    expected_manager,
    expected_portal,
):
    user = actor(db_session)
    ep = endpoint(
        db_session,
        admin_access_key="admin-ak",
        admin_secret_key="admin-sk",
        features=account_feature_config(iam=True),
    )
    monkeypatch.setattr(guided.endpoints, "detect_features", lambda *_args, **_kwargs: detection())
    monkeypatch.setattr(
        portal_role_sync_module,
        "sync_portal_role_promotions",
        lambda *_args, **_kwargs: None,
    )

    def ensure_account(payload, rgw_account_id):
        row = make_s3_account(
            db_session,
            name=payload.name,
            storage_endpoint_id=payload.storage_endpoint_id,
            rgw_account_id=rgw_account_id,
            rgw_access_key="root-ak",
            rgw_secret_key="root-sk",
        )
        db_session.add(row)
        db_session.commit()
        return row

    monkeypatch.setattr(
        setup_service,
        "S3AccountProvisioningService",
        lambda _db: SimpleNamespace(ensure_provisioned_account=ensure_account),
    )
    monkeypatch.setattr(
        setup_service,
        "PortalService",
        lambda _db: SimpleNamespace(
            get_portal_credentials=lambda *_args, **_kwargs: ("portal-ak", "portal-sk")
        ),
    )

    result = apply(
        guided,
        user,
        save(guided, user, endpoint_id=ep.id, manager=manager, portal=portal),
        service_identity_mode="managed",
    )
    progress = db_session.get(OnboardingJourney, result.id)
    link = db_session.scalars(
        sa.select(UserS3Account).where(
            UserS3Account.user_id == user.id,
            UserS3Account.account_id == progress.resources["account_id"],
        )
    ).one()
    assert link.manager_role == expected_manager
    assert link.portal_role == expected_portal
    assert link.allow_manager_browser_data_access is manager


@pytest.mark.parametrize(
    ("admin_credentials", "error"),
    [
        ({}, "endpoint_admin_credentials_required"),
        (
            {"admin_access_key": "admin-ak", "admin_secret_key": "admin-sk"},
            "supervision_admin_ops_permissions_insufficient",
        ),
    ],
)
def test_external_supervision_requires_admin_ops_lookup_permissions(
    guided, db_session, monkeypatch, admin_credentials, error,
):
    user = actor(db_session)
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_: detection(
            admin_ops_permissions=detection().admin_ops_permissions.model_copy(
                update={"accounts_read": False},
            ),
        ),
    )
    journey = save(guided, user, endpoint_url="https://new.example.test", supervision=True)

    with pytest.raises(OnboardingError, match=error):
        apply(
            guided,
            user,
            journey,
            service_identity_mode="external",
            supervision_access_key="supervision-ak",
            supervision_secret_key="supervision-sk",
            **admin_credentials,
        )

    assert db_session.scalar(sa.select(StorageEndpoint.id)) is None


def test_supervision_credentials_are_validated_stored_and_enable_endpoint_features(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(db_session)
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_args, **_kwargs: detection(),
    )

    result = apply(
        guided,
        user,
        save(guided, user, endpoint_id=ep.id, supervision=True),
        admin_access_key="admin-ak", admin_secret_key="admin-sk",
        service_identity_mode="external", runtime_access_key="runtime-ak", runtime_secret_key="runtime-sk",
        supervision_access_key="supervision-ak",
        supervision_secret_key="supervision-sk",
    )

    assert result.configured
    db_session.refresh(ep)
    supervision = ep.service_identity("supervision")
    assert supervision.access_key == "supervision-ak"
    assert supervision.secret_key == "supervision-sk"
    assert ep.admin_access_key == "admin-ak"
    assert ep.service_identity("ceph_admin") is None
    flags = resolve_feature_flags(ep)
    assert flags.usage_enabled is True
    assert flags.metrics_enabled is True


def test_new_endpoint_keeps_ceph_admin_credentials_separate_from_admin_ops(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_args, **_kwargs: detection(),
    )

    result = apply(
        guided,
        user,
        save(
            guided,
            user,
            endpoint_url="https://ceph-admin-only.example.test",
            ceph_admin=True,
        ),
        service_identity_mode="managed",
        admin_access_key="admin-ak", admin_secret_key="admin-sk",
        ceph_admin_access_key="ceph-ak", ceph_admin_secret_key="ceph-sk",
    )

    assert result.draft.endpoint_id is not None
    ep = db_session.get(StorageEndpoint, result.draft.endpoint_id)
    assert result.configured
    assert ep.admin_access_key == "admin-ak"
    assert ep.admin_secret_key == "admin-sk"
    ceph_admin = ep.service_identity("ceph_admin")
    assert ceph_admin.access_key != ep.admin_access_key
    assert ceph_admin.mode == "external"
    assert ceph_admin.access_key == "ceph-ak" and ceph_admin.secret_key == "ceph-sk"
    assert ceph_admin.secret_key
    db_session.refresh(user)
    assert user.can_access_ceph_admin is True


def test_onboarding_rejects_partial_supervision_credentials(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(db_session)
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_args, **_kwargs: detection(),
    )
    journey = save(guided, user, endpoint_id=ep.id, supervision=True)

    with pytest.raises(OnboardingError, match="credentials_required"):
        apply(
            guided,
            user,
            journey,
            service_identity_mode="managed",
            supervision_access_key="supervision-ak",
        )


def test_onboarding_allows_metrics_without_usage_data_for_supervision(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(db_session)
    ep.service_identities.append(
        service_identity(
            "supervision",
            "supervision-ak",
            "supervision-sk",
        )
    )
    db_session.commit()
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_args, **_kwargs: detection().model_copy(
            update={"usage": False, "usage_error": "no usage data"}
        ),
    )

    result = apply(guided, user, save(guided, user, endpoint_id=ep.id, supervision=True), service_identity_mode="managed", admin_access_key="admin-ak", admin_secret_key="admin-sk")
    assert result.configured
    assert resolve_feature_flags(ep).metrics_enabled


def test_ceph_admin_requires_valid_dedicated_identity_and_grants_access(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(
        db_session,
        admin_access_key="admin-ak", admin_secret_key="admin-sk",
    )
    monkeypatch.setattr(guided.endpoints, "detect_features", lambda *_args, **_kwargs: detection())
    result = apply(guided, user, save(guided, user, endpoint_id=ep.id, ceph_admin=True), service_identity_mode="managed", ceph_admin_access_key="ceph-ak", ceph_admin_secret_key="ceph-sk")
    db_session.refresh(user)
    assert result.configured
    assert user.can_access_ceph_admin is True
    assert result.links["ceph_admin"] == f"/ceph-admin?ep={ep.id}"

    denied_user = actor(db_session)
    denied_endpoint = endpoint(
        db_session,
        admin_access_key="admin-ak", admin_secret_key="admin-sk",
    )
    denied = save(guided, denied_user, endpoint_id=denied_endpoint.id, ceph_admin=True)
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_args, **_kwargs: detection(
            ceph_admin="denied",
            admin_ops_permissions=StorageEndpointAdminOpsPermissions(
                users_read=True,
                users_write=False,
                buckets_read=False,
                buckets_write=False,
                accounts_read=True,
                accounts_write=False,
                usage_read=False,
                usage_write=False,
            ),
        ),
    )
    with pytest.raises(OnboardingError, match="ceph_identity_denied"):
        apply(guided, denied_user, denied, service_identity_mode="managed", ceph_admin_access_key="ceph-ak", ceph_admin_secret_key="ceph-sk")
    db_session.refresh(denied_user)
    assert denied_user.can_access_ceph_admin is False


def test_ceph_admin_onboarding_reuses_keys_with_read_only_admin_ops(guided, db_session, monkeypatch):
    from copy import deepcopy
    from app.services.endpoint_service_identities import get_endpoint_bootstrap_rgw_client

    user = actor(db_session)
    ep = endpoint(
        db_session,
        admin_access_key="admin-ak",
        admin_secret_key="admin-sk",
        service_identities=[
            service_identity("runtime", "runtime-ak", "runtime-sk", mode="external"),
            service_identity("supervision", "supervision-ak", "supervision-sk", mode="external"),
            service_identity("ceph_admin", "ceph-ak", "ceph-sk", mode="external"),
        ],
    )
    rgw = get_endpoint_bootstrap_rgw_client(ep)
    rgw.users["operator"]["caps"] = "users=read;accounts=read"
    before = deepcopy(rgw.users)
    monkeypatch.setattr(
        guided.endpoints,
        "detect_features",
        lambda *_args, **_kwargs: detection(
            admin_ops_permissions=StorageEndpointAdminOpsPermissions(
                users_read=True,
                users_write=False,
                buckets_read=False,
                buckets_write=False,
                accounts_read=True,
                accounts_write=False,
                usage_read=False,
                usage_write=False,
            )
        ),
    )

    result = apply(guided, user, save(guided, user, endpoint_id=ep.id, ceph_admin=True), service_identity_mode="external")
    assert result.configured and user.can_access_ceph_admin
    assert ep.service_identity("ceph_admin").mode == "external"
    assert ep.service_identity("ceph_admin").status == "ready"
    assert rgw.users == before


def test_review_token_and_revision_prevent_stale_apply(guided, db_session, monkeypatch):
    user = actor(db_session)
    ep = endpoint(db_session)
    monkeypatch.setattr(guided.endpoints, "detect_features", lambda *_args, **_kwargs: detection())
    journey = save(guided, user, endpoint_id=ep.id, private_connection=True)

    with pytest.raises(OnboardingError, match="review_changed"):
        guided.apply(
            user,
            journey.id,
            OnboardingApply(
                revision=journey.revision,
                confirmed=True,
                review_token="0" * 64,
                service_identity_mode="managed",
                private_access_key="private-ak",
                private_secret_key="private-sk",
            ),
        )

    edited = guided.save(
        user,
        journey.id,
        OnboardingSave(
            revision=journey.revision,
            draft=journey.draft.model_copy(update={"force_path_style": False}),
        ),
    )
    assert edited.revision == journey.revision + 1
    with pytest.raises(OnboardingError, match="stale_revision"):
        apply(
            guided,
            user,
            journey,
            service_identity_mode="managed",
            private_access_key="private-ak",
            private_secret_key="private-sk",
        )


def test_onboarding_draft_edit_requires_reconciliation_after_endpoint_name_checkpoint(
    guided, db_session
):
    user = actor(db_session)
    journey = save(
        guided,
        user,
        endpoint_url="https://first.example.test",
        private_connection=True,
    )
    row = guided.get(user, journey.id)
    guided.checkpoint(row, endpoint_name="first")

    with pytest.raises(OnboardingError, match="configuration_reconciliation_required"):
        guided.save(
            user,
            journey.id,
            OnboardingSave(
                revision=journey.revision,
                draft=journey.draft.model_copy(
                    update={"endpoint_url": "https://second.example.test"}
                ),
            ),
        )


def test_configured_apply_is_idempotent_and_does_not_duplicate_private_connection(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(db_session)
    monkeypatch.setattr(guided.endpoints, "detect_features", lambda *_args, **_kwargs: detection())
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)
    journey = save(guided, user, endpoint_id=ep.id, private_connection=True)
    first = apply(
        guided,
        user,
        journey,
        service_identity_mode="managed",
        private_access_key="private-ak",
        private_secret_key="private-sk",
    )
    first_resources = dict(db_session.get(OnboardingJourney, first.id).resources)
    second = guided.apply(
        user,
        first.id,
        OnboardingApply(
            revision=first.revision,
            confirmed=True,
            review_token="0" * 64,
            service_identity_mode="managed",
            private_access_key="private-ak",
            private_secret_key="private-sk",
        ),
    )
    assert second.configured
    assert db_session.get(OnboardingJourney, second.id).resources == first_resources
    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Connection)) == 1


def test_private_connection_checkpoint_retries_sqlite_busy_atomically(
    guided, db_session, monkeypatch
):
    user = actor(db_session)
    ep = endpoint(db_session)
    probe_calls = 0

    def probe_once(*_args):
        nonlocal probe_calls
        probe_calls += 1
        assert not db_session.in_transaction()
        return False

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe_once)
    journey = save(guided, user, endpoint_id=ep.id, private_connection=True)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE onboarding_journeys"
    ) as matching_statements:
        result = apply(
            guided,
            user,
            journey,
            service_identity_mode="managed",
            private_access_key="private-ak",
            private_secret_key="private-sk",
        )

    assert result.configured
    assert len(matching_statements) >= 2
    assert probe_calls == 1
    persisted = db_session.get(OnboardingJourney, journey.id, populate_existing=True)
    connection_id = persisted.resources["connection_id"]
    assert db_session.get(S3Connection, connection_id) is not None
    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Connection)) == 1


def test_cross_admin_journeys_are_isolated(guided, db_session):
    user = actor(db_session)
    other = actor(db_session)
    journey = save(
        guided,
        user,
        endpoint_url="https://storage.example.test",
        private_connection=True,
    )
    with pytest.raises(OnboardingError, match="journey_not_found"):
        guided.get(other, journey.id)
    assert guided.status(other).journeys == []


def test_required_features_are_minimal_and_supported(guided, db_session):
    all_fields = set().union(*REQUIRED_FEATURES.values())
    assert all_fields == {
        "manager_enabled",
        "portal_enabled",
        "ceph_admin_enabled",
        "browser_enabled",
        "browser_root_enabled",
        "browser_manager_enabled",
        "browser_portal_enabled",
    }
    with pytest.raises(ValueError, match="Unsupported"):
        settings_service.enable_onboarding_features(
            db_session, ("require_passkey_for_admins",)
        )


@pytest.mark.parametrize("provider", ["aws", "other"])
def test_private_generic_onboarding_requires_no_ceph_credentials(guided, db_session, monkeypatch, provider):
    user = actor(db_session)
    ep = endpoint(db_session, provider=provider)
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)
    monkeypatch.setattr(guided.endpoints, "detect_features", lambda *_: pytest.fail("private path inspected Ceph"))
    result = apply(guided, user, save(guided, user, endpoint_id=ep.id, private_connection=True),
                   service_identity_mode="external", private_access_key="PRIVATE", private_secret_key="PRIVATE-SECRET")
    assert result.configured and not ep.service_identities


@pytest.mark.parametrize("usage", [False, True])
def test_external_onboarding_reuses_stored_pairs_on_env_endpoint_already_supervised(guided, db_session, monkeypatch, usage):
    user = actor(db_session)
    ep = endpoint(db_session, admin_access_key="admin-ak", admin_secret_key="admin-sk",
                  service_identities=[service_identity("runtime", "runtime-ak", "runtime-sk"), service_identity("supervision", "supervision-ak", "supervision-sk")],
                  features=f"features:\n  metrics:\n    enabled: true\n  usage:\n    enabled: {str(usage).lower()}\n")
    ep.is_editable = False
    db_session.commit()
    monkeypatch.setattr(guided.endpoints, "detect_features", lambda *_: detection())
    result = apply(guided, user, save(guided, user, endpoint_id=ep.id, supervision=True), service_identity_mode="external")
    assert result.configured
    assert all(row.status == "ready" for row in ep.service_identities)
    assert "runtime-sk" not in result.model_dump_json() and "supervision-sk" not in result.model_dump_json()


@pytest.mark.parametrize("usage_data", [False, True])
def test_managed_onboarding_detects_usage_after_provisioning_without_admin_usage_caps(
    guided, db_session, monkeypatch, usage_data,
):
    user = actor(db_session)
    rgw = FakeRGW()
    rgw.users["operator"]["caps"] = "users=read,write;accounts=read,write;buckets=write"
    if usage_data:
        rgw.usage_payload = {"summary": [{"user": "pilot", "categories": [{"ops": 1}]}]}
    monkeypatch.setattr("app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client", lambda _: rgw)
    monkeypatch.setattr("app.services.storage_endpoints_service.get_rgw_admin_client", lambda **kwargs: rgw.signed(kwargs["access_key"]))
    monkeypatch.setattr("app.services.rgw_admin.get_rgw_admin_client", lambda **kwargs: rgw.signed(kwargs["access_key"]))

    result = apply(guided, user, save(guided, user, endpoint_url="https://new.example.test", supervision=True),
                   service_identity_mode="managed", admin_access_key="ADMIN", admin_secret_key="ADMIN-SECRET")

    assert result.configured
    assert result.draft.endpoint_id is not None
    ep = db_session.get(StorageEndpoint, result.draft.endpoint_id)
    assert {identity.kind for identity in ep.service_identities} == {"runtime", "supervision"}
    assert ep.service_identity("supervision").status == "ready"
    assert ep.service_identity("runtime").status == "not_provisioned"
    assert resolve_feature_flags(ep).metrics_enabled
    assert resolve_feature_flags(ep).usage_enabled is usage_data
    usages = [call for call in rgw.calls if call[0] == "usage"]
    assert usages and all(call[1] == ep.service_identity("supervision").access_key for call in usages)


@pytest.mark.parametrize("mode", ["managed", "external"])
def test_ceph_admin_only_setup_needs_only_its_dedicated_pair(guided, db_session, monkeypatch, mode):
    user = actor(db_session)
    monkeypatch.setattr(guided.endpoints, "detect_features", lambda *_: detection())
    result = apply(guided, user, save(guided, user, endpoint_url="https://ceph-only.example.test", ceph_admin=True),
                   service_identity_mode=mode, ceph_admin_access_key="ceph-ak", ceph_admin_secret_key="ceph-sk")
    assert result.draft.endpoint_id is not None
    ep = db_session.get(StorageEndpoint, result.draft.endpoint_id)
    assert result.configured and user.can_access_ceph_admin
    assert ep.admin_access_key is None and ep.admin_secret_key is None
    assert ep.service_identity("ceph_admin").status == "ready"
    for kind in ("runtime", "supervision"):
        identity = ep.service_identity(kind)
        assert identity.mode == mode
        assert identity.access_key is None and identity.secret_key is None
        assert identity.last_error is None
    assert not resolve_feature_flags(ep).metrics_enabled
    assert not resolve_feature_flags(ep).usage_enabled
