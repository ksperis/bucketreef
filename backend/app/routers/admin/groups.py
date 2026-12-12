# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db import User
from app.core.domain_enums import is_superadmin_ui_role
from app.models.admin_listing import AdminOptionListingRequest
from app.models.ui_group import (
    PaginatedUiGroupSummariesResponse,
    PaginatedUiGroupsResponse,
    UiGroupCreate,
    UiGroupListingRequest,
    UiGroupOut,
    UiGroupUpdate,
)
from app.routers.dependencies import get_audit_service, get_current_ui_admin
from app.routers.identity_security_policy import require_admin_sensitive_action
from app.services.audit_service import AuditService
from app.services.avatar_image_service import MAX_AVATAR_BYTES
from app.services.identity_security_policy import (
    admin_group_create_requires_step_up,
    admin_group_update_requires_step_up,
    omit_unchanged_memberships,
    omit_unchanged_security_fields,
    omit_unchanged_workspace_links,
)
from app.services.openstack_associations_service import omit_unchanged_openstack_cloud_links
from app.services.ui_group_avatar_service import UiGroupAvatarService
from app.services.ui_group_query_service import UiGroupQueryService
from app.services.ui_groups_service import UiGroupsService
from app.utils.http_errors import (
    raise_bad_request_from_value_error,
    raise_http_error_from_value_error,
)

router = APIRouter(prefix="/admin/groups", tags=["admin-groups"])


def get_groups_service_dependency(
    db: Session = Depends(get_db),
) -> UiGroupsService:
    return UiGroupsService(db)


def get_group_query_service_dependency(
    db: Session = Depends(get_db),
) -> UiGroupQueryService:
    return UiGroupQueryService(db)


def _require_superadmin_for_privileged_grant(
    current_user: User,
    *,
    can_access_ceph_admin: Optional[bool],
) -> None:
    wants_ceph_admin_grant = can_access_ceph_admin is True
    if wants_ceph_admin_grant and not is_superadmin_ui_role(current_user.role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only superadmin users can grant privileged Ceph access",
        )


@router.get("", response_model=PaginatedUiGroupsResponse)
def list_groups(
    query: Annotated[UiGroupListingRequest, Query()],
    group_queries: UiGroupQueryService = Depends(get_group_query_service_dependency),
    _: User = Depends(get_current_ui_admin),
) -> PaginatedUiGroupsResponse:
    return group_queries.list_groups_page(query)


@router.get("/options", response_model=PaginatedUiGroupSummariesResponse)
def list_group_options(
    query: Annotated[AdminOptionListingRequest, Query()],
    group_queries: UiGroupQueryService = Depends(get_group_query_service_dependency),
    _: User = Depends(get_current_ui_admin),
) -> PaginatedUiGroupSummariesResponse:
    return group_queries.list_group_options_page(query)


@router.post("", response_model=UiGroupOut, status_code=status.HTTP_201_CREATED)
def create_group(
    request: Request,
    payload: UiGroupCreate,
    groups_service: UiGroupsService = Depends(get_groups_service_dependency),
    group_queries: UiGroupQueryService = Depends(get_group_query_service_dependency),
    current_user: User = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UiGroupOut:
    _require_superadmin_for_privileged_grant(
        current_user,
        can_access_ceph_admin=payload.can_access_ceph_admin,
    )
    if admin_group_create_requires_step_up(payload):
        require_admin_sensitive_action(request, db, current_user)
    try:
        group = groups_service.create_group(payload)
        audit_service.record_action(
            user=current_user,
            scope="admin",
            action="create_ui_group",
            entity_type="ui_group",
            entity_id=str(group.id),
            metadata={
                "name": group.name,
                "user_ids": payload.user_ids,
                "account_ids": [link.account_id for link in payload.account_links],
                "s3_user_ids": [link.s3_user_id for link in payload.s3_user_links],
                "s3_connection_ids": payload.s3_connection_ids,
                "can_access_ceph_admin": group.can_access_ceph_admin,
                "can_access_storage_ops": group.can_access_storage_ops,
            },
        )
        return group_queries.group_to_out(group)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)


