# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import sqlite3

import pytest
from pydantic import ValidationError
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError

from app.services.app_settings_service import enable_onboarding_features
from app.core.domain_errors import S3AccountNotFoundError, UiUserNotFoundError
from app.core.security import get_password_hash, verify_password
from app.db import (
    AccountIAMUser,
    AuthSession,
    PortalIAMRevocation,
    S3Account,
    S3Connection,
    S3User,
    StorageEndpoint,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
    UserUiGroup,
)
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, StorageProvider, UserRole
from app.models.admin_listing import AdminOptionListingRequest
from app.models.user import (
    AdminUserListingRequest,
    ManagerToolAccess,
    PASSWORD_POLICY_ERROR,
    S3UserMembership,
    UserCreate,
    UserSelfUpdate,
    UserUpdate,
)
from app.services.user_output_service import UserOutputService
from app.services.user_query_service import UserQueryService
from app.services.user_login_service import UserLoginService
from app.services.user_associations_service import UserAssociationsService
from app.services.user_provisioning_service import UserProvisioningService
from app.services.user_update_service import UserUpdateService
from app.services.auth_session_service import AuthSessionService
from tests.portal_iam_test_support import (
    FakePortalRevocationIAM,
    install_portal_revocation_fakes,
)
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.s3_account_factory import make_s3_account
from tests.s3_connection_factory import custom_endpoint_fields


def _busy_snapshot_error() -> OperationalError:
    original = sqlite3.OperationalError("database is locked")
    original.sqlite_errorcode = sqlite3.SQLITE_BUSY_SNAPSHOT
    return OperationalError("COMMIT", (), original)


