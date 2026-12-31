# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db import User as DbUser
from app.core.domain_enums import UserRole, is_admin_ui_role, is_superadmin_ui_role
from app.models.admin_listing import AdminOptionListingRequest
from app.models.user import (
    AdminUserListingRequest,
    PaginatedUserSummariesResponse,
    PaginatedUsersResponse,
    UserCreate,
    UserCreateIdentity,
    UserInvitationCreate,
    UserOut,
    UserUpdate,
)
from app.models.user_invitation import InvitationRevocation, OidcSigninInstructions
from app.models.admin_ldap_import import LDAPImportRequest, LDAPImportSearchResponse
from app.routers.dependencies import (
    get_audit_service,
    get_current_ui_admin,
)
from app.routers.identity_security_policy import (
    ensure_actor_can_assign_role,
    ensure_actor_can_manage_user,
    require_admin_interactive_session,
    require_admin_sensitive_action,
)
from app.routers.user_invitation_errors import invitation_route_errors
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
from app.services.asset_service import AssetService
from app.services.user_deletion_service import UserDeletionService
from app.services.user_invitation_service import UserInvitationService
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
    db: Session,
    *,
    group_ids: Optional[list[int]],
) -> None:
    if group_ids is None:
        return
    grants_ceph_admin = UserAssociationsService(db).groups_grant_ceph_admin(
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
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> PaginatedUsersResponse:
    require_admin_interactive_session(request, db, current_user)
    return UserQueryService(db).list_users_page(query)


@router.get("/options", response_model=PaginatedUserSummariesResponse)
def list_user_options(
    request: Request,
    query: Annotated[AdminOptionListingRequest, Query()],
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> PaginatedUserSummariesResponse:
    require_admin_interactive_session(request, db, current_user)
    return UserQueryService(db).list_user_options_page(query)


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
            db,
            group_ids=payload.create.group_ids,
        )
    else:
        assert payload.target_user_id is not None
        target = _require_user(UserQueryService(db), payload.target_user_id)
        ensure_actor_can_manage_user(
            current_user,
            target,
            allow_self=is_superadmin_ui_role(current_user.role),
        )

    require_admin_sensitive_action(request, db, current_user)
    session = require_admin_interactive_session(request, db, current_user)
    try:
        with invitation_route_errors():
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
    return UserOutputService(db).to_out(user, include_invitation=True)


def _authorize_user_creation(actor: DbUser, db: Session, payload: UserCreateIdentity) -> None:
    ensure_actor_can_assign_role(actor, payload.role)
    _require_superadmin_for_privileged_change(
        actor, role=payload.role, can_access_ceph_admin=payload.can_access_ceph_admin,
    )
    _require_superadmin_for_group_privileges(actor, db, group_ids=payload.group_ids)


def _live_invitation_admin(db: Session, actor_id: int) -> DbUser:
    actor = db.get(DbUser, actor_id, populate_existing=True)
    if actor is None or not actor.is_active or not is_admin_ui_role(actor.role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not authorized")
    return actor


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    request: Request,
    payload: UserCreate,
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    _authorize_user_creation(current_user, db, payload)
    require_admin_sensitive_action(request, db, current_user)
    try:
        user = UserProvisioningService(db).create_user(payload)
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
        return UserOutputService(db).to_out(user)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)


@router.post("/invitations", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def invite_user(
    request: Request,
    payload: UserInvitationCreate,
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> UserOut:
    require_admin_sensitive_action(request, db, current_user)
    actor_id = current_user.id

    def authorize(write_db: Session) -> None:
        _authorize_user_creation(_live_invitation_admin(write_db, actor_id), write_db, payload)

    with invitation_route_errors():
        user_id = UserInvitationService(db).create(
            payload, language=payload.language, actor_id=actor_id, authorize=authorize,
        )
        return UserOutputService(db).to_out(_require_user(UserQueryService(db), user_id), include_invitation=True)


@router.post("/oidc-signin-instructions", status_code=status.HTTP_204_NO_CONTENT)
def send_oidc_signin_instructions(
    request: Request,
    payload: OidcSigninInstructions,
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> None:
    # Simple untracked instructions for an address whose account does not exist
    # yet: the first OIDC sign-in provisions it under the configured policies.
    require_admin_sensitive_action(request, db, current_user)
    with invitation_route_errors():
        UserInvitationService(db).send_signin_instructions(
            email=str(payload.email), provider_id=payload.provider_id,
            language=payload.language, actor_id=current_user.id,
        )


@router.post("/{user_id}/invitation/resend", response_model=UserOut)
def resend_user_invitation(
    request: Request,
    user_id: int,
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> UserOut:
    require_admin_sensitive_action(request, db, current_user)
    actor_id = current_user.id

    def authorize(write_db: Session, user: DbUser) -> None:
        actor = _live_invitation_admin(write_db, actor_id)
        ensure_actor_can_manage_user(actor, user)
        _require_superadmin_for_group_privileges(
            actor, write_db, group_ids=[link.group_id for link in user.ui_group_links],
        )

    with invitation_route_errors():
        UserInvitationService(db).resend(user_id, actor_id=actor_id, authorize=authorize)
        return UserOutputService(db).to_out(_require_user(UserQueryService(db), user_id), include_invitation=True)


@router.post("/{user_id}/invitation/revoke", response_model=UserOut)
def revoke_user_invitation(
    request: Request,
    user_id: int,
    payload: InvitationRevocation,
    current_user: DbUser = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> UserOut:
    require_admin_sensitive_action(request, db, current_user)
    actor_id = current_user.id

    def authorize(write_db: Session, user: DbUser) -> None:
        ensure_actor_can_manage_user(_live_invitation_admin(write_db, actor_id), user)

    with invitation_route_errors():
        UserInvitationService(db).revoke(user_id, actor_id=actor_id, authorize=authorize)
        return UserOutputService(db).to_out(_require_user(UserQueryService(db), user_id), include_invitation=True)


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    request: Request,
    user_id: int,
    payload: UserUpdate,
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    target = _require_user(UserQueryService(db), user_id)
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
        db,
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
        user = UserUpdateService(db).update_user(user_id, update_payload)
        audit_service.record_action(
            user=current_user,
            scope="admin",
            action="update_ui_user",
            entity_type="ui_user",
            entity_id=str(user_id),
            metadata=_safe_update_audit_metadata(payload),
        )
        return UserOutputService(db).to_out(user, include_invitation=True)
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
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    target = _avatar_target(request, user_id, UserQueryService(db), current_user, db)
    payload = await file.read(MAX_AVATAR_BYTES + 1)
    try:
        content_type = AssetService(db).store_user_avatar_image(target, payload, file.content_type)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)
    audit_service.record_action(
        user=current_user, scope="admin", action="upload_avatar", entity_type="ui_user", entity_id=str(target.id),
        metadata={"content_type": content_type, "size_bytes": len(payload)},
    )
    return UserOutputService(db).to_out(target)


@router.delete("/{user_id}/avatar", response_model=UserOut)
def delete_user_avatar(
    request: Request,
    user_id: int,
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UserOut:
    target = _avatar_target(request, user_id, UserQueryService(db), current_user, db)
    AssetService(db).remove_user_avatar_image(target)
    audit_service.record_action(
        user=current_user, scope="admin", action="delete_avatar", entity_type="ui_user", entity_id=str(target.id),
    )
    return UserOutputService(db).to_out(target)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    request: Request,
    user_id: int,
    current_user: DbUser = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> None:
    if current_user.id == user_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot delete your own user")
    target = _require_user(UserQueryService(db), user_id)
    ensure_actor_can_manage_user(current_user, target)
    try:
        validate_superadmin_delete(db, current_user, target)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)
    require_admin_sensitive_action(request, db, current_user)
    try:
        UserDeletionService(db).delete_user(user_id)
        audit_service.record_action(
            user=current_user,
            scope="admin",
            action="delete_ui_user",
            entity_type="ui_user",
            entity_id=str(user_id),
        )
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
