# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest

from app.db import AppSetting, S3Connection, S3User, User
from app.core.domain_enums import UserRole
from app.models.app_settings import AppSettings
from app.models.feature_policy import (
    FeaturePolicy,
    ManagerFeaturePolicies,
    ProjectCollectionPolicies,
    ProjectFeaturePolicies,
    resolve_feature_policy,
)
from app.services.effective_access_service import EffectiveAccessService
from app.services.portal_service import PortalService
from app.services.feature_policy_service import (
    ACCOUNT_RESOURCE_KIND,
    CONNECTION_RESOURCE_KIND,
    MANAGER_FEATURE_GROUP,
    RESOURCE_FEATURES,
    USER_RESOURCE_KIND,
    apply_resource_feature_overrides,
    bucket_usage_stats_collection_state,
    bucket_usage_stats_state,
    multisite_endpoint_switching_allowed,
    multisite_endpoint_switching_resource_state,
    manager_resource_states,
    manager_rgw_usage_metrics_state,
    validate_multisite_endpoint_switching_override,
)
from app.models.s3_account import S3AccountUpdate
from app.models.s3_user import S3UserUpdate
from app.models.app_settings import PortalSettingsOverride
from app.services.portal.exceptions import PortalForbiddenError
from tests.s3_account_factory import make_s3_account


def _feature_overrides(**entries: bool | None) -> dict[str, bool | None]:
    """Build a canonical overrides dict; None entries restore inheritance."""
    return {key: value for key, value in entries.items() if value is not None}


@pytest.mark.parametrize("policy,override,enabled,source", [
    ("disabled", True, False, "platform"),
    ("disabled", None, False, "platform"),
    ("targeted", None, False, "platform"),
    ("targeted", True, True, "resource"),
    ("default_on", None, True, "platform"),
    ("default_on", False, False, "resource"),
])
def test_policy_precedence(policy, override, enabled, source):
    state = resolve_feature_policy(FeaturePolicy(policy), override)
    assert state.enabled is enabled
    assert state.source == source
    assert state.blocked_reason == ("platform_disabled" if policy == "disabled" else "resource_disabled" if override is False else "activation_required" if policy == "targeted" and override is None else None)


def test_cost_estimation_policies_default_to_targeted():
    settings = AppSettings()

    assert settings.manager.feature_policies.cost_estimation == FeaturePolicy.TARGETED
    assert settings.portal.feature_policies.cost_estimation == FeaturePolicy.TARGETED


def test_rgw_multisite_resource_policies_default_to_targeted():
    policies = AppSettings().manager.feature_policies

    assert policies.rgw_multisite_endpoint_switching == FeaturePolicy.TARGETED


@pytest.mark.parametrize(
    "policy,override,principal_allowed,expected",
    [
        (FeaturePolicy.TARGETED, None, False, False),
        (FeaturePolicy.TARGETED, True, False, True),
        (FeaturePolicy.DEFAULT_ON, None, False, True),
        (FeaturePolicy.DEFAULT_ON, False, False, False),
        (FeaturePolicy.DISABLED, True, False, False),
        (FeaturePolicy.DISABLED, True, True, True),
        (FeaturePolicy.TARGETED, False, True, True),
    ],
)
def test_rgw_multisite_account_policy_is_additive_with_principal_grant(
    db_session,
    policy,
    override,
    principal_allowed,
    expected,
):
    settings = AppSettings()
    settings.manager.feature_policies.rgw_multisite_endpoint_switching = policy
    account = make_s3_account(
        db_session,
        name=f"Multisite {policy.value} {override}",
        feature_overrides=_feature_overrides(
            rgw_multisite_endpoint_switching=override
        ),
    )

    state = multisite_endpoint_switching_resource_state(
        settings.manager.feature_policies,
        account,
    )
    allowed = multisite_endpoint_switching_allowed(
        settings.manager.feature_policies,
        account,
        principal_allowed=principal_allowed,
    )

    assert state.enabled is (False if policy == FeaturePolicy.DISABLED else (override if override is not None else policy == FeaturePolicy.DEFAULT_ON))
    assert allowed is expected