def _seed_account(db_session, name: str, rgw_id: str) -> S3Account:
    account = make_s3_account(
        db_session,
        name=name,
        rgw_account_id=rgw_id,
        rgw_access_key=f"AK-{name}",
        rgw_secret_key=f"SK-{name}",
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def _seed_user(db_session, email: str, role: str = UserRole.UI_USER.value, password: str = "supersecret1234") -> User:
    user = User(
        email=email,
        full_name=email.split("@")[0],
        hashed_password=get_password_hash(password),
        is_active=True,
        role=role,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _seed_s3_user(db_session, name: str) -> S3User:
    endpoint = db_session.scalars(
        select(StorageEndpoint).order_by(StorageEndpoint.id.asc())
    ).first()
    if endpoint is None:
        endpoint = StorageEndpoint(
            name="users-service-ceph",
            endpoint_url="https://users-service-ceph.example.test",
            provider=StorageProvider.CEPH.value,
            is_default=True,
        )
        db_session.add(endpoint)
        db_session.flush()
    entry = S3User(
        name=name,
        rgw_user_uid=f"{name}-uid",
        rgw_access_key=f"{name}-AK",
        rgw_secret_key=f"{name}-SK",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(entry)
    db_session.commit()
    db_session.refresh(entry)
    return entry


def _seed_connection(db_session, *, created_by_user_id: int, name: str, is_shared: bool) -> S3Connection:
    entry = S3Connection(
        created_by_user_id=created_by_user_id,
        name=name,
        is_shared=is_shared,
        **custom_endpoint_fields(f"https://{name}.example.test"),
        access_key_id=f"AK-{name}",
        secret_access_key=f"SK-{name}",
    )
    db_session.add(entry)
    db_session.commit()
    db_session.refresh(entry)
    return entry


def _create_user_payload(**overrides):
    payload = {
        "email": "canonical@example.com",
        "password": "verylongpass123",
        "role": UserRole.UI_USER.value,
        "can_access_ceph_admin": False,
        "can_access_storage_ops": False,
        "can_create_manual_private_connections": False,
        "allow_multisite_endpoint_switching": False,
        "manager_tool_access": ManagerToolAccess(),
        "browser_advanced_features_enabled": False,
    }
    payload.update(overrides)
    return payload


def test_create_user_and_authenticate(db_session):
    service = UserProvisioningService(db_session)

    with pytest.raises(ValueError, match=PASSWORD_POLICY_ERROR):
        service.create_user(
            UserCreate(**_create_user_payload(email="short@example.com", password="short", full_name="Short"))
        )

    with pytest.raises(ValidationError):
        UserCreate(
            **_create_user_payload(
                email="invalid-role@example.com",
                full_name="Invalid",
                role="bad-role",  # type: ignore[arg-type]
            )
        )

    with pytest.raises(ValidationError):
        UserUpdate(role="admin")  # type: ignore[arg-type]

    created = service.create_user(
        UserCreate(
            email="ui-admin@example.com",
            password="verylongpass123",
            full_name="UI Admin",
            role=UserRole.UI_ADMIN.value,
            can_access_ceph_admin=True,
            can_access_storage_ops=True,
            can_create_manual_private_connections=True,
            allow_multisite_endpoint_switching=True,
            manager_tool_access={
                "bucket_compare": True,
                "bucket_integrity_check": True,
                "bucket_migration": True,
                "feature_rules": True,
                "bucket_purge": True,
            },
            browser_advanced_features_enabled=False,
        )
    )
    assert created.role == UserRole.UI_ADMIN.value
    assert created.can_access_ceph_admin is True
    assert created.can_access_storage_ops is True
    assert created.can_access_manager_bucket_compare is True
    assert created.can_access_manager_bucket_integrity_check is True
    assert created.can_access_manager_bucket_migration is True
    assert created.can_access_manager_feature_rules is True
    assert created.can_access_manager_bucket_purge is True
    assert created.can_create_manual_private_connections is True
    assert created.allow_multisite_endpoint_switching is True

    login = UserLoginService(db_session)
    assert login.authenticate_password("ui-admin@example.com", "wrong-password") is None
    authenticated = login.authenticate_password("ui-admin@example.com", "verylongpass123")
    assert authenticated is not None
    assert authenticated.last_login_at is not None


def test_authenticate_password_retries_last_login_on_sqlite_busy(db_session):
    user = _seed_user(
        db_session,
        "login-busy@example.com",
        password="verylongpass123",
    )
    with fail_next_sqlite_statement_with_busy_snapshot(db_session, "UPDATE users") as statements:
        authenticated = UserLoginService(db_session).authenticate_password(
            user.email,
            "verylongpass123",
        )

    assert len(statements) == 2
    assert authenticated is not None
    assert authenticated.last_login_at is not None


def test_create_user_stores_canonical_email_and_rejects_case_variant(db_session):
    service = UserProvisioningService(db_session)
    created = service.create_user(
        UserCreate(
            **_create_user_payload(
                email="Canonical.Create@Example.com",
                full_name="Canonical Create",
            )
        )
    )
    assert created.email == "canonical.create@example.com"

    with pytest.raises(ValueError, match="User already exists"):
        service.create_user(
            UserCreate(**_create_user_payload(email="CANONICAL.CREATE@EXAMPLE.COM"))
        )


def test_authenticate_password_matches_canonical_email_regardless_of_case(db_session):
    # Migration 0306 keeps stored addresses canonical; the lookup normalizes
    # the supplied address, so any casing authenticates the same identity.
    _seed_user(db_session, "login.canon@example.com", password="verylongpass123")
    login = UserLoginService(db_session)
    assert login.authenticate_password("Login.Canon@EXAMPLE.com", "verylongpass123") is not None
    assert login.authenticate_password("  login.canon@example.com  ", "verylongpass123") is not None
    assert login.authenticate_password("login.canon@example.com", "wrong-password") is None


def test_update_user_canonicalizes_email_and_rejects_existing_case_variant(db_session):
    user = _seed_user(db_session, "update.canon@example.com")
    _seed_user(db_session, "already-taken@example.com")

    with pytest.raises(ValueError, match="Email already in use"):
        UserUpdateService(db_session).update_user(
            user.id, UserUpdate(email="Already-Taken@EXAMPLE.com")
        )

    updated = UserUpdateService(db_session).update_user(
        user.id, UserUpdate(email="Update.Canon.New@Example.com")
    )
    assert updated.email == "update.canon.new@example.com"


def test_create_user_maps_concurrent_canonical_email_conflict(db_session, monkeypatch):
    UserProvisioningService(db_session).create_user(
        UserCreate(**_create_user_payload(email="race.canon@example.com"))
    )
    # Simulate a concurrent writer that passed the pre-check on a stale
    # snapshot: the canonical unique constraint is the final arbiter.
    monkeypatch.setattr(UserQueryService, "get_by_email", lambda self, email: None)
    with pytest.raises(ValueError, match="User already exists"):
        UserProvisioningService(db_session).create_user(
            UserCreate(**_create_user_payload(email="RACE.CANON@example.com"))
        )


def test_user_query_require_by_id_types_missing_user_without_changing_optional_lookup(db_session):
    query = UserQueryService(db_session)
    missing_id = 987654321

    assert query.get_by_id(missing_id) is None
    with pytest.raises(UiUserNotFoundError, match="User not found"):
        query.require_by_id(missing_id)


def test_create_user_rolls_back_when_commit_fails(db_session):
    service = UserProvisioningService(db_session)
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.create_user(
                UserCreate(
                    **_create_user_payload(
                        email="create-rollback@example.com",
                        full_name="Create Rollback",
                    )
                )
            )

    db_session.expire_all()
    assert db_session.scalar(
        select(User).where(User.email == "create-rollback@example.com")
    ) is None


def test_create_user_retries_sqlite_busy(db_session):
    with fail_next_sqlite_statement_with_busy_snapshot(db_session, "INSERT INTO users") as statements:
        created = UserProvisioningService(db_session).create_user(
            UserCreate(
                **_create_user_payload(
                    email="create-busy@example.com",
                    full_name="Create Busy",
                )
            )
        )

    assert len(statements) == 2
    assert created.email == "create-busy@example.com"
    assert db_session.scalar(
        select(User).where(User.email == "create-busy@example.com")
    ) is not None


def test_password_rehash_login_rolls_back_user_and_session_changes_on_commit_failure(
    db_session,
    monkeypatch,
):
    user = _seed_user(
        db_session,
        "rehash-rollback@example.com",
        role=UserRole.UI_ADMIN.value,
        password="supersecret1234",
    )
    credentials = AuthSessionService(db_session).create_for_user(
        user,
        auth_type="password",
        ip_address=None,
        user_agent="pytest",
        mfa_verified=True,
    )
    original_hash = user.hashed_password
    original_auth_version = user.auth_version
    monkeypatch.setattr(
        "app.services.user_login_service.verify_and_update_password",
        lambda *_args, **_kwargs: (True, "replacement-hash"),
    )

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            UserLoginService(db_session).authenticate_password(user.email, "supersecret1234")

    db_session.expire_all()
    stored_user = db_session.get(User, user.id)
    stored_session = db_session.get(AuthSession, credentials.session.id)
    assert stored_user is not None
    assert stored_user.hashed_password == original_hash
    assert stored_user.auth_version == original_auth_version
    assert stored_user.last_login_at is None
    assert stored_session is not None
    assert stored_session.revoked_at is None


@pytest.mark.parametrize(
    "field",
    [
        "role",
        "can_access_ceph_admin",
        "can_access_storage_ops",
        "can_create_manual_private_connections",
        "allow_multisite_endpoint_switching",
        "manager_tool_access",
        "browser_advanced_features_enabled",
        "account_links",
        "s3_user_links",
        "s3_connection_ids",
        "group_ids",
    ],
)
def test_user_create_rejects_null_canonical_fields(field):
    payload = _create_user_payload()
    payload[field] = None

    with pytest.raises(ValidationError):
        UserCreate.model_validate(payload)


def test_user_create_requires_explicit_access_and_defaults_associations():
    required_access = (
        "role",
        "can_access_ceph_admin",
        "can_access_storage_ops",
        "can_create_manual_private_connections",
        "allow_multisite_endpoint_switching",
        "manager_tool_access",
        "browser_advanced_features_enabled",
    )
    for field in required_access:
        candidate = _create_user_payload()
        candidate.pop(field)
        with pytest.raises(ValidationError):
            UserCreate.model_validate(candidate)

    payload = UserCreate.model_validate(_create_user_payload())
    assert payload.manager_tool_access.model_dump() == {
        "bucket_compare": False,
        "bucket_integrity_check": False,
        "bucket_migration": False,
        "feature_rules": False,
        "bucket_purge": False,
    }
    assert payload.account_links == []
    assert payload.s3_user_links == []
    assert payload.s3_connection_ids == []
    assert payload.group_ids == []
    assert payload.openstack_cloud_ids == []


def test_update_user_and_link_validations(db_session):
    user = _seed_user(db_session, "update-me@example.com", role=UserRole.UI_ADMIN.value)
    user.quota_alerts_global_watch = True
    db_session.add(user)
    db_session.commit()
    _seed_user(db_session, "already-used@example.com", role=UserRole.UI_USER.value)
    s3_user = _seed_s3_user(db_session, "linked-user")
    shared_conn = _seed_connection(db_session, created_by_user_id=user.id, name="shared-conn", is_shared=True)
    private_conn = _seed_connection(db_session, created_by_user_id=user.id, name="private-conn", is_shared=False)

    with pytest.raises(ValueError, match="Email already in use"):
        UserUpdateService(db_session).update_user(user.id, UserUpdate(email="already-used@example.com"))

    with pytest.raises(ValueError, match="S3 users not found"):
        UserUpdateService(db_session).update_user(
            user.id,
            UserUpdate(
                s3_user_links=[
                    S3UserMembership(
                        manager_access=True,
                        s3_user_id=99999,
                        allow_manager_browser_data_access=False,
                    )
                ]
            ),
        )

    with pytest.raises(ValueError, match="Only shared S3 connections can be linked"):
        UserUpdateService(db_session).update_user(user.id, UserUpdate(s3_connection_ids=[private_conn.id]))

    updated = UserUpdateService(db_session).update_user(
        user.id,
        UserUpdate(
            email="updated@example.com",
            password="anotherlongpass123",
            role=UserRole.UI_USER.value,
            is_active=False,
            can_access_ceph_admin=True,
            can_access_storage_ops=True,
            can_create_manual_private_connections=True,
            allow_multisite_endpoint_switching=True,
            manager_tool_access={
                "bucket_compare": True,
                "bucket_integrity_check": False,
                "bucket_migration": True,
                "feature_rules": True,
            },
            s3_user_links=[
                S3UserMembership(
                    manager_access=True,
                    s3_user_id=s3_user.id,
                    allow_manager_browser_data_access=False,
                )
            ],
            s3_connection_ids=[shared_conn.id],
        ),
    )
    assert updated.email == "updated@example.com"
    assert updated.role == UserRole.UI_USER.value
    # Non-admin roles cannot keep ceph-admin access.
    assert updated.can_access_ceph_admin is False
    assert updated.can_access_storage_ops is True
    assert updated.can_access_manager_bucket_compare is True
    assert updated.can_access_manager_bucket_integrity_check is False
    assert updated.can_access_manager_bucket_migration is True
    assert updated.can_access_manager_feature_rules is True
    assert updated.can_create_manual_private_connections is True
    assert updated.allow_multisite_endpoint_switching is True
    assert updated.quota_alerts_global_watch is False
    assert updated.is_active is False


def test_update_user_preserves_unchanged_account_link_timestamp(db_session):
    user = _seed_user(db_session, "unchanged-link@example.com")
    account = _seed_account(db_session, "unchanged-link", "RGW-UNCHANGED-LINK")
    link = UserS3Account(
        user_id=user.id,
        account_id=account.id,
        manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
        portal_role=None,
        allow_manager_browser_data_access=False,
    )
    db_session.add(link)
    db_session.commit()
    db_session.refresh(link)
    original_updated_at = link.updated_at

    UserUpdateService(db_session).update_user(
        user.id,
        UserUpdate(
            account_links=[
                {
                    "account_id": account.id,
                    "manager_role": ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                    "portal_role": None,
                    "allow_manager_browser_data_access": False,
                }
            ]
        ),
    )

    db_session.refresh(link)
    assert link.updated_at == original_updated_at


def test_update_user_retries_manager_only_account_link_on_sqlite_busy(
    db_session,
):
    user = _seed_user(db_session, "manager-link-busy@example.com")
    account = _seed_account(db_session, "manager-link-busy", "RGW-MANAGER-LINK-BUSY")
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO user_s3_accounts",
    ) as statements:
        updated = UserUpdateService(db_session).update_user(
            user.id,
            UserUpdate(
                account_links=[
                    {
                        "account_id": account.id,
                        "manager_role": ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                        "portal_role": None,
                        "allow_manager_browser_data_access": True,
                    }
                ]
            ),
        )

    assert len(statements) == 2
    assert updated.id == user.id
    link = db_session.scalar(
        select(UserS3Account).where(
            UserS3Account.user_id == user.id,
            UserS3Account.account_id == account.id,
        )
    )
    assert link is not None
    assert link.manager_role == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
    assert link.portal_role is None


@pytest.mark.parametrize("membership_source", ["direct", "group"])
def test_deactivating_user_revokes_existing_portal_iam_identity(
    db_session,
    monkeypatch,
    membership_source,
):
    user = _seed_user(db_session, f"deactivate-{membership_source}@example.com")
    account = _seed_account(
        db_session,
        f"deactivate-{membership_source}",
        f"RGW-DEACTIVATE-{membership_source.upper()}",
    )
    if membership_source == "direct":
        db_session.add(
            UserS3Account(
                user_id=user.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_USER.value,
            )
        )
    else:
        group = UiGroup(name=f"Deactivate {membership_source}")
        db_session.add(group)
        db_session.flush()
        db_session.add_all(
            [
                UserUiGroup(user_id=user.id, group_id=group.id),
                UiGroupS3Account(
                    group_id=group.id,
                    account_id=account.id,
                    manager_role=None,
                    portal_role=PortalAccountRole.PORTAL_USER.value,
                ),
            ]
        )
    db_session.add(
        AccountIAMUser(
            user_id=user.id,
            account_id=account.id,
            iam_user_id=f"iam-{membership_source}",
            iam_username=f"portal-{membership_source}",
            active_access_key=f"AK-{membership_source}",
            active_secret_key=f"SK-{membership_source}",
        )
    )
    db_session.commit()

    fake_iam = FakePortalRevocationIAM(
        f"portal-{membership_source}",
        f"AK-{membership_source}",
    )
    install_portal_revocation_fakes(monkeypatch, fake_iam)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE users SET id =",
    ) as statements:
        updated = UserUpdateService(db_session).update_user(user.id, UserUpdate(is_active=False))

    assert len(statements) == 2
    assert updated.is_active is False
    assert fake_iam.key_exists is False
    assert fake_iam.user_exists is False
    assert [call for call in fake_iam.calls if call[0] == "update_access_key_status"] == [
        (
            "update_access_key_status",
            f"portal-{membership_source}",
            f"AK-{membership_source}",
            "Inactive",
        )
    ]
    assert (
        db_session.scalars(
            select(AccountIAMUser).where(
                AccountIAMUser.user_id == user.id,
                AccountIAMUser.account_id == account.id,
            )
        )
        .one_or_none()
        is None
    )
    assert db_session.scalar(
        select(PortalIAMRevocation).where(
            PortalIAMRevocation.user_id == user.id,
            PortalIAMRevocation.account_id == account.id,
        )
    ) is None
    if membership_source == "direct":
        association = db_session.scalar(
            select(UserS3Account).where(
                UserS3Account.user_id == user.id,
                UserS3Account.account_id == account.id,
            )
        )
        assert association is not None
        assert association.portal_role == PortalAccountRole.PORTAL_USER.value
    else:
        assert db_session.scalar(
            select(UserUiGroup).where(UserUiGroup.user_id == user.id)
        ) is not None
        assert db_session.scalar(
            select(UiGroupS3Account).where(UiGroupS3Account.account_id == account.id)
        ) is not None


def test_reactivating_user_does_not_reprovision_portal_iam_identity(
    db_session,
    monkeypatch,
):
    user = _seed_user(db_session, "reactivate-portal@example.com")
    account = _seed_account(db_session, "reactivate-portal", "RGW-REACTIVATE-PORTAL")
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_USER.value,
        )
    )
    user.is_active = False
    db_session.commit()

    from app.services.portal_service import PortalService

    monkeypatch.setattr(
        PortalService,
        "sync_existing_portal_user_access",
        lambda *_args, **_kwargs: pytest.fail("Reactivation must stay lazy"),
    )

    updated = UserUpdateService(db_session).update_user(user.id, UserUpdate(is_active=True))

    assert updated.is_active is True
    assert (
        db_session.scalars(
            select(AccountIAMUser).where(
                AccountIAMUser.user_id == user.id,
                AccountIAMUser.account_id == account.id,
            )
        )
        .one_or_none()
        is None
    )


