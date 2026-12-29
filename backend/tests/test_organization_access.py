# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest
from fastapi import HTTPException

from app.db import (
    Organization, S3Account, S3User, StorageAllocation, StorageEndpoint, UiGroup,
    UiGroupOrganizationAdminGrant, UiGroupS3Account, User, UserOrganizationAdminGrant,
    UserS3Account, UserS3User, UserUiGroup,
)
from app.db.ui_group import ALL_USERS_SYSTEM_KEY
from app.models.user import AccountMembership, S3UserMembership
from app.routers.dependencies_internal.execution_context import _resolve_s3_user_context
from app.routers.dependencies_internal.workspace_context import resolve_user_account_link
from app.routers.settings import get_login_settings
from app.services.app_settings_service import load_app_settings_for_db, save_app_settings_for_db
from app.services.effective_access_service import EffectiveAccessService
from app.services.portal_service import PortalService
from app.services.quota_alert_recipients_service import QuotaAlertRecipientsService
from app.services.user_associations_service import UserAssociationsService


@pytest.fixture
def scope_records(db_session):
    endpoint = StorageEndpoint(name="RGW", endpoint_url="https://rgw.example.test", zone_id="access-zone")
    org_a, org_b, org_c = (Organization(name=name) for name in ("A", "B", "C"))
    db_session.add_all([endpoint, org_a, org_b, org_c])
    db_session.flush()
    allocation_a, allocation_b = (
        StorageAllocation(
            organization_id=org.id, storage_endpoint_id=endpoint.id, capacity_bytes=2**40,
            scope_kind="zone", scope_key="access-zone",
        )
        for org in (org_a, org_b)
    )
    db_session.add_all([allocation_a, allocation_b])
    db_session.flush()
    account_a, account_b, global_account = (
        S3Account(
            name=f"account-{index}", rgw_account_id=f"RGW{index:017d}", rgw_user_uid=f"root-{index}",
            storage_endpoint_id=endpoint.id, storage_allocation_id=allocation.id if allocation is not None else None,
            allocated_quota_bytes=2**39 if allocation is not None else None,
        )
        for index, allocation in enumerate((allocation_a, allocation_b, None), 1)
    )
    user_a, user_b, delegate = (
        User(email=f"{name}@example.test", role="ui_user", organization_id=scope, is_active=True)
        for name, scope in (("a", org_a.id), ("b", org_b.id), ("delegate", None))
    )
    group_a = UiGroup(name="Group A", organization_id=org_a.id)
    all_users = UiGroup(name="All users", system_key=ALL_USERS_SYSTEM_KEY, can_access_storage_ops=True)
    rgw_user_a, rgw_user_b = (
        S3User(
            name=name, rgw_user_uid=name, storage_endpoint_id=endpoint.id,
            storage_allocation_id=allocation.id, allocated_quota_bytes=2**39,
            rgw_access_key="test-key", rgw_secret_key="test-secret",
        )
        for name, allocation in (("rgw-a", allocation_a), ("rgw-b", allocation_b))
    )
    db_session.add_all([account_a, account_b, global_account, user_a, user_b, delegate,
                        group_a, all_users, rgw_user_a, rgw_user_b])
    db_session.flush()
    db_session.add_all([
        UserUiGroup(user_id=user_a.id, group_id=group_a.id),
        UserUiGroup(user_id=user_b.id, group_id=group_a.id),
        UiGroupS3Account(group_id=group_a.id, account_id=account_a.id, portal_role="portal_user"),
        UiGroupS3Account(group_id=group_a.id, account_id=account_b.id, portal_role="portal_manager"),
        UiGroupS3Account(group_id=all_users.id, account_id=global_account.id, manager_role="account_administrator"),
        UserS3Account(user_id=user_a.id, account_id=account_a.id, manager_role="account_administrator"),
        UserS3Account(user_id=user_a.id, account_id=account_b.id, manager_role="account_administrator"),
        UserS3Account(user_id=delegate.id, account_id=account_a.id, manager_role="account_administrator"),
        UserS3User(user_id=user_a.id, s3_user_id=rgw_user_a.id, manager_access=True, browser_mode="personal_key"),
        UserS3User(user_id=user_a.id, s3_user_id=rgw_user_b.id, manager_access=True, browser_mode="personal_key"),
        UserOrganizationAdminGrant(organization_id=org_a.id, user_id=delegate.id),
        UserOrganizationAdminGrant(organization_id=org_b.id, user_id=delegate.id),
        UserOrganizationAdminGrant(organization_id=org_c.id, user_id=user_a.id),
        UiGroupOrganizationAdminGrant(organization_id=org_a.id, group_id=group_a.id),
    ])
    db_session.commit()
    return org_a, org_b, account_a, account_b, global_account, user_a, user_b, delegate, rgw_user_a, rgw_user_b


