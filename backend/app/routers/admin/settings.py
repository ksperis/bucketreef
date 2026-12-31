# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from collections.abc import Callable
from typing import NoReturn, TypeVar

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db import User
from app.models.app_settings import (
    AppSettings,
    GeneralFeatureLocks,
    IdentityProviderDeleteResult,
    QuotaNotificationSettings,
    QuotaNotificationTestEmailResult,
)
from app.models.cost import CostSettings
from app.models.ldap import LDAP_PROVIDER_CONFIG_FIELDS, LDAPProviderAdminItem, LDAPProviderAdminPayload
from app.models.oidc import OIDC_PROVIDER_CONFIG_FIELDS, OIDCProviderAdminItem, OIDCProviderAdminPayload
from app.routers.dependencies import get_audit_service, get_current_ui_superadmin
from app.routers.identity_security_policy import require_admin_sensitive_action
from app.utils.http_errors import (
    raise_bad_gateway_from_runtime,
    raise_http_exception_from_exception,
    raise_http_error_from_value_error,
)
from app.services.audit_service import AuditService
from app.services.cost_settings_service import CostSettingsService
from app.services.app_settings_service import (
    AppSettingsStaleError,
    DeploymentFeatureLockedError,
    get_app_settings_revision_for_db,
    get_general_feature_locks,
    require_editable_features,
    load_app_settings_for_db,
    load_app_settings_with_revision_for_db,
    load_default_app_settings,
    save_app_settings_for_db,
)
from app.services.deployment_configuration_state import (
    DeploymentConfigurationBusyError,
    deployment_configuration_operation,
)
from app.services.healthcheck_background_service import run_initial_healthchecks
from app.services.ldap_provider_settings_service import (
    create_ldap_provider,
    delete_ldap_provider,
    list_effective_ldap_providers,
    update_ldap_provider,
)
from app.services.oidc_provider_settings_service import (
    create_oidc_provider,
    delete_oidc_provider,
    list_effective_oidc_providers,
    update_oidc_provider,
)
from app.services.quota_alert_email_service import QuotaAlertEmailService
from app.services.portal.server_access_logging import PortalServerAccessLoggingReconcileError
from app.services.portal_service import PortalService
from app.utils.identity_provider_ids import normalize_identity_provider_id

router = APIRouter(prefix="/admin/settings", tags=["admin-settings"])

# Optimistic-concurrency revision of the persisted application settings
# document. GET exposes it; PUT accepts it as an optional precondition so a
# draft built from a stale base is rejected instead of silently replacing a
# newer document.
APP_SETTINGS_REVISION_HEADER = "X-App-Settings-Revision"


def _raise_stale_revision_conflict() -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": "stale_revision"},
    ) from None


_IdentityProviderAdminItemT = TypeVar(
    "_IdentityProviderAdminItemT",
    OIDCProviderAdminItem,
    LDAPProviderAdminItem,
)

_SENSITIVE_GENERAL_SETTINGS = (
    "ceph_admin_enabled",
    "openstack_enabled",
    "allow_login_access_keys",
    "allow_login_endpoint_list",
    "allow_login_custom_endpoint",
    "require_passkey_for_admins",
    "require_passkey_for_users",
    "allow_user_external_identity_link",
    "allow_user_external_identity_unlink",
    "allow_public_password_reset_request",
)


def _authentication_settings_changed(current: AppSettings, requested: AppSettings) -> bool:
    return any(
        getattr(current.general, field) != getattr(requested.general, field)
        for field in _SENSITIVE_GENERAL_SETTINGS
    )


def _portal_server_access_logging_changed(current: AppSettings, requested: AppSettings) -> bool:
    return (
        current.portal.feature_policies.server_access_logging
        != requested.portal.feature_policies.server_access_logging
    )