def test_update_user_validates_s3_users_before_replacing_links(db_session):
    user = _seed_user(db_session, "preserve-link@example.com")
    s3_user = _seed_s3_user(db_session, "preserved-s3-user")
    UserUpdateService(db_session).update_user(
        user.id,
        UserUpdate(
            s3_user_links=[
                S3UserMembership(
                    manager_access=True,
                    s3_user_id=s3_user.id,
                    allow_manager_browser_data_access=False,
                )
            ],
        ),
    )

    with pytest.raises(ValueError, match="S3 users not found"):
        UserUpdateService(db_session).update_user(
            user.id,
            UserUpdate(
                s3_user_links=[
                    S3UserMembership(
                        manager_access=True,
                        s3_user_id=99999,
                        allow_manager_browser_data_access=False,
                    )
                ],
            ),
        )

    assert (
        db_session.scalars(
            select(UserS3User).where(
                UserS3User.user_id == user.id,
                UserS3User.s3_user_id == s3_user.id,
            )
        )
        .one_or_none()
        is not None
    )


def test_update_user_replaces_direct_account_links_without_root_protection(db_session):
    enable_onboarding_features(db_session, ("portal_enabled",))
    user = _seed_user(db_session, "account-links@example.com", role=UserRole.UI_NONE.value)
    removed_account = _seed_account(db_session, "removed-account", "RGW-REMOVED")
    root_account = _seed_account(db_session, "root-account", "RGW-ROOT")
    added_account = _seed_account(db_session, "added-account", "RGW-ADDED")
    db_session.add_all(
        [
            UserS3Account(
                user_id=user.id,
                account_id=removed_account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_USER.value,
            ),
            UserS3Account(
                user_id=user.id,
                account_id=root_account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
        ]
    )
    db_session.commit()

    updated = UserUpdateService(db_session).update_user(
        user.id,
        UserUpdate(
            account_links=[
                {
                    "account_id": added_account.id,
                    "manager_role": ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                    "portal_role": None,
                    "allow_manager_browser_data_access": False,
                },
                {
                    "account_id": root_account.id,
                    "manager_role": None,
                    "portal_role": PortalAccountRole.PORTAL_USER.value,
                    "allow_manager_browser_data_access": False,
                },
            ]
        ),
    )

    links = db_session.scalars(
        select(UserS3Account)
        .where(UserS3Account.user_id == user.id)
        .order_by(UserS3Account.account_id)
    ).all()
    assert updated.role == UserRole.UI_USER.value
    assert {link.account_id for link in links} == {root_account.id, added_account.id}
    root_link = next(link for link in links if link.account_id == root_account.id)
    assert root_link.manager_role is None
    assert root_link.portal_role == PortalAccountRole.PORTAL_USER.value
    assert root_link.allow_manager_browser_data_access is False
    added_link = next(link for link in links if link.account_id == added_account.id)
    assert added_link.manager_role == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
    assert added_link.portal_role is None

    with pytest.raises(ValueError, match="S3 accounts not found: 99999"):
        UserUpdateService(db_session).update_user(
            user.id,
            UserUpdate(
                account_links=[
                    {
                        "account_id": 99999,
                        "manager_role": None,
                        "portal_role": PortalAccountRole.PORTAL_USER.value,
                        "allow_manager_browser_data_access": False,
                    }
                ]
            ),
        )


def test_update_user_clears_manager_tools_for_no_access_role(db_session):
    user = _seed_user(db_session, "manager-tools-clear@example.com", role=UserRole.UI_ADMIN.value)

    updated = UserUpdateService(db_session).update_user(
        user.id,
        UserUpdate(
            role=UserRole.UI_NONE.value,
            can_access_storage_ops=True,
            can_create_manual_private_connections=True,
            manager_tool_access={
                "bucket_compare": True,
                "bucket_integrity_check": True,
                "bucket_migration": True,
                "feature_rules": True,
                "bucket_purge": True,
            },
        ),
    )

    assert updated.role == UserRole.UI_NONE.value
    assert updated.can_access_manager_bucket_compare is False
    assert updated.can_access_manager_bucket_integrity_check is False
    assert updated.can_access_manager_bucket_migration is False
    assert updated.can_access_manager_feature_rules is False
    assert updated.can_access_manager_bucket_purge is False
    assert updated.can_access_storage_ops is False
    assert updated.can_create_manual_private_connections is False


def test_update_user_preserves_manager_access_when_not_requested(db_session):
    user = _seed_user(db_session, "manager-tools-preserve@example.com", role=UserRole.UI_USER.value)
    user.can_access_storage_ops = True
    user.can_create_manual_private_connections = True
    user.can_access_manager_bucket_compare = True
    user.can_access_manager_bucket_integrity_check = True
    user.can_access_manager_bucket_migration = True
    user.can_access_manager_feature_rules = True
    user.can_access_manager_bucket_purge = True
    db_session.add(user)
    db_session.commit()

    updated = UserUpdateService(db_session).update_user(user.id, UserUpdate(full_name="Updated manager"))

    assert updated.can_access_storage_ops is True
    assert updated.can_create_manual_private_connections is True
    assert updated.can_access_manager_bucket_compare is True
    assert updated.can_access_manager_bucket_integrity_check is True
    assert updated.can_access_manager_bucket_migration is True
    assert updated.can_access_manager_feature_rules is True
    assert updated.can_access_manager_bucket_purge is True


def test_update_user_allows_storage_ops_for_admin_like_role(db_session):
    user = _seed_user(db_session, "storage-ops-admin@example.com", role=UserRole.UI_USER.value)

    updated = UserUpdateService(db_session).update_user(
        user.id,
        UserUpdate(
            role=UserRole.UI_ADMIN.value,
            can_access_storage_ops=True,
        ),
    )

    assert updated.role == UserRole.UI_ADMIN.value
    assert updated.can_access_storage_ops is True


def test_update_current_user_password_paths(db_session):
    user = _seed_user(db_session, "profile@example.com", role=UserRole.UI_USER.value, password="initialpass123")

    with pytest.raises(ValueError, match="Both current_password and new_password are required"):
        UserUpdateService(db_session).update_current_user(
            user,
            UserSelfUpdate(current_password="initialpass123"),
        )

    user.hashed_password = None
    db_session.add(user)
    db_session.commit()
    with pytest.raises(ValueError, match="unavailable"):
        UserUpdateService(db_session).update_current_user(
            user,
            UserSelfUpdate(current_password="x", new_password="nextpass12345"),
        )

    user.hashed_password = get_password_hash("initialpass123")
    db_session.add(user)
    db_session.commit()
    with pytest.raises(ValueError, match="incorrect"):
        UserUpdateService(db_session).update_current_user(
            user,
            UserSelfUpdate(current_password="bad", new_password="nextpass12345"),
        )

    updated = UserUpdateService(db_session).update_current_user(
        user,
        UserSelfUpdate(
            full_name=" Profile Name ",
            ui_language="fr",
            current_password="initialpass123",
            new_password="nextpass12345",
        ),
    )
    assert updated.full_name == "Profile Name"
    assert updated.ui_language == "fr"


def test_update_current_user_rolls_back_profile_and_password_when_commit_fails(db_session):
    user = _seed_user(
        db_session,
        "profile-rollback@example.com",
        role=UserRole.UI_USER.value,
        password="initialpass123",
    )
    original_name = user.full_name
    original_hash = user.hashed_password
    original_auth_version = user.auth_version
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            UserUpdateService(db_session).update_current_user(
                user,
                UserSelfUpdate(
                    full_name="Changed profile",
                    ui_language="fr",
                    current_password="initialpass123",
                    new_password="nextpass12345",
                ),
            )

    db_session.expire_all()
    stored = db_session.get(User, user.id)
    assert stored is not None
    assert stored.full_name == original_name
    assert stored.ui_language is None
    assert stored.hashed_password == original_hash
    assert stored.auth_version == original_auth_version


def test_update_current_user_retries_sqlite_busy_without_rehashing_password(
    db_session,
    monkeypatch,
):
    user = _seed_user(
        db_session,
        "profile-busy@example.com",
        role=UserRole.UI_USER.value,
        password="initialpass123",
    )
    original_auth_version = user.auth_version
    real_get_password_hash = get_password_hash
    hash_calls = 0

    def staged_hash(password: str) -> str:
        nonlocal hash_calls
        hash_calls += 1
        return real_get_password_hash(password)

    monkeypatch.setattr(
        "app.services.user_update_service.get_password_hash",
        staged_hash,
    )

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE users SET",
    ) as statements:
        updated = UserUpdateService(db_session).update_current_user(
            user,
            UserSelfUpdate(
                full_name="Busy Profile",
                ui_language="fr",
                current_password="initialpass123",
                new_password="nextpass12345",
            ),
        )

    assert len(statements) == 2
    assert hash_calls == 1
    assert updated.full_name == "Busy Profile"
    assert updated.ui_language == "fr"
    assert updated.auth_version == original_auth_version + 1
    assert verify_password("nextpass12345", updated.hashed_password)