@pytest.mark.parametrize("resource_kind", ["account", "s3_user"])
def test_rgw_multisite_resource_override_cannot_enable_disabled_platform_policy(
    db_session,
    resource_kind,
):
    policies = AppSettings().manager.feature_policies
    policies.rgw_multisite_endpoint_switching = FeaturePolicy.DISABLED
    resource = (
        make_s3_account(db_session, name="Disabled multisite override")
        if resource_kind == "account"
        else S3User(
            name="Disabled multisite override",
            rgw_user_uid="disabled-multisite-override",
            storage_endpoint_id=1,
        )
    )
    payload = (
        S3AccountUpdate(feature_overrides={"rgw_multisite_endpoint_switching": True})
        if resource_kind == "account"
        else S3UserUpdate(feature_overrides={"rgw_multisite_endpoint_switching": True})
    )

    with pytest.raises(ValueError, match="disabled by the platform"):
        validate_multisite_endpoint_switching_override(payload, policies, resource)


def test_cost_estimation_targeted_overrides_resolve_for_manager_and_portal(db_session, monkeypatch):
    settings = AppSettings()
    account = make_s3_account(
        db_session,
        name="Cost opt in",
        feature_overrides={"cost_estimation": True},
        portal_settings_override={"cost_estimation_enabled": True},
    )
    db_session.add(account)
    db_session.commit()

    manager_state = manager_resource_states(
        settings.manager.feature_policies,
        account,
        _manager_availability(),
    )["cost_estimation"]
    assert manager_state.enabled is True
    assert manager_state.source == "resource"

    monkeypatch.setattr("app.services.portal.settings.load_app_settings_for_db", lambda _db: settings)
    portal_settings = PortalService(db_session).get_effective_portal_settings(account)
    assert portal_settings.cost_estimation_enabled is True


@pytest.mark.parametrize(
    "policy,override,enabled,source",
    [
        (FeaturePolicy.DEFAULT_ON, None, True, "platform"),
        (FeaturePolicy.DEFAULT_ON, False, False, "resource"),
        (FeaturePolicy.TARGETED, None, False, "platform"),
        (FeaturePolicy.TARGETED, True, True, "resource"),
        (FeaturePolicy.DISABLED, True, False, "platform"),
    ],
)
def test_project_usage_capabilities_share_account_override_precedence(
    db_session, policy, override, enabled, source,
):
    settings = AppSettings()
    settings.manager.feature_policies.rgw_usage_metrics = policy
    settings.general.project_feature_policies.bucket_usage_stats = policy
    settings.general.project_collection_policies.bucket_usage_stats = policy
    account = make_s3_account(
        db_session,
        name=f"Usage policies {policy.value} {override}",
        feature_overrides=_feature_overrides(
            rgw_usage_metrics=override,
            bucket_usage_stats=override,
            bucket_usage_stats_collection=override,
        ),
    )

    metrics = manager_rgw_usage_metrics_state(settings.manager.feature_policies, account)
    composition = bucket_usage_stats_state(settings.general.project_feature_policies, account)
    collection = bucket_usage_stats_collection_state(settings.general.project_collection_policies, account)

    assert metrics.enabled is enabled
    assert metrics.source == source
    assert composition.enabled is enabled
    assert composition.source == source
    assert collection.enabled is enabled
    assert collection.source == source


def test_platform_tool_grant_uses_existing_role_boundary_and_provenance(db_session):
    settings = AppSettings()
    settings.manager.feature_policies.bucket_compare = FeaturePolicy.DEFAULT_ON
    row = db_session.get(AppSetting, "default")
    assert row is not None
    row.payload = settings.model_dump(mode="json")
    user = User(email="policies@example.test", full_name="Policies", hashed_password="x", role=UserRole.UI_USER.value)
    db_session.add(user)
    db_session.commit()
    access = EffectiveAccessService(db_session).resolve_user(user)
    assert access.manager_tool_access.bucket_compare is True
    assert [source.kind for source in access.feature_sources["manager_bucket_compare"]] == ["platform"]
    assert access.account_links == []
    user.role = UserRole.UI_NONE.value
    db_session.commit()
    assert EffectiveAccessService(db_session).resolve_user(user).manager_tool_access.bucket_compare is False
    user.role = UserRole.UI_USER.value
    user.can_access_manager_bucket_compare = True
    settings.manager.feature_policies.bucket_compare = FeaturePolicy.DISABLED
    row.payload = settings.model_dump(mode="json")
    db_session.commit()
    assert EffectiveAccessService(db_session).resolve_user(user).manager_tool_access.bucket_compare is False


