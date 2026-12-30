# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Optimistic-concurrency revision for the persisted application settings."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.core.domain_enums import UserRole
from app.db import User
from app.main import app
from app.models.app_settings import AppSettings
from app.models.deployment_configuration import DeploymentManifest
from app.routers import dependencies
from app.routers.admin import settings as admin_settings
from app.services import app_settings_service
from app.services.app_settings_service import (
    AppSettingsStaleError,
    get_app_settings_revision_for_db,
    load_app_settings_with_revision_for_db,
    save_app_settings_for_db,
)
from app.services.deployment_configuration_service import DeploymentConfigurationService
from tests.db_transaction_test_utils import fail_next_sqlite_statement_with_busy_snapshot


def _superadmin_user() -> User:
    return User(
        id=3005,
        email="revision-superadmin@example.com",
        full_name="Revision Super Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )


@pytest.fixture
def revision_client(client):
    app.dependency_overrides[dependencies.get_current_user] = _superadmin_user
    app.dependency_overrides.pop(dependencies.get_current_ui_superadmin, None)
    return client


def _current(db_session) -> AppSettings:
    return app_settings_service.load_app_settings_for_db(db_session)


def test_revision_is_exposed_and_increments_on_save(db_session):
    _settings, revision = load_app_settings_with_revision_for_db(db_session)
    assert revision == get_app_settings_revision_for_db(db_session)

    changed = _current(db_session).model_copy(deep=True)
    changed.general.documentation_base_url = "https://revision.example.test"
    save_app_settings_for_db(db_session, changed, expected_revision=revision)

    assert get_app_settings_revision_for_db(db_session) == revision + 1
    loaded, loaded_revision = load_app_settings_with_revision_for_db(db_session)
    assert loaded.general.documentation_base_url == "https://revision.example.test"
    assert loaded_revision == revision + 1


def test_save_rejects_stale_revision_without_writing(db_session):
    base = _current(db_session)
    _settings, revision = load_app_settings_with_revision_for_db(db_session)

    concurrent = base.model_copy(deep=True)
    concurrent.general.documentation_base_url = "https://concurrent.example.test"
    save_app_settings_for_db(db_session, concurrent)

    stale = base.model_copy(deep=True)
    stale.general.documentation_base_url = "https://stale.example.test"
    with pytest.raises(AppSettingsStaleError):
        save_app_settings_for_db(db_session, stale, expected_revision=revision)

    persisted = _current(db_session)
    assert persisted.general.documentation_base_url == "https://concurrent.example.test"
    assert get_app_settings_revision_for_db(db_session) == revision + 1


def test_concurrent_writers_from_one_base_lose_safely(db_session):
    base = _current(db_session)
    _settings, revision = load_app_settings_with_revision_for_db(db_session)

    first = base.model_copy(deep=True)
    first.general.documentation_base_url = "https://first.example.test"
    save_app_settings_for_db(db_session, first, expected_revision=revision)

    # The second administrator edited a different section but still holds the
    # same stale base; the whole-document revision must reject the write.
    second = base.model_copy(deep=True)
    second.browser.direct_upload_parallelism = 9
    with pytest.raises(AppSettingsStaleError):
        save_app_settings_for_db(db_session, second, expected_revision=revision)

    persisted = _current(db_session)
    assert persisted.general.documentation_base_url == "https://first.example.test"
    assert persisted.browser.direct_upload_parallelism == base.browser.direct_upload_parallelism


def test_onboarding_feature_write_invalidates_stale_drafts(db_session):
    disabled = _current(db_session).model_copy(deep=True)
    disabled.general.manager_enabled = False
    save_app_settings_for_db(db_session, disabled)
    _settings, revision = load_app_settings_with_revision_for_db(db_session)

    changed = app_settings_service.enable_onboarding_features(db_session, ("manager_enabled",))

    assert changed == ["manager_enabled"]
    assert get_app_settings_revision_for_db(db_session) == revision + 1

    stale = disabled.model_copy(deep=True)
    stale.general.documentation_base_url = "https://stale.example.test"
    with pytest.raises(AppSettingsStaleError):
        save_app_settings_for_db(db_session, stale, expected_revision=revision)


def test_deployment_publish_invalidates_stale_drafts(db_session):
    base = _current(db_session)
    _settings, revision = load_app_settings_with_revision_for_db(db_session)

    DeploymentConfigurationService(db_session).apply(
        DeploymentManifest(schema_version=1, revision=1, features={"browser_enabled": True})
    )

    assert get_app_settings_revision_for_db(db_session) == revision + 1
    stale = base.model_copy(deep=True)
    stale.general.documentation_base_url = "https://stale.example.test"
    with pytest.raises(AppSettingsStaleError):
        save_app_settings_for_db(db_session, stale, expected_revision=revision)


def test_revision_survives_sqlite_busy_replay(db_session):
    _settings, revision = load_app_settings_with_revision_for_db(db_session)
    changed = _current(db_session).model_copy(deep=True)
    changed.general.documentation_base_url = "https://replay.example.test"

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE app_settings"
    ) as matching_statements:
        save_app_settings_for_db(db_session, changed, expected_revision=revision)

    assert len(matching_statements) == 2
    assert get_app_settings_revision_for_db(db_session) == revision + 1