def test_paginate_users_and_detached_user_use_canonical_preload(db_session, monkeypatch):
    service = UserAssociationsService(db_session)
    account = _seed_account(db_session, "acc-a", "RGW-ACC-A")
    user = _seed_user(db_session, "paged@example.com", role=UserRole.UI_USER.value)
    s3_user = _seed_s3_user(db_session, "paged-s3-user")
    shared_conn = _seed_connection(db_session, created_by_user_id=user.id, name="paged-shared-conn", is_shared=True)
    owned_conn = _seed_connection(db_session, created_by_user_id=user.id, name="paged-owned-conn", is_shared=False)

    service.assign_account(
        user.id,
        account.id,
        manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
        portal_role=None,
    )
    UserUpdateService(db_session).update_user(
        user.id,
        UserUpdate(
            s3_user_links=[
                S3UserMembership(
                    manager_access=True,
                    s3_user_id=s3_user.id,
                    allow_manager_browser_data_access=False,
                )
            ],
            s3_connection_ids=[shared_conn.id],
        ),
    )

    preload_calls: list[list[int]] = []
    original_preload = UserOutputService.preload

    def track_preload(output_service, users, *, include_invitation=False):
        preload_calls.append([int(item.id) for item in users])
        return original_preload(output_service, users, include_invitation=include_invitation)

    with monkeypatch.context() as projection_patch:
        projection_patch.setattr(UserOutputService, "preload", track_preload)
        page = UserQueryService(db_session).list_users_page(
            AdminUserListingRequest(
                page=1,
                page_size=10,
                search="paged",
                sort_by="last_login_at",
                sort_dir="desc",
            )
        )
        rows, total = page.items, page.total
        assert preload_calls == [[user.id]]

        db_session.expunge(user)
        out = UserOutputService(db_session).to_out(user)
        assert preload_calls == [[user.id], [user.id]]
    assert total >= 1
    target = next(item for item in rows if item.id == user.id)
    assert target.account_links[0].account_id == account.id
    assert target.account_links[0].name == "acc-a"
    assert target.account_links[0].rgw_account_id == "RGW-ACC-A"
    assert target.s3_user_links[0].s3_user_id == s3_user.id
    assert target.s3_user_links[0].name == "paged-s3-user"
    assert "account_details" not in target.model_dump()
    assert "s3_user_details" not in target.model_dump()
    assert target.s3_connection_details and target.s3_connection_details[0].name == "paged-shared-conn"

    assert out.id > 0
    connection_ids = {connection.id for connection in out.s3_connection_details}
    assert shared_conn.id in connection_ids
    assert owned_conn.id not in connection_ids


