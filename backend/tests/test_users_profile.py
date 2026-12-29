# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import base64
import hashlib

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.domain_errors import AvatarNotFoundError
from app.core.security import get_password_hash, verify_password
from app.db import AuditLog, UiAsset, User, UserS3Account
from app.core.domain_enums import PortalAccountRole, UserRole
from app.main import app
from app.models.app_settings import AppSettings
from app.routers import dependencies
from app.services.asset_service import AssetService
from app.utils.time import utcnow
from uuid import uuid4
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.s3_account_factory import make_s3_account


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _seed_user(db_session, *, hashed_password: str | None, role: str = UserRole.UI_USER.value) -> User:
    email = f"profile-user-{uuid4().hex[:8]}@example.com"
    user = User(
        email=email,
        full_name="Profile User",
        hashed_password=hashed_password,
        is_active=True,
        role=role,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def test_update_users_me_updates_full_name(client, db_session, monkeypatch):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user
    settings = AppSettings()
    settings.general.allow_user_profile_name_edit = True
    monkeypatch.setattr("app.routers.users.load_app_settings_for_db", lambda _db: settings)

    response = client.patch("/api/users/me", json={"full_name": "Nouveau Nom"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["full_name"] == "Nouveau Nom"
    assert "display_name" not in payload

    db_session.refresh(user)
    assert user.full_name == "Nouveau Nom"


def test_users_me_exposes_gravatar_descriptor_with_initials(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.get("/api/users/me")

    assert response.status_code == 200, response.text
    avatar = response.json()["avatar"]
    digest = hashlib.sha256(user.email.strip().lower().encode("utf-8")).hexdigest()
    assert avatar == {
        "preference": "auto",
        "source": "gravatar",
        "url": f"https://gravatar.com/avatar/{digest}?s=160&d=404&r=g",
        "initials": "PU",
        "updated_at": None,
    }


def test_users_me_prefers_oidc_picture_in_auto_mode(client, db_session):
    user = _seed_user(db_session, hashed_password=None)
    user.picture_url = "https://identity.example.com/profile/avatar.png"
    db_session.commit()
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.get("/api/users/me")

    assert response.status_code == 200, response.text
    assert response.json()["avatar"]["source"] == "provider"
    assert response.json()["avatar"]["url"] == user.picture_url


def test_users_me_can_select_initials_avatar(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch("/api/users/me", json={"avatar_preference": "initials"})

    assert response.status_code == 200, response.text
    assert response.json()["avatar"] == {
        "preference": "initials",
        "source": "initials",
        "url": None,
        "initials": "PU",
        "updated_at": None,
    }


def test_users_me_uploads_serves_and_deletes_profile_avatar(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    uploaded = client.put(
        "/api/users/me/avatar",
        files={"file": ("avatar.png", PNG_1X1, "image/png")},
    )

    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["avatar"]["preference"] == "uploaded"
    assert uploaded.json()["avatar"]["source"] == "uploaded"
    assert uploaded.json()["avatar"]["url"].startswith(f"/users/{user.id}/avatar?v=")

    image = client.get(f"/api/users/{user.id}/avatar")
    assert image.status_code == 200, image.text
    assert image.content == PNG_1X1
    assert image.headers["content-type"] == "image/png"
    assert image.headers["x-content-type-options"] == "nosniff"

    deleted = client.delete("/api/users/me/avatar")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["avatar"]["source"] == "gravatar"
    assert client.get(f"/api/users/{user.id}/avatar").status_code == 404


def test_user_avatar_upload_rolls_back_when_commit_fails(db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            AssetService(db_session).store_user_avatar_image(user, PNG_1X1, "image/png")

    db_session.expire_all()
    assert (
        db_session.scalars(
            select(UiAsset).where(
                UiAsset.owner_kind == "user",
                UiAsset.owner_id == user.id,
            )
        ).first()
        is None
    )


def test_user_avatar_upload_retries_sqlite_busy_snapshot(db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO ui_assets",
    ) as statements:
        AssetService(db_session).store_user_avatar_image(user, PNG_1X1, "image/png")

    assert len(statements) == 2
    asset = db_session.scalars(
        select(UiAsset).where(
            UiAsset.owner_kind == "user",
            UiAsset.owner_id == user.id,
        )
    ).first()
    assert asset is not None
    assert asset.content == PNG_1X1
    assert asset.content_type == "image/png"
    assert asset.source == "uploaded"


def test_avatar_upload_rejects_unsupported_content(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.put(
        "/api/users/me/avatar",
        files={"file": ("avatar.svg", b"<svg></svg>", "image/svg+xml")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Avatar image must be a PNG or JPEG file."


def test_missing_user_avatar_uses_typed_not_found_error(db_session):
    viewer = _seed_user(db_session, hashed_password=get_password_hash("old-password"))

    with pytest.raises(AvatarNotFoundError, match="Avatar not found"):
        AssetService(db_session).user_avatar_image_for_viewer(viewer, viewer.id)


def test_user_avatar_requires_a_shared_portal_account(client, db_session):
    account = make_s3_account(
        db_session,
        name="avatar-account",
        rgw_access_key="ROOT-AK",
        rgw_secret_key="ROOT-SK",
    )
    viewer = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    target = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    outsider = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    db_session.add(
        UiAsset(
            owner_kind="user",
            owner_id=target.id,
            asset_kind="avatar",
            source="uploaded",
            content=PNG_1X1,
            content_type="image/png",
            updated_at=utcnow(),
            created_at=utcnow(),
        )
    )
    db_session.add(account)
    db_session.flush()
    db_session.add_all(
        [
            UserS3Account(
                user_id=viewer.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_USER.value,
            ),
            UserS3Account(
                user_id=target.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_USER.value,
            ),
        ]
    )
    db_session.commit()

    app.dependency_overrides[dependencies.get_current_user] = lambda: viewer
    assert client.get(f"/api/users/{target.id}/avatar").status_code == 200

    app.dependency_overrides[dependencies.get_current_user] = lambda: outsider
    assert client.get(f"/api/users/{target.id}/avatar").status_code == 404


@pytest.mark.parametrize("language", ["en", "fr", "de", "zh"])
def test_update_users_me_updates_ui_language(client, db_session, language):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch("/api/users/me", json={"ui_language": language})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ui_language"] == language

    db_session.refresh(user)
    assert user.ui_language == language
    reloaded = client.get("/api/users/me")
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["ui_language"] == language


def test_update_users_me_clears_ui_language(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    user.ui_language = "fr"
    db_session.add(user)
    db_session.commit()
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch("/api/users/me", json={"ui_language": None})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ui_language"] is None

    db_session.refresh(user)
    assert user.ui_language is None
    audit = db_session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action == "update_profile",
            AuditLog.entity_id == str(user.id),
        )
        .order_by(AuditLog.id.desc())
    ).first()
    assert audit is not None
    assert audit.audit_metadata == {"ui_language": None}


def test_update_users_me_updates_quota_alert_toggle(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch("/api/users/me", json={"quota_alerts_enabled": False})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["quota_alerts_enabled"] is False

    db_session.refresh(user)
    assert user.quota_alerts_enabled is False


def test_users_me_rejects_non_object_stored_ui_preferences(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    user.ui_preferences = "not-an-object"
    db_session.add(user)
    db_session.commit()
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    with pytest.raises(ValidationError):
        client.get("/api/users/me")


def test_update_users_me_updates_ui_preferences(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch(
        "/api/users/me",
        json={
            "ui_preferences": {
                "theme": "dark",
                "selected_portal_account_id": "101",
            }
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ui_preferences"] == {"theme": "dark", "selected_portal_account_id": "101"}

    db_session.refresh(user)
    assert user.ui_preferences == {"selected_portal_account_id": "101", "theme": "dark"}


def test_update_users_me_updates_global_watch_for_admin(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"), role=UserRole.UI_ADMIN.value)
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch("/api/users/me", json={"quota_alerts_global_watch": True})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["quota_alerts_global_watch"] is True

    db_session.refresh(user)
    assert user.quota_alerts_global_watch is True


def test_update_users_me_rejects_global_watch_for_non_admin(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"), role=UserRole.UI_USER.value)
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch("/api/users/me", json={"quota_alerts_global_watch": True})
    assert response.status_code == 400
    assert response.json()["detail"] == "Global quota watch requires admin role"


def test_update_users_me_changes_password_with_current_password(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch(
        "/api/users/me",
        json={
            "current_password": "old-password",
            "new_password": "new-password",
        },
    )
    assert response.status_code == 200, response.text

    db_session.refresh(user)
    assert verify_password("new-password", user.hashed_password)


def test_update_users_me_rejects_wrong_current_password(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch(
        "/api/users/me",
        json={
            "current_password": "bad-password",
            "new_password": "new-password",
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Current password is incorrect"


def test_update_users_me_rejects_password_change_without_local_password(client, db_session):
    user = _seed_user(db_session, hashed_password=None)
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch(
        "/api/users/me",
        json={
            "current_password": "irrelevant",
            "new_password": "new-password",
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Password change is unavailable for this account"


def test_update_users_me_rejects_short_new_password(client, db_session):
    user = _seed_user(db_session, hashed_password=get_password_hash("old-password"))
    app.dependency_overrides[dependencies.get_current_user] = lambda: user

    response = client.patch(
        "/api/users/me",
        json={
            "current_password": "old-password",
            "new_password": "short123",
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Password must be at least 12 characters long"