@router.patch("/{group_id}", response_model=UiGroupOut)
def update_group(
    request: Request,
    group_id: int,
    payload: UiGroupUpdate,
    groups_service: UiGroupsService = Depends(get_groups_service_dependency),
    group_queries: UiGroupQueryService = Depends(get_group_query_service_dependency),
    current_user: User = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UiGroupOut:
    _require_superadmin_for_privileged_grant(
        current_user,
        can_access_ceph_admin=payload.can_access_ceph_admin,
    )
    try:
        existing_group = groups_service.get_group(group_id)
        update_payload = omit_unchanged_openstack_cloud_links(db, existing_group, payload)
        update_payload = omit_unchanged_workspace_links(db, existing_group, update_payload)
        update_payload = omit_unchanged_memberships(db, existing_group, update_payload)
        update_payload = omit_unchanged_security_fields(existing_group, update_payload)
        if admin_group_update_requires_step_up(existing_group, update_payload):
            require_admin_sensitive_action(request, db, current_user)
        group = groups_service.update_group(group_id, update_payload)
        audit_service.record_action(
            user=current_user,
            scope="admin",
            action="update_ui_group",
            entity_type="ui_group",
            entity_id=str(group_id),
            metadata=payload.model_dump(exclude_unset=True, exclude_none=True),
        )
        return group_queries.group_to_out(group)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


@router.put("/{group_id}/avatar", response_model=UiGroupOut)
async def upload_group_avatar(
    group_id: int,
    file: UploadFile = File(...),
    groups_service: UiGroupsService = Depends(get_groups_service_dependency),
    group_queries: UiGroupQueryService = Depends(get_group_query_service_dependency),
    current_user: User = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UiGroupOut:
    payload = await file.read(MAX_AVATAR_BYTES + 1)
    try:
        group = groups_service.get_group(group_id)
        UiGroupAvatarService(db).store_uploaded_image(group, payload, file.content_type)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    audit_service.record_action(
        user=current_user,
        scope="admin",
        action="upload_ui_group_avatar",
        entity_type="ui_group",
        entity_id=str(group_id),
        metadata={"content_type": group.avatar_content_type, "size_bytes": len(payload)},
    )
    return group_queries.group_to_out(group)


@router.delete("/{group_id}/avatar", response_model=UiGroupOut)
def delete_group_avatar(
    group_id: int,
    groups_service: UiGroupsService = Depends(get_groups_service_dependency),
    group_queries: UiGroupQueryService = Depends(get_group_query_service_dependency),
    current_user: User = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> UiGroupOut:
    try:
        group = groups_service.get_group(group_id)
        UiGroupAvatarService(db).remove_uploaded_image(group)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    audit_service.record_action(
        user=current_user,
        scope="admin",
        action="delete_ui_group_avatar",
        entity_type="ui_group",
        entity_id=str(group_id),
    )
    return group_queries.group_to_out(group)


@router.get("/{group_id}/avatar")
def read_group_avatar(
    group_id: int,
    _: User = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> Response:
    try:
        payload, content_type, version = UiGroupAvatarService(db).image(group_id)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    return Response(
        content=payload,
        media_type=content_type,
        headers={
            "Cache-Control": "private, max-age=86400",
            "ETag": f'"group-avatar-{group_id}-{version}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group(
    group_id: int,
    groups_service: UiGroupsService = Depends(get_groups_service_dependency),
    current_user: User = Depends(get_current_ui_admin),
    audit_service: AuditService = Depends(get_audit_service),
) -> None:
    try:
        group = groups_service.get_group(group_id)
        group_name = group.name
        groups_service.delete_group(group_id)
        audit_service.record_action(
            user=current_user,
            scope="admin",
            action="delete_ui_group",
            entity_type="ui_group",
            entity_id=str(group_id),
            metadata={"name": group_name},
        )
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