def test_paginate_users_batches_effective_access_without_mixing_grants(db_session):
    alice = _seed_user(db_session, "batch-alice@example.com")
    bob = _seed_user(db_session, "batch-bob@example.com")
    account_a = _seed_account(db_session, "batch-account-a", "RGW-BATCH-A")
    account_b = _seed_account(db_session, "batch-account-b", "RGW-BATCH-B")
    s3_user_a = _seed_s3_user(db_session, "batch-s3-a")
    s3_user_b = _seed_s3_user(db_session, "batch-s3-b")
    connection_a = _seed_connection(db_session, created_by_user_id=alice.id, name="batch-shared-a", is_shared=True)
    connection_b = _seed_connection(db_session, created_by_user_id=bob.id, name="batch-shared-b", is_shared=True)
    private_connection = _seed_connection(db_session, created_by_user_id=alice.id, name="batch-private", is_shared=False)
    group = UiGroup(name="Batch operators", can_access_storage_ops=True)
    db_session.add(group)
    db_session.flush()
    db_session.add_all([
        UserUiGroup(user_id=alice.id, group_id=group.id),
        UiGroupS3Account(group_id=group.id, account_id=account_a.id, manager_role="account_administrator"),
        UiGroupS3User(group_id=group.id, s3_user_id=s3_user_a.id),
        UiGroupS3Connection(group_id=group.id, s3_connection_id=connection_a.id),
        UserS3Account(user_id=alice.id, account_id=account_a.id, manager_role="account_administrator"),
        UserS3Account(user_id=bob.id, account_id=account_b.id, manager_role="account_administrator"),
        UserS3User(user_id=bob.id, s3_user_id=s3_user_b.id),
        UserS3Connection(user_id=bob.id, s3_connection_id=connection_b.id),
        UserS3Connection(user_id=bob.id, s3_connection_id=private_connection.id),
    ])
    db_session.commit()

    output = UserOutputService(db_session)
    individual = [output.to_out(user) for user in (alice, bob)]
    queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    service = UserQueryService(db_session)
    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        single = service.list_users_page(AdminUserListingRequest(search="batch-", page_size=1))
        single_query_count = len(queries)
        queries.clear()
        page = service.list_users_page(AdminUserListingRequest(search="batch-", page_size=10))
        page_query_count = len(queries)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert single.total == page.total == 2
    assert single_query_count == page_query_count
    assert page.items == individual
    assert single.items == individual[:1]
    alice_access, bob_access = [item.effective_access for item in page.items]
    assert alice_access.group_can_access_storage_ops
    assert not bob_access.group_can_access_storage_ops
    assert alice_access.has_owned_private_connections
    assert not bob_access.has_owned_private_connections
    assert [link.account_id for link in alice_access.account_links] == [account_a.id]
    assert [link.account_id for link in bob_access.account_links] == [account_b.id]
    assert alice_access.account_links[0].provenance.groups[0].group_id == group.id
    assert alice_access.account_links[0].provenance.direct_manager_role == "account_administrator"
    assert [item.name for item in alice_access.s3_user_associations] == [s3_user_a.name]
    assert [item.name for item in bob_access.s3_user_associations] == [s3_user_b.name]
    assert [item.name for item in alice_access.s3_connection_associations] == [connection_a.name]
    assert [item.name for item in bob_access.s3_connection_associations] == [connection_b.name]


