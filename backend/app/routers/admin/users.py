# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db import User as DbUser
from app.core.domain_enums import UserRole, is_superadmin_ui_role
from app.models.admin_listing import AdminOptionListingRequest
from app.models.user import (
    AdminUserListingRequest,
    PaginatedUserSummariesResponse,
    PaginatedUsersResponse,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.models.admin_ldap_import import LDAPImportRequest, LDAPImportSearchResponse
from app.routers.dependencies import (
    get_audit_service,
    get_current_ui_admin,
    get_user_query_service_dependency,
)
from app.routers.identity_security_policy import (
    ensure_actor_can_assign_role,
    ensure_actor_can_manage_user,
    require_admin_interactive_session,
    require_admin_sensitive_action,
)
from app.services.audit_service import AuditService
from app.services.user_associations_service import UserAssociationsService
from app.services.admin_ldap_user_import_service import AdminLdapUserImportService
from app.services.ldap_service import (
    LDAPAuthenticationError,
    LDAPAuthService,
    LDAPConfigurationError,
    LDAPProviderNotFoundError,
)
from app.services.avatar_image_service import MAX_AVATAR_BYTES
from app.services.user_avatar_service import UserAvatarService
from app.services.user_deletion_service import UserDeletionService
from app.services.user_output_service import UserOutputService
from app.services.user_provisioning_service import UserProvisioningService
from app.services.user_query_service import UserQueryService
from app.services.user_update_service import UserUpdateService
from app.services.identity_security_policy import (
    admin_user_update_requires_step_up,
    omit_unchanged_memberships,
    omit_unchanged_security_fields,
    omit_unchanged_workspace_links,
    validate_superadmin_delete,
    validate_superadmin_update,
)
from app.services.openstack_associations_service import omit_unchanged_openstack_cloud_links
from app.utils.http_errors import (
    raise_bad_request_from_value_error,
    raise_http_error_from_value_error,
)

router = APIRouter(prefix="/admin/users", tags=["admin-users"])


def get_user_associations_service_dependency(
    db: Session = Depends(get_db),
) -> UserAssociationsService:
    return UserAssociationsService(db)


def get_user_update_service_dependency(
    db: Session = Depends(get_db),
) -> UserUpdateService:
    return UserUpdateService(db)


def get_user_provisioning_service_dependency(
    db: Session = Depends(get_db),
) -> UserProvisioningService:
    return UserProvisioningService(db)


def get_user_deletion_service_dependency(
    db: Session = Depends(get_db),
) -> UserDeletionService:
    return UserDeletionService(db)


def get_user_output_service_dependency(
    db: Session = Depends(get_db),
) -> UserOutputService:
    return UserOutputService(db)


def _ldap_import_service(db: Session) -> AdminLdapUserImportService:
    return AdminLdapUserImportService(db, LDAPAuthService(db))


def _raise_ldap_import_error(
    exc: LDAPProviderNotFoundError | LDAPConfigurationError | LDAPAuthenticationError | ValueError,
) -> None:
    if isinstance(exc, LDAPProviderNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LDAP provider not found") from exc
    if isinstance(exc, LDAPConfigurationError):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="LDAP directory is unavailable or misconfigured",
        ) from exc
    if isinstance(exc, LDAPAuthenticationError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="LDAP import selection is no longer valid; search again",
        ) from exc
    raise_http_error_from_value_error(exc)


def _require_user(user_query_service: UserQueryService, user_id: int) -> DbUser:
    try:
        return user_query_service.require_by_id(user_id)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


def _require_superadmin_for_privileged_change(
    current_user: DbUser,
    *,
    role: Optional[str],
    can_access_ceph_admin: Optional[bool],
) -> None:
    wants_privileged_role = role in {
        UserRole.UI_ADMIN.value,
        UserRole.UI_SUPERADMIN.value,
    }
    wants_ceph_admin_grant = can_access_ceph_admin is True
    if (wants_privileged_role or wants_ceph_admin_grant) and not is_superadmin_ui_role(current_user.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superadmin users can assign administrator roles or grant privileged Ceph access",
        )


def _safe_update_audit_metadata(payload: UserUpdate) -> dict:
    metadata = payload.model_dump(exclude_unset=True)
    if "password" in metadata:
        metadata["password"] = "<redacted>"
    return metadata


def _require_superadmin_for_group_privileges(
    current_user: DbUser,
    associations_service: UserAssociationsService,
    *,
    group_ids: Optional[list[int]],
) -> None:
    if group_ids is None:
        return
    grants_ceph_admin = associations_service.groups_grant_ceph_admin(
        group_ids
    )
    if grants_ceph_admin and not is_superadmin_ui_role(current_user.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superadmin users can assign groups that grant privileged Ceph access",
        )


@router.get("", response_model=PaginatedUsersResponse)
def list_users(
    request: Request,
    query: Annotated[AdminUserListingRequest, Query()],
    user_query_service: UserQueryService = Depends(get_user_query_service_dependency),
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> PaginatedUsersResponse:
    require_admin_interactive_session(request, db, current_user)
    return user_query_service.list_users_page(query)


@router.get("/options", response_model=PaginatedUserSummariesResponse)
def list_user_options(
    request: Request,
    query: Annotated[AdminOptionListingRequest, Query()],
    user_query_service: UserQueryService = Depends(get_user_query_service_dependency),
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> PaginatedUserSummariesResponse:
    require_admin_interactive_session(request, db, current_user)
    return user_query_service.list_user_options_page(query)


@router.get("/ldap/search", response_model=LDAPImportSearchResponse)
def search_ldap_users_for_import(
    request: Request,
    provider_id: str = Query(..., min_length=1, max_length=128),
    q: str = Query(..., min_length=2, max_length=256),
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> LDAPImportSearchResponse:
    session = require_admin_interactive_session(request, db, current_user)
    try:
        return _ldap_import_service(db).search(
            actor=current_user,
            session=session,
            provider_id=provider_id,
            query=q,
        )
    except (
        LDAPProviderNotFoundError,
        LDAPConfigurationError,
        LDAPAuthenticationError,
        ValueError,
    ) as exc:
        _raise_ldap_import_error(exc)


@router.post("/ldap/import", response_model=UserOut)
def import_ldap_user(
    request: Request,
    payload: LDAPImportRequest,
    output_service: UserOutputService = Depends(get_user_output_service_dependency),
    user_query_service: UserQueryService = Depends(get_user_query_service_dependency),
    associations_service: UserAssociationsService = Depends(get_user_associations_service_dependency),
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    if payload.action == "create":
        assert payload.create is not None
        ensure_actor_can_assign_role(current_user, payload.create.role)
        _require_superadmin_for_privileged_change(
            current_user,
            role=payload.create.role,
            can_access_ceph_admin=payload.create.can_access_ceph_admin,
        )
        _require_superadmin_for_group_privileges(
            current_user,
            associations_service,
            group_ids=payload.create.group_ids,
        )
    else:
        assert payload.target_user_id is not None
        target = _require_user(user_query_service, payload.target_user_id)
        ensure_actor_can_manage_user(
            current_user,
            target,
            allow_self=is_superadmin_ui_role(current_user.role),
        )

    require_admin_sensitive_action(request, db, current_user)
    session = require_admin_interactive_session(request, db, current_user)
    try:
        user, provider_id = _ldap_import_service(db).import_user(
            payload,
            actor=current_user,
            session=session,
        )
    except (
        LDAPProviderNotFoundError,
        LDAPConfigurationError,
        LDAPAuthenticationError,
        ValueError,
    ) as exc:
        _raise_ldap_import_error(exc)

    audit_service.record_action(
        user=current_user,
        scope="admin",
        action=f"{payload.action}_ldap_ui_user",
        entity_type="ui_user",
        entity_id=str(user.id),
        metadata={"provider_id": provider_id, "mode": payload.action},
    )
    return output_service.to_out(user)


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    request: Request,
    payload: UserCreate,
    provisioning_service: UserProvisioningService = Depends(get_user_provisioning_service_dependency),
    output_service: UserOutputService = Depends(get_user_output_service_dependency),
    associations_service: UserAssociationsService = Depends(get_user_associations_service_dependency),
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    ensure_actor_can_assign_role(
        current_user,
        payload.role,
    )
    _require_superadmin_for_privileged_change(
        current_user,
        role=payload.role,
        can_access_ceph_admin=payload.can_access_ceph_admin,
    )
    _require_superadmin_for_group_privileges(
        current_user,
        associations_service,
        group_ids=payload.group_ids,
    )
    require_admin_sensitive_action(request, db, current_user)
    try:
        user = provisioning_service.create_user(payload)
        audit_service.record_action(
            user=current_user,
            scope="admin",
            action="create_ui_user",
            entity_type="ui_user",
            entity_id=str(user.id),
            metadata={
                "email": user.email,
                "role": user.role,
                "account_ids": [link.account_id for link in payload.account_links],
                "s3_user_ids": [link.s3_user_id for link in payload.s3_user_links],
                "s3_connection_ids": payload.s3_connection_ids,
                "group_ids": payload.group_ids,
                "openstack_cloud_ids": payload.openstack_cloud_ids,
            },
        )
        return output_service.to_out(user)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    request: Request,
    user_id: int,
    payload: UserUpdate,
    update_service: UserUpdateService = Depends(get_user_update_service_dependency),
    output_service: UserOutputService = Depends(get_user_output_service_dependency),
    user_query_service: UserQueryService = Depends(get_user_query_service_dependency),
    associations_service: UserAssociationsService = Depends(get_user_associations_service_dependency),
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    target = _require_user(user_query_service, user_id)
    ensure_actor_can_manage_user(current_user, target, allow_self=is_superadmin_ui_role(current_user.role))
    if payload.role is not None:
        ensure_actor_can_assign_role(current_user, payload.role)
    try:
        validate_superadmin_update(db, current_user, target, payload)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)
    _require_superadmin_for_privileged_change(
        current_user,
        role=payload.role,
        can_access_ceph_admin=payload.can_access_ceph_admin,
    )
    _require_superadmin_for_group_privileges(
        current_user,
        associations_service,
        group_ids=payload.group_ids,
    )
    require_admin_interactive_session(request, db, current_user)
    try:
        update_payload = omit_unchanged_openstack_cloud_links(db, target, payload)
        update_payload = omit_unchanged_workspace_links(db, target, update_payload)
        update_payload = omit_unchanged_memberships(db, target, update_payload)
        update_payload = omit_unchanged_security_fields(target, update_payload)
        if admin_user_update_requires_step_up(target, update_payload):
            require_admin_sensitive_action(request, db, current_user)
        user = update_service.update_user(user_id, update_payload)
        audit_service.record_action(
            user=current_user,
            scope="admin",
            action="update_ui_user",
            entity_type="ui_user",
            entity_id=str(user_id),
            metadata=_safe_update_audit_metadata(payload),
        )
        return output_service.to_out(user)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


def _avatar_target(
    request: Request,
    user_id: int,
    user_query_service: UserQueryService,
    actor: DbUser,
    db: Session,
) -> DbUser:
    target = _require_user(user_query_service, user_id)
    ensure_actor_can_manage_user(actor, target, allow_self=is_superadmin_ui_role(actor.role))
    require_admin_interactive_session(request, db, actor)
    return target


@router.put("/{user_id}/avatar", response_model=UserOut)
async def upload_user_avatar(
    request: Request,
    user_id: int,
    file: UploadFile = File(...),
    output_service: UserOutputService = Depends(get_user_output_service_dependency),
    user_query_service: UserQueryService = Depends(get_user_query_service_dependency),
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    target = _avatar_target(request, user_id, user_query_service, current_user, db)
    payload = await file.read(MAX_AVATAR_BYTES + 1)
    try:
        UserAvatarService(db).store_uploaded_image(target, payload, file.content_type)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)
    audit_service.record_action(
        user=current_user, scope="admin", action="upload_avatar", entity_type="ui_user", entity_id=str(target.id),
        metadata={"content_type": target.avatar_content_type, "size_bytes": len(payload)},
    )
    return output_service.to_out(target)


@router.delete("/{user_id}/avatar", response_model=UserOut)
def delete_user_avatar(
    request: Request,
    user_id: int,
    output_service: UserOutputService = Depends(get_user_output_service_dependency),
    user_query_service: UserQueryService = Depends(get_user_query_service_dependency),
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    target = _avatar_target(request, user_id, user_query_service, current_user, db)
    UserAvatarService(db).remove_uploaded_image(target)
    audit_service.record_action(
        user=current_user, scope="admin", action="delete_avatar", entity_type="ui_user", entity_id=str(target.id),
    )
    return output_service.to_out(target)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    request: Request,
    user_id: int,
    deletion_service: UserDeletionService = Depends(get_user_deletion_service_dependency),
    user_query_service: UserQueryService = Depends(get_user_query_service_dependency),
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> None:
    if current_user.id == user_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot delete your own user")
    target = _require_user(user_query_service, user_id)
    ensure_actor_can_manage_user(current_user, target)
    try:
        validate_superadmin_delete(db, current_user, target)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)
    require_admin_sensitive_action(request, db, current_user)
    try:
        deletion_service.delete_user(user_id)
        audit_service.record_action(
            user=current_user,
            scope="admin",
            action="delete_ui_user",
            entity_type="ui_user",
            entity_id=str(user_id),
        )
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