@pytest.mark.parametrize("organizations_enabled", [False, True])
def test_native_scope_and_delegation_are_independent(db_session, scope_records, organizations_enabled):
    org_a, org_b, account_a, account_b, global_account, a, b, delegate, rgw_a, rgw_b = scope_records
    settings = load_app_settings_for_db(db_session)
    settings.general.organizations_enabled = organizations_enabled
    save_app_settings_for_db(db_session, settings)

    service = EffectiveAccessService(db_session)
    access = service.resolve_users([a, b, delegate])
    assert [link.account_id for link in access[a.id].account_links] == [account_a.id]
    assert access[a.id].account_link_for(account_a.id).portal_role == "portal_user"
    assert access[a.id].s3_user_ids == [rgw_a.id]
    assert access[a.id].browser_mode("s3_user", rgw_a.id) == "personal_key"
    assert access[a.id].browser_mode("s3_user", rgw_b.id) is None
    assert not access[a.id].can_access_storage_ops
    assert not service.build_bucket_migration_scope(a).allowed_context_ids
    assert not access[b.id].account_links
    assert [link.account_id for link in access[delegate.id].account_links] == [global_account.id]
    assert access[delegate.id].can_access_storage_ops
    assert service.organization_admin_ids(a) == ({org_a.id} if organizations_enabled else set())
    assert service.organization_admin_ids(b) == set()
    assert service.organization_admin_ids(delegate) == ({org_a.id, org_b.id} if organizations_enabled else set())
    assert a.id not in QuotaAlertRecipientsService(db_session).load().account_user_ids.get(account_b.id, set())
    assert set(PortalService(db_session)._portal_account_member_map(account_a)) == {a.id}

    with pytest.raises(HTTPException) as unavailable:
        resolve_user_account_link(db_session, a, account_b.id, allow_default=False)
    with pytest.raises(HTTPException) as absent:
        resolve_user_account_link(db_session, a, 999, allow_default=False)
    assert (unavailable.value.status_code, unavailable.value.detail) == (absent.value.status_code, absent.value.detail)
    with pytest.raises(HTTPException, match="Not authorized"):
        _resolve_s3_user_context(db_session, a, rgw_b.id, surface="manager", metadata_only=True)

    org_a.is_active = False
    db_session.commit()
    assert not service.resolve_user(a).account_links
    assert not service.resolve_user(a).s3_user_ids
    assert not service.organization_admin_ids(a)


def test_existing_association_writes_reject_out_of_scope_targets(db_session, scope_records):
    _, _, account_a, account_b, global_account, a, _, delegate, rgw_a, rgw_b = scope_records
    service = UserAssociationsService(db_session)
    for account, user in ((account_b, a), (global_account, a), (account_a, delegate)):
        with pytest.raises(ValueError, match="S3 accounts not found"):
            service.set_account_links(user, [
                AccountMembership(
                    account_id=account.id, manager_role="account_administrator", portal_role=None,
                    allow_manager_browser_data_access=False,
                ),
            ])
    with pytest.raises(ValueError, match="S3 users not found"):
        service.set_s3_user_links(a, [S3UserMembership(
            s3_user_id=rgw_b.id, manager_access=True, allow_manager_browser_data_access=False,
        )])
    service.set_s3_user_links(a, [S3UserMembership(
        s3_user_id=rgw_a.id, manager_access=True, allow_manager_browser_data_access=False,
    )])
    service.set_account_links(a, [
        AccountMembership(
            account_id=account_a.id, manager_role=None, portal_role=None, browser_mode="personal_iam",
            allow_manager_browser_data_access=False,
        ),
    ])
    db_session.commit()
    result = EffectiveAccessService(db_session).resolve_user(a)
    assert result.account_link_for(account_a.id).manager_role is None
    assert result.account_link_for(account_a.id).portal_role == "portal_user"
    assert result.s3_user_ids == [rgw_a.id]


def test_s3_login_projection_is_closed_only_when_native_resources_are_allocated(db_session, scope_records):
    _, _, account_a, account_b, _, _, _, _, rgw_a, rgw_b = scope_records
    settings = load_app_settings_for_db(db_session)
    settings.general.allow_login_access_keys = True
    save_app_settings_for_db(db_session, settings)
    assert get_login_settings(db_session).allow_login_access_keys is False
    for resource in (account_a, account_b, rgw_a, rgw_b):
        resource.storage_allocation_id = None
        resource.allocated_quota_bytes = None
    db_session.commit()
    assert get_login_settings(db_session).allow_login_access_keys is True