def test_user_projection_exposes_browser_axis_grants_without_mixing_manager_axis(db_session):
    user = _seed_user(db_session, "browser-axis@example.com")
    account = _seed_account(db_session, "browser-axis-account", "RGW-BROWSER-AXIS")
    s3_user = _seed_s3_user(db_session, "browser-axis-s3-user")
    browser_only_connection = _seed_connection(
        db_session, created_by_user_id=user.id, name="browser-axis-browser-only", is_shared=True
    )
    combined_connection = _seed_connection(
        db_session, created_by_user_id=user.id, name="browser-axis-combined", is_shared=True
    )
    inherited_connection = _seed_connection(
        db_session, created_by_user_id=user.id, name="browser-axis-inherited", is_shared=True
    )
    group = UiGroup(name="Browser axis operators")
    db_session.add(group)
    db_session.flush()
    db_session.add_all([
        UserUiGroup(user_id=user.id, group_id=group.id),
        UserS3Account(user_id=user.id, account_id=account.id, browser_mode="personal_iam"),
        UserS3User(user_id=user.id, s3_user_id=s3_user.id, manager_access=False, browser_mode="personal_key"),
        UserS3Connection(
            user_id=user.id,
            s3_connection_id=browser_only_connection.id,
            manager_access=False,
            browser_access=True,
        ),
        UserS3Connection(
            user_id=user.id,
            s3_connection_id=combined_connection.id,
            manager_access=True,
            browser_access=True,
        ),
        UiGroupS3Account(group_id=group.id, account_id=account.id, browser_mode="portal"),
        UiGroupS3Connection(
            group_id=group.id,
            s3_connection_id=inherited_connection.id,
            manager_access=False,
            browser_access=True,
        ),
    ])
    db_session.commit()

    access = UserOutputService(db_session).to_out(user).effective_access
    # The effective membership stays empty: no Manager/Portal role was granted.
    assert access.account_links == []
    # The canonical projections merge both axes per resource ID: the Manager
    # access flags stay false while the persisted Browser grants (direct and
    # group) select the highest-priority mode with resolved names.
    assert [
        (item.account_id, item.name, item.manager_role, item.portal_role, item.browser_mode)
        for item in access.account_associations
    ] == [(account.id, account.name, None, None, "personal_iam")]
    assert [
        (item.id, item.name, item.manager_access, item.browser_mode)
        for item in access.s3_user_associations
    ] == [(s3_user.id, s3_user.name, False, "personal_key")]
    assert [
        (item.id, item.name, item.manager_access, item.browser_access)
        for item in access.s3_connection_associations
    ] == [
        (browser_only_connection.id, browser_only_connection.name, False, True),
        (combined_connection.id, combined_connection.name, True, True),
        (inherited_connection.id, inherited_connection.name, False, True),
    ]