def _delete_identity_provider_settings(
    request: Request,
    provider_id: str,
    *,
    current_user: User,
    db: Session,
    audit: AuditService,
    delete_provider: Callable[[Session, str], None],
    provider_type: str,
) -> IdentityProviderDeleteResult:
    require_admin_sensitive_action(request, db, current_user)
    try:
        delete_provider(db, provider_id)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)

    normalized_provider_id = normalize_identity_provider_id(provider_id)
    audit.record_action(
        user=current_user,
        scope="admin",
        action=f"{provider_type}_provider.delete",
        entity_type=f"{provider_type}_provider",
        entity_id=normalized_provider_id,
        metadata={"provider_id": normalized_provider_id},
    )
    return IdentityProviderDeleteResult(status="deleted")


def _mutate_identity_provider_settings(
    request: Request,
    *,
    current_user: User,
    db: Session,
    audit: AuditService,
    mutate_provider: Callable[[], _IdentityProviderAdminItemT],
    provider_type: str,
    action: str,
    metadata: dict[str, object],
) -> _IdentityProviderAdminItemT:
    require_admin_sensitive_action(request, db, current_user)
    try:
        item = mutate_provider()
    except ValueError as exc:
        raise_http_error_from_value_error(exc)

    audit.record_action(
        user=current_user,
        scope="admin",
        action=f"{provider_type}_provider.{action}",
        entity_type=f"{provider_type}_provider",
        entity_id=item.provider_id,
        metadata=metadata,
    )
    return item


@router.get("", response_model=AppSettings)
def get_settings(
    response: Response,
    _: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
) -> AppSettings:
    settings, revision = load_app_settings_with_revision_for_db(db)
    response.headers[APP_SETTINGS_REVISION_HEADER] = str(revision)
    return settings


@router.get("/defaults", response_model=AppSettings)
def get_default_settings(_: User = Depends(get_current_ui_superadmin)) -> AppSettings:
    return load_default_app_settings()


@router.get("/general-feature-locks", response_model=GeneralFeatureLocks)
def get_general_feature_locks_route(
    _: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
) -> GeneralFeatureLocks:
    return get_general_feature_locks(db)


@router.get("/cost", response_model=CostSettings)
def get_cost_settings(
    _: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
) -> CostSettings:
    return CostSettingsService(db).get_settings()


@router.put("/cost", response_model=CostSettings)
def update_cost_settings(
    payload: CostSettings,
    current_user: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
    audit: AuditService = Depends(get_audit_service),
) -> CostSettings:
    try:
        saved = CostSettingsService(db).save_settings(payload)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    audit.record_action(
        user=current_user,
        scope="admin",
        action="cost.settings.update",
        entity_type="cost_settings",
        entity_id="global",
        metadata={
            "configured": saved.model is not None,
            "currency": saved.model.currency if saved.model is not None else None,
            "endpoint_override_ids": [item.storage_endpoint_id for item in saved.endpoint_overrides],
        },
    )
    return saved