def test_get_settings_exposes_revision_header(revision_client, db_session):
    response = revision_client.get("/api/admin/settings")

    assert response.status_code == 200, response.text
    assert response.headers[admin_settings.APP_SETTINGS_REVISION_HEADER] == str(
        get_app_settings_revision_for_db(db_session)
    )


def test_put_with_matching_revision_saves_and_increments(revision_client, db_session):
    revision = get_app_settings_revision_for_db(db_session)
    payload = AppSettings().model_dump(mode="json")
    payload["branding"]["primary_color"] = "#123456"

    response = revision_client.put(
        "/api/admin/settings",
        json=payload,
        headers={admin_settings.APP_SETTINGS_REVISION_HEADER: str(revision)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["branding"]["primary_color"] == "#123456"
    assert get_app_settings_revision_for_db(db_session) == revision + 1


def test_put_without_revision_header_saves_unconditionally(revision_client, db_session):
    revision = get_app_settings_revision_for_db(db_session)
    payload = AppSettings().model_dump(mode="json")
    payload["branding"]["primary_color"] = "#654321"

    response = revision_client.put("/api/admin/settings", json=payload)

    assert response.status_code == 200, response.text
    assert get_app_settings_revision_for_db(db_session) == revision + 1


def test_put_with_stale_revision_is_rejected_before_remote_reconcile(
    revision_client, db_session, monkeypatch
):
    base = _current(db_session)
    revision = get_app_settings_revision_for_db(db_session)
    concurrent = base.model_copy(deep=True)
    concurrent.branding.primary_color = "#0f0f0f"
    save_app_settings_for_db(db_session, concurrent)

    reconcile = Mock(
        return_value={"accounts": 0, "enabled": 0, "disabled": 0, "skipped": 0}
    )
    monkeypatch.setattr(
        admin_settings,
        "PortalService",
        lambda db: SimpleNamespace(
            reconcile_all_portal_server_access_logging=reconcile
        ),
    )
    payload = base.model_dump(mode="json")
    payload["portal"]["feature_policies"]["server_access_logging"] = "disabled"

    response = revision_client.put(
        "/api/admin/settings",
        json=payload,
        headers={admin_settings.APP_SETTINGS_REVISION_HEADER: str(revision)},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"code": "stale_revision"}
    reconcile.assert_not_called()
    assert _current(db_session).branding.primary_color == "#0f0f0f"


def test_stale_revision_is_rejected_before_sensitive_step_up(revision_client, db_session):
    base = _current(db_session)
    revision = get_app_settings_revision_for_db(db_session)
    concurrent = base.model_copy(deep=True)
    concurrent.general.documentation_base_url = "https://concurrent.example.test"
    save_app_settings_for_db(db_session, concurrent)

    payload = base.model_dump(mode="json")
    payload["general"]["ceph_admin_enabled"] = True

    response = revision_client.put(
        "/api/admin/settings",
        json=payload,
        headers={admin_settings.APP_SETTINGS_REVISION_HEADER: str(revision)},
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"code": "stale_revision"}