def test_portal_lock_masks_preserved_override_and_rejects_new_activation(db_session, monkeypatch):
    settings = AppSettings()
    settings.portal.feature_policies.user_external_sharing = FeaturePolicy.DISABLED
    monkeypatch.setattr("app.services.portal.settings.load_app_settings_for_db", lambda _db: settings)
    account = make_s3_account(
        db_session,
        name="Policies",
        portal_settings_override={"allow_portal_user_external_sharing": True},
    )
    db_session.add(account)
    db_session.commit()
    service = PortalService(db_session)
    state = service.get_portal_account_settings(account)
    assert state.admin_override.allow_portal_user_external_sharing is True
    assert state.effective.allow_portal_user_external_sharing is False
    assert state.feature_states["allow_portal_user_external_sharing"].blocked_reason == "platform_disabled"
    account.portal_settings_override = None
    db_session.commit()
    with pytest.raises(PortalForbiddenError, match="disabled by the platform"):
        service.update_admin_portal_settings_override(account, PortalSettingsOverride(allow_portal_user_external_sharing=True))


def test_account_override_explicit_null_restores_inheritance(client, db_session):
    account = make_s3_account(
        db_session,
        name="Inherited",
        feature_overrides={"access_key_metadata": False},
    )
    db_session.add(account)
    db_session.commit()
    response = client.patch(
        f"/api/admin/accounts/{account.id}",
        json={"feature_overrides": {"access_key_metadata": None}},
    )
    assert response.status_code == 200, response.text
    assert "access_key_metadata" not in response.json()["feature_overrides"]

    db_session.refresh(account)
    assert "access_key_metadata" not in (account.feature_overrides or {})
    response = client.patch(f"/api/admin/accounts/{account.id}", json={"email": "changed@example.test"})
    assert response.status_code == 200, response.text
    assert "access_key_metadata" not in response.json()["feature_overrides"]


def test_resource_feature_override_application_preserves_patch_semantics(db_session):
    account = make_s3_account(
        db_session,
        name="Policy patch",
        feature_overrides={
            "access_key_metadata": False,
            "rgw_usage_metrics": True,
            "cost_estimation": False,
            "rgw_multisite_endpoint_switching": False,
        },
    )
    account_payload = S3AccountUpdate(
        feature_overrides={
            "access_key_metadata": None,
            "bucket_usage_stats": False,
            "cost_estimation": True,
            "rgw_multisite_endpoint_switching": True,
        },
    )
    apply_resource_feature_overrides(account_payload, account)

    assert account.feature_overrides == {
        "rgw_usage_metrics": True,
        "bucket_usage_stats": False,
        "cost_estimation": True,
        "rgw_multisite_endpoint_switching": True,
    }

    s3_user = S3User(
        name="Policy user",
        rgw_user_uid="policy-user",
        storage_endpoint_id=account.storage_endpoint_id,
        feature_overrides={
            "access_key_expiration": True,
            "activity_history": False,
            "rgw_usage_metrics": False,
            "cost_estimation": False,
            "bucket_usage_stats": False,
            "bucket_usage_stats_collection": False,
            "rgw_multisite_endpoint_switching": False,
        },
    )
    user_payload = S3UserUpdate(
        feature_overrides={
            "activity_history": None,
            "rgw_usage_metrics": True,
            "cost_estimation": True,
            "bucket_usage_stats": True,
            "bucket_usage_stats_collection": True,
            "rgw_multisite_endpoint_switching": None,
        },
    )
    apply_resource_feature_overrides(user_payload, s3_user)

    assert s3_user.feature_overrides == {
        "access_key_expiration": True,
        "rgw_usage_metrics": True,
        "cost_estimation": True,
        "bucket_usage_stats": True,
        "bucket_usage_stats_collection": True,
    }


@pytest.mark.parametrize(
    "policy,override,enabled,source",
    [
        (FeaturePolicy.DEFAULT_ON, None, True, "platform"),
        (FeaturePolicy.DEFAULT_ON, False, False, "resource"),
        (FeaturePolicy.TARGETED, None, False, "platform"),
        (FeaturePolicy.TARGETED, True, True, "resource"),
        (FeaturePolicy.DISABLED, True, False, "platform"),
    ],
)
def test_project_usage_capabilities_support_s3_user_overrides(policy, override, enabled, source):
    settings = AppSettings()
    settings.general.project_feature_policies.bucket_usage_stats = policy
    settings.general.project_collection_policies.bucket_usage_stats = policy
    s3_user = S3User(
        name="Composition policy user",
        rgw_user_uid="composition-policy-user",
        storage_endpoint_id=1,
        feature_overrides=_feature_overrides(
            bucket_usage_stats=override,
            bucket_usage_stats_collection=override,
        ),
    )

    composition = bucket_usage_stats_state(settings.general.project_feature_policies, s3_user)
    collection = bucket_usage_stats_collection_state(settings.general.project_collection_policies, s3_user)

    assert composition.enabled is enabled
    assert composition.source == source
    assert collection.enabled is enabled
    assert collection.source == source