@router.put("", response_model=AppSettings)
def update_settings(
    request: Request,
    payload: AppSettings,
    background_tasks: BackgroundTasks,
    expected_revision: int | None = Header(
        default=None, alias=APP_SETTINGS_REVISION_HEADER
    ),
    current_user: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
    audit: AuditService = Depends(get_audit_service),
) -> AppSettings:
    try:
        with deployment_configuration_operation(db):
            # Reject a stale draft as soon as the coordination lease is held,
            # before any interactive step-up or remote reconciliation runs.
            if expected_revision is not None and (
                get_app_settings_revision_for_db(db) != expected_revision
            ):
                _raise_stale_revision_conflict()
            current_settings = load_app_settings_for_db(db)
            try:
                locks = get_general_feature_locks(db)
                require_editable_features(payload, current_settings, [
                    field for field, lock in locks if lock.forced
                ])
            except DeploymentFeatureLockedError as exc:
                raise_http_exception_from_exception(status.HTTP_409_CONFLICT, exc)
            if _authentication_settings_changed(current_settings, payload):
                require_admin_sensitive_action(request, db, current_user)
            server_access_logging_summary = {"accounts": 0, "enabled": 0, "disabled": 0, "skipped": 0}
            if _portal_server_access_logging_changed(current_settings, payload):
                try:
                    server_access_logging_summary = PortalService(db).reconcile_all_portal_server_access_logging(payload.portal)
                except PortalServerAccessLoggingReconcileError as exc:
                    raise_bad_gateway_from_runtime(exc)
            try:
                # The service re-checks the revision under the deployment
                # configuration lock, closing the window between this early
                # check and the persisted write.
                saved = save_app_settings_for_db(db, payload, expected_revision=expected_revision)
            except DeploymentFeatureLockedError as exc:
                raise_http_exception_from_exception(status.HTTP_409_CONFLICT, exc)
            except AppSettingsStaleError:
                _raise_stale_revision_conflict()
    except DeploymentConfigurationBusyError as exc:
        raise_http_error_from_value_error(exc)
    audit.record_action(
        user=current_user,
        scope="admin",
        action="settings.update",
        entity_type="app_settings",
        entity_id="global",
        metadata={
            "sections": sorted(saved.model_dump().keys()),
            "feature_policies": {section: {"before": getattr(current_settings, section).feature_policies.model_dump(mode="json"),
                                          "after": getattr(saved, section).feature_policies.model_dump(mode="json")}
                                 for section in ("manager", "portal")},
            "portal_server_access_logging": server_access_logging_summary,
        },
    )
    if saved.general.endpoint_status_enabled and not current_settings.general.endpoint_status_enabled:
        background_tasks.add_task(run_initial_healthchecks)
    return saved


@router.get("/oidc/providers", response_model=list[OIDCProviderAdminItem])
def list_oidc_provider_settings(
    _: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
) -> list[OIDCProviderAdminItem]:
    return list_effective_oidc_providers(db)


@router.post("/oidc/providers", response_model=OIDCProviderAdminItem, status_code=status.HTTP_201_CREATED)
def create_oidc_provider_settings(
    request: Request,
    payload: OIDCProviderAdminPayload,
    current_user: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
    audit: AuditService = Depends(get_audit_service),
) -> OIDCProviderAdminItem:
    return _mutate_identity_provider_settings(
        request,
        current_user=current_user,
        db=db,
        audit=audit,
        mutate_provider=lambda: create_oidc_provider(db, payload),
        provider_type="oidc",
        action="create",
        metadata=_provider_audit_metadata(
            payload,
            fields=OIDC_PROVIDER_CONFIG_FIELDS,
            secret_action_field="client_secret_action",
            secret_action="set" if payload.client_secret else "none",
        ),
    )


@router.put("/oidc/providers/{provider_id}", response_model=OIDCProviderAdminItem)
def update_oidc_provider_settings(
    request: Request,
    provider_id: str,
    payload: OIDCProviderAdminPayload,
    current_user: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
    audit: AuditService = Depends(get_audit_service),
) -> OIDCProviderAdminItem:
    return _mutate_identity_provider_settings(
        request,
        current_user=current_user,
        db=db,
        audit=audit,
        mutate_provider=lambda: update_oidc_provider(db, provider_id, payload),
        provider_type="oidc",
        action="update",
        metadata=_provider_audit_metadata(
            payload,
            fields=OIDC_PROVIDER_CONFIG_FIELDS,
            secret_action_field="client_secret_action",
            secret_action=_secret_update_action(
                secret=payload.client_secret,
                clear=payload.clear_client_secret,
            ),
        ),
    )


@router.delete(
    "/oidc/providers/{provider_id}",
    response_model=IdentityProviderDeleteResult,
)
def delete_oidc_provider_settings(
    request: Request,
    provider_id: str,
    current_user: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
    audit: AuditService = Depends(get_audit_service),
) -> IdentityProviderDeleteResult:
    return _delete_identity_provider_settings(
        request,
        provider_id,
        current_user=current_user,
        db=db,
        audit=audit,
        delete_provider=delete_oidc_provider,
        provider_type="oidc",
    )