def test_paginate_users_searches_and_sorts_by_canonical_name(db_session):
    alpha = _seed_user(db_session, "z-email-canonical@example.com")
    alpha.full_name = "Alpha Canonical"
    email_only = _seed_user(db_session, "middle-canonical@example.com")
    email_only.full_name = None
    zulu = _seed_user(db_session, "a-email-canonical@example.com")
    zulu.full_name = "Zulu Canonical"
    db_session.commit()

    query_service = UserQueryService(db_session)
    page = query_service.list_users_page(
        AdminUserListingRequest(
            page=1,
            page_size=10,
            search="canonical",
            sort_by="name",
            sort_dir="asc",
        )
    )
    rows, total = page.items, page.total

    assert total == 3
    assert [row.id for row in rows] == [alpha.id, email_only.id, zulu.id]
    assert all("display_name" not in row.model_dump() for row in rows)

    descending = query_service.list_users_page(
        AdminUserListingRequest(
            page=1,
            page_size=10,
            search="canonical",
            sort_by="name",
            sort_dir="desc",
        )
    )
    assert [row.id for row in descending.items] == [zulu.id, email_only.id, alpha.id]


def test_admin_user_accounts_sort_preserves_current_email_order(db_session):
    zulu_email = _seed_user(db_session, "z-association-sort@example.com")
    zulu_email.full_name = "Alpha association sort"
    alpha_email = _seed_user(db_session, "a-association-sort@example.com")
    alpha_email.full_name = "Zulu association sort"
    db_session.commit()

    page = UserQueryService(db_session).list_users_page(
        AdminUserListingRequest(
            page=1,
            page_size=10,
            search="association-sort",
            sort_by="accounts",
            sort_dir="asc",
        )
    )

    assert [row.id for row in page.items] == [alpha_email.id, zulu_email.id]