@pytest.mark.parametrize(
    "policy,override,enabled,source",
    [
        (FeaturePolicy.DEFAULT_ON, None, True, "platform"),
        (FeaturePolicy.DEFAULT_ON, False, False, "resource"),
        (FeaturePolicy.TARGETED, None, False, "platform"),
        (FeaturePolicy.TARGETED, True, True, "resource"),
        (FeaturePolicy.DISABLED, True, False, "platform"),
    ],
)
def test_rgw_usage_metrics_policy_supports_s3_user_overrides(policy, override, enabled, source):
    settings = AppSettings()
    settings.manager.feature_policies.rgw_usage_metrics = policy
    s3_user = S3User(
        name="Metrics policy user",
        rgw_user_uid="metrics-policy-user",
        storage_endpoint_id=1,
        feature_overrides=_feature_overrides(rgw_usage_metrics=override),
    )

    state = manager_rgw_usage_metrics_state(settings.manager.feature_policies, s3_user)

    assert state.enabled is enabled
    assert state.source == source


def test_admin_portal_prohibition_returns_forbidden_before_logging_reconciliation(client, db_session, monkeypatch):
    settings = AppSettings()
    settings.portal.feature_policies.user_external_sharing = FeaturePolicy.DISABLED
    monkeypatch.setattr("app.services.portal.settings.load_app_settings_for_db", lambda _db: settings)
    account = make_s3_account(db_session, name="Locked project")
    db_session.add(account)
    db_session.commit()
    response = client.patch(
        f"/api/admin/accounts/{account.id}/portal-settings",
        json={"override": {"allow_portal_user_external_sharing": True}},
    )
    assert response.status_code == 403, response.text
    assert "disabled by the platform" in response.json()["detail"]
    db_session.refresh(account)
    assert account.portal_settings_override is None


def _manager_availability() -> dict[str, bool]:
    return {
        "bucket_quota_management": True,
        "ceph_s3_user_keys": True,
        "access_key_metadata": True,
        "access_key_expiration": True,
        "cost_estimation": True,
    }


@pytest.mark.parametrize(
    "policy,override,enabled,source,blocked_reason",
    [
        (FeaturePolicy.DEFAULT_ON, None, True, "platform", None),
        (FeaturePolicy.DEFAULT_ON, False, False, "resource", "resource_disabled"),
        (FeaturePolicy.TARGETED, True, True, "resource", None),
        (FeaturePolicy.DISABLED, True, False, "platform", "platform_disabled"),
    ],
)
def test_activity_history_policy_is_account_scoped(
    db_session,
    policy,
    override,
    enabled,
    source,
    blocked_reason,
):
    settings = AppSettings()
    settings.manager.feature_policies.activity_history = policy
    account = make_s3_account(
        db_session,
        name=f"Activity {policy.value} {override}",
        feature_overrides=_feature_overrides(activity_history=override),
    )

    state = manager_resource_states(
        settings.manager.feature_policies,
        account,
        _manager_availability(),
    )["activity_history"]

    assert state.enabled is enabled
    assert state.source == source
    assert state.blocked_reason == blocked_reason


def test_activity_history_is_supported_for_rgw_users(db_session):
    settings = AppSettings()
    s3_user = S3User(
        name="activity-user",
        rgw_user_uid="activity-user",
        rgw_access_key="AK",
        rgw_secret_key="SK",
        storage_endpoint_id=1,
    )

    state = manager_resource_states(
        settings.manager.feature_policies,
        s3_user,
        _manager_availability(),
    )["activity_history"]

    assert state.enabled is True
    assert state.source == "platform"
    assert state.blocked_reason is None


def test_activity_history_is_supported_for_shared_connections():
    settings = AppSettings()
    connection = S3Connection(
        created_by_user_id=1,
        name="shared-activity",
        is_shared=True,
        access_manager=True,
        access_browser=False,
        access_key_id="AK",
        secret_access_key="SK",
        feature_overrides={"activity_history": False},
    )

    state = manager_resource_states(
        settings.manager.feature_policies,
        None,
        _manager_availability(),
        activity_resource=connection,
    )["activity_history"]

    assert state.enabled is False
    assert state.source == "resource"
    assert state.blocked_reason == "resource_disabled"