@router.get("/ldap/providers", response_model=list[LDAPProviderAdminItem])
def list_ldap_provider_settings(
    _: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
) -> list[LDAPProviderAdminItem]:
    return list_effective_ldap_providers(db)


@router.post("/ldap/providers", response_model=LDAPProviderAdminItem, status_code=status.HTTP_201_CREATED)
def create_ldap_provider_settings(
    request: Request,
    payload: LDAPProviderAdminPayload,
    current_user: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
    audit: AuditService = Depends(get_audit_service),
) -> LDAPProviderAdminItem:
    return _mutate_identity_provider_settings(
        request,
        current_user=current_user,
        db=db,
        audit=audit,
        mutate_provider=lambda: create_ldap_provider(db, payload),
        provider_type="ldap",
        action="create",
        metadata=_provider_audit_metadata(
            payload,
            fields=LDAP_PROVIDER_CONFIG_FIELDS,
            secret_action_field="bind_password_action",
            secret_action="set" if payload.bind_password else "none",
        ),
    )


@router.put("/ldap/providers/{provider_id}", response_model=LDAPProviderAdminItem)
def update_ldap_provider_settings(
    request: Request,
    provider_id: str,
    payload: LDAPProviderAdminPayload,
    current_user: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
    audit: AuditService = Depends(get_audit_service),
) -> LDAPProviderAdminItem:
    return _mutate_identity_provider_settings(
        request,
        current_user=current_user,
        db=db,
        audit=audit,
        mutate_provider=lambda: update_ldap_provider(db, provider_id, payload),
        provider_type="ldap",
        action="update",
        metadata=_provider_audit_metadata(
            payload,
            fields=LDAP_PROVIDER_CONFIG_FIELDS,
            secret_action_field="bind_password_action",
            secret_action=_secret_update_action(
                secret=payload.bind_password,
                clear=payload.clear_bind_password or payload.bind_dn is None,
            ),
        ),
    )


@router.delete(
    "/ldap/providers/{provider_id}",
    response_model=IdentityProviderDeleteResult,
)
def delete_ldap_provider_settings(
    request: Request,
    provider_id: str,
    current_user: User = Depends(get_current_ui_superadmin),
    db: Session = Depends(get_db),
    audit: AuditService = Depends(get_audit_service),
) -> IdentityProviderDeleteResult:
    return _delete_identity_provider_settings(
        request,
        provider_id,
        current_user=current_user,
        db=db,
        audit=audit,
        delete_provider=delete_ldap_provider,
        provider_type="ldap",
    )


@router.post("/quota-notifications/test-email", response_model=QuotaNotificationTestEmailResult)
def send_quota_notifications_test_email(
    payload: QuotaNotificationSettings,
    current_user: User = Depends(get_current_ui_superadmin),
) -> QuotaNotificationTestEmailResult:
    try:
        return QuotaNotificationTestEmailResult.model_validate(
            QuotaAlertEmailService().send_test_email(
                notification_settings=payload,
                recipient_email=current_user.email,
            )
        )
    except ValueError as exc:
        raise_http_exception_from_exception(status.HTTP_400_BAD_REQUEST, exc)


def _secret_update_action(*, secret: str | None, clear: bool) -> str:
    if clear:
        return "cleared"
    if secret:
        return "replaced"
    return "preserved"


def _provider_audit_metadata(
    payload: OIDCProviderAdminPayload | LDAPProviderAdminPayload,
    *,
    fields: tuple[str, ...],
    secret_action_field: str,
    secret_action: str,
) -> dict:
    return {
        "provider_id": payload.provider_id,
        "fields": list(fields),
        "enabled": payload.enabled,
        secret_action_field: secret_action,
    }