def test_admin_user_projection_and_search_hide_private_connection_links(db_session):
    user = _seed_user(db_session, "private-link-owner@example.com")
    private_connection = _seed_connection(
        db_session,
        created_by_user_id=user.id,
        name="private-connection-secret-name",
        is_shared=False,
    )
    db_session.add(
        UserS3Connection(
            user_id=user.id,
            s3_connection_id=private_connection.id,
        )
    )
    db_session.commit()

    projected = UserOutputService(db_session).to_out(user)
    assert projected.s3_connection_details == []
    # The effective projection never exposes private connection identifiers.
    assert [
        item.id for item in projected.effective_access.s3_connection_associations
    ] == []

    page = UserQueryService(db_session).list_users_page(
        AdminUserListingRequest(
            page=1,
            page_size=25,
            search="private-connection-secret-name",
        )
    )
    assert page.items == []
    assert page.total == 0


def test_assign_account_paths_and_paginated_user_summaries(db_session):
    enable_onboarding_features(db_session, ("portal_enabled",))
    service = UserAssociationsService(db_session)
    account = _seed_account(db_session, "acc-b", "RGW-ACC-B")
    user = _seed_user(db_session, "assign@example.com", role=UserRole.UI_NONE.value)

    with pytest.raises(UiUserNotFoundError, match="User not found"):
        service.assign_account(99999, account.id, manager_role=None, portal_role=PortalAccountRole.PORTAL_USER.value)
    with pytest.raises(S3AccountNotFoundError, match="S3Account not found"):
        service.assign_account(user.id, 99999, manager_role=None, portal_role=PortalAccountRole.PORTAL_USER.value)

    updated = service.assign_account(
        user.id,
        account.id,
        manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
        portal_role=None,
    )
    assert updated.role == UserRole.UI_USER.value
    link = db_session.scalar(
        select(UserS3Account).where(
            UserS3Account.user_id == user.id,
            UserS3Account.account_id == account.id,
        )
    )
    assert link is not None
    assert link.manager_role == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
    assert link.portal_role is None

    service.assign_account(
        user.id,
        account.id,
        manager_role=None,
        portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    db_session.refresh(link)
    assert link.manager_role is None
    assert link.portal_role == PortalAccountRole.PORTAL_USER.value

    summaries = UserQueryService(db_session).list_user_options_page(
        AdminOptionListingRequest(page=1, page_size=100)
    )
    assert summaries.total >= 1
    assert any(entry.email == "assign@example.com" for entry in summaries.items)