def test_activity_history_override_explicit_null_restores_inheritance(client, db_session):
    account = make_s3_account(
        db_session,
        name="Activity inherited",
        feature_overrides={"activity_history": False},
    )
    db_session.add(account)
    db_session.commit()

    response = client.patch(
        f"/api/admin/accounts/{account.id}",
        json={"feature_overrides": {"activity_history": None}},
    )

    assert response.status_code == 200, response.text
    assert "activity_history" not in response.json()["feature_overrides"]
    db_session.refresh(account)
    assert "activity_history" not in (account.feature_overrides or {})


def test_resource_feature_registry_matches_api_feature_key_literals():
    from typing import get_args

    from app.models.managed_resource_features import (
        AccountFeatureKey,
        ConnectionFeatureKey,
        UserFeatureKey,
    )

    literal_keys = {
        ACCOUNT_RESOURCE_KIND: set(get_args(AccountFeatureKey)),
        USER_RESOURCE_KIND: set(get_args(UserFeatureKey)),
        CONNECTION_RESOURCE_KIND: set(get_args(ConnectionFeatureKey)),
    }
    policy_models = {
        "manager": ManagerFeaturePolicies,
        "project": ProjectFeaturePolicies,
        "project_collection": ProjectCollectionPolicies,
    }
    registry_keys = {kind: set() for kind in literal_keys}
    for feature in RESOURCE_FEATURES:
        assert feature.policy_group in policy_models
        assert feature.resource_kinds, feature.key
        assert feature.policy_attribute in policy_models[feature.policy_group].model_fields
        for kind in feature.resource_kinds:
            assert kind in literal_keys, feature.key
            registry_keys[kind].add(feature.key)
    assert registry_keys == literal_keys


def _frontend_feature_override_source() -> str:
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "src"
        / "api"
        / "featureOverrides.ts"
    )
    return path.read_text(encoding="utf-8")


def _const_tuple_keys(source: str, name: str) -> set[str]:
    import re

    match = re.search(rf"{name} = \[(.*?)\] as const", source, re.DOTALL)
    assert match is not None, f"{name} tuple not found in the frontend mirror"
    return set(re.findall(r'"(\w+)"', match.group(1)))


def test_frontend_feature_override_key_lists_match_api_key_literals():
    """The bundled frontend mirrors the per-resource-type key sets it posts."""
    import re
    from typing import get_args

    from app.models.managed_resource_features import (
        AccountFeatureKey,
        ConnectionFeatureKey,
        UserFeatureKey,
    )

    frontend = _frontend_feature_override_source()
    match = re.search(
        r"const accountFeatureDefaults = \{(.*?)\};", frontend, re.DOTALL
    )
    assert match is not None, "accountFeatureDefaults not found in the frontend mirror"
    account_keys = set(re.findall(r"^\s*(\w+):", match.group(1), re.MULTILINE))
    assert account_keys == set(get_args(AccountFeatureKey))

    user_keys = account_keys | _const_tuple_keys(frontend, "userOnlyFeatureKeys")
    assert user_keys == set(get_args(UserFeatureKey))

    connection_keys = _const_tuple_keys(frontend, "connectionFeatureKeys")
    assert connection_keys == set(get_args(ConnectionFeatureKey))


def test_frontend_native_payload_split_matches_policy_groups():
    """Native payloads always carry the non-manager policy-group features."""
    frontend = _frontend_feature_override_source()
    project_keys = _const_tuple_keys(frontend, "projectFeatureKeys")
    registry_keys = {
        feature.key
        for feature in RESOURCE_FEATURES
        if feature.policy_group != MANAGER_FEATURE_GROUP
        and ACCOUNT_RESOURCE_KIND in feature.resource_kinds
    }
    assert project_keys == registry_keys


def test_feature_override_payloads_reject_keys_outside_the_resource_type():
    from pydantic import ValidationError

    from app.models.s3_connection_admin import S3ConnectionAdminUpdate

    with pytest.raises(ValidationError):
        S3AccountUpdate(feature_overrides={"ceph_s3_user_keys": True})
    with pytest.raises(ValidationError):
        S3ConnectionAdminUpdate(feature_overrides={"bucket_quota_management": True})
    assert S3UserUpdate(
        feature_overrides={"ceph_s3_user_keys": None}
    ).feature_overrides == {"ceph_s3_user_keys": None}
    assert S3ConnectionAdminUpdate(
        feature_overrides={"activity_history": False}
    ).feature_overrides == {"activity_history": False}
