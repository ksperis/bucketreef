# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.runtime_surfaces import runtime_surface_enabled
from app.services.access_context_contracts import ManagerActor
from app.models.app_settings import BrandingSettings, GeneralSettingsView, LoginSettings
from app.models.runtime_surfaces import RuntimeSurfaces
from app.models.storage_endpoint import StorageEndpointPublic
from app.routers.dependencies import get_current_actor
from app.services.app_settings_service import load_app_settings_for_db
from app.services.deployment_configuration_state import get_deployment_configuration
from app.services.organization_scope import has_allocated_native_resources
from app.services.storage_endpoint_repository import StorageEndpointRepository
from app.services.user_invitation_email import smtp_relay_is_configured
from app.utils.s3_endpoint import configured_s3_endpoint

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/runtime-surfaces", response_model=RuntimeSurfaces)
def get_runtime_surfaces() -> RuntimeSurfaces:
    runtime = get_settings()
    return RuntimeSurfaces(
        admin=runtime_surface_enabled(runtime, "admin"),
        ceph_admin=runtime_surface_enabled(runtime, "ceph_admin"),
        storage_ops=runtime_surface_enabled(runtime, "storage_ops"),
        manager=runtime_surface_enabled(runtime, "manager"),
        portal=runtime_surface_enabled(runtime, "portal"),
        browser=runtime_surface_enabled(runtime, "browser"),
        organization=runtime_surface_enabled(runtime, "organization"),
    )


@router.get("/general", response_model=GeneralSettingsView)
def get_general_settings(
    _: ManagerActor = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> GeneralSettingsView:
    settings = load_app_settings_for_db(db)
    return GeneralSettingsView.from_settings(
        settings, smtp_configured=smtp_relay_is_configured(settings),
    )


@router.get("/login", response_model=LoginSettings)
def get_login_settings(db: Session = Depends(get_db)) -> LoginSettings:
    settings = load_app_settings_for_db(db)
    general = settings.general
    allow_access_keys = general.allow_login_access_keys and not has_allocated_native_resources(db)
    allow_list = general.allow_login_endpoint_list
    allow_custom = general.allow_login_custom_endpoint
    endpoints: list[StorageEndpointPublic] = []
    default_endpoint_url = None
    repository = StorageEndpointRepository(db)
    if allow_list:
        endpoints = [
            StorageEndpointPublic(
                id=endpoint.id,
                name=endpoint.name,
                endpoint_url=endpoint.endpoint_url,
                is_default=endpoint.is_default,
            )
            for endpoint in repository.list_ordered()
        ]
    if allow_access_keys:
        default_endpoint = repository.get_default_or_first()
        configuration = get_deployment_configuration(db)
        if default_endpoint is not None:
            default_endpoint_url = default_endpoint.endpoint_url
        elif configuration is None or not configuration.storage_endpoints_managed:
            default_endpoint_url = configured_s3_endpoint()
    # Never expose seed credentials through a public endpoint.
    return LoginSettings(
        allow_login_access_keys=allow_access_keys,
        allow_login_endpoint_list=allow_list,
        allow_login_custom_endpoint=allow_custom,
        allow_password_reset_request=general.allow_public_password_reset_request,
        default_endpoint_url=default_endpoint_url,
        endpoints=endpoints,
        login_logo_url=settings.branding.login_logo_url,
    )


@router.get("/branding", response_model=BrandingSettings)
def get_branding_settings(db: Session = Depends(get_db)) -> BrandingSettings:
    return load_app_settings_for_db(db).branding
