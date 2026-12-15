# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db import User
from app.models.access_key_metadata import AccessKeyMetadata, AccessKeyMetadataInput, AccessKeyStatusChange
from app.services.s3_execution_context import S3ExecutionContext
from app.models.s3_user import S3UserAccessKey, S3UserGeneratedKey
from app.routers.dependencies import (
    get_audit_service,
    get_current_account_user,
    require_manager_rgw_access_key_management,
)
from app.services.audit_service import AuditService
from app.services.access_key_metadata_service import AccessKeyMetadataService
from app.services.s3_user_key_management_service import S3UserKeyManagementService
from app.services.managed_private_access_query_service import (
    ManagedPrivateAccessQueryService,
    owner_label,
)
from app.utils.http_errors import raise_http_error_from_value_error, raise_http_exception_from_exception

router = APIRouter(prefix="/manager/ceph/keys", tags=["manager-ceph-keys"])


def _resolve_s3_user_id(context: S3ExecutionContext) -> int:
    s3_user_id = context.s3_user_id
    if not isinstance(s3_user_id, int) or s3_user_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ceph key management is not available for this context",
        )
    return s3_user_id


def _ensure_unmanaged_key(db: Session, s3_user_id: int, access_key: str) -> None:
    if ManagedPrivateAccessQueryService(db).managed_key("s3_user", s3_user_id, access_key) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This access key is protected by its BucketReef management workflow",
        )


@router.get("", response_model=list[S3UserAccessKey])
def list_ceph_access_keys(
    context: S3ExecutionContext = Depends(require_manager_rgw_access_key_management),
    _: User = Depends(get_current_account_user),
    db: Session = Depends(get_db),
) -> list[S3UserAccessKey]:
    try:
        source_id = _resolve_s3_user_id(context)
        service = S3UserKeyManagementService(db)
        keys = service.list_keys(source_id)
        metadata_service = AccessKeyMetadataService(db)
        metadata_service.apply_metadata(
            keys,
            metadata_service.s3_user_metadata(source_id),
            include_labels=metadata_service.availability_for_context(context).metadata,
        )
        managed = {
            row.access_key_id: row
            for row in ManagedPrivateAccessQueryService(db).managed_resources_for_source(
                "s3_user",
                source_id,
            )
            if row.access_key_id
        }
        for key in keys:
            provisioning = managed.get(key.access_key_id)
            if provisioning is not None:
                key.is_private_access_managed = True
                key.managed_connection_id = provisioning.s3_connection_id
                key.management_source = "private_access"
                key.management_owner = owner_label(provisioning)
        return keys
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


@router.post("", response_model=S3UserGeneratedKey, status_code=status.HTTP_201_CREATED)
def create_ceph_access_key(
    payload: AccessKeyMetadataInput | None = None,
    context: S3ExecutionContext = Depends(require_manager_rgw_access_key_management),
    current_user: User = Depends(get_current_account_user),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> S3UserGeneratedKey:
    s3_user_id = _resolve_s3_user_id(context)
    service = S3UserKeyManagementService(db)
    metadata_service = AccessKeyMetadataService(db)
    if payload is not None and payload.model_fields_set:
        try:
            metadata_service.validate_payload(context, payload)
        except PermissionError as exc:
            raise_http_exception_from_exception(status.HTTP_403_FORBIDDEN, exc)
        except ValueError as exc:
            raise_http_exception_from_exception(status.HTTP_400_BAD_REQUEST, exc)
    try:
        key = service.create_access_key_entry(s3_user_id)
        if payload is not None and payload.model_fields_set:
            row = metadata_service.set_s3_user_metadata(s3_user_id, key.access_key_id, payload)
            if row is not None:
                metadata_service.apply_metadata([key], {key.access_key_id: row})
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="create_s3_user_access_key",
            entity_type="s3_user",
            entity_id=str(s3_user_id),
            execution_context=context,
            metadata={"access_key_id": key.access_key_id},
        )
        return key
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


@router.patch("/{access_key}/metadata", response_model=AccessKeyMetadata)
def update_ceph_access_key_metadata(
    access_key: str,
    payload: AccessKeyMetadataInput,
    context: S3ExecutionContext = Depends(require_manager_rgw_access_key_management),
    current_user: User = Depends(get_current_account_user),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> AccessKeyMetadata:
    s3_user_id = _resolve_s3_user_id(context)
    if AccessKeyMetadataService(db).expiration_requested(payload):
        _ensure_unmanaged_key(db, s3_user_id, access_key)
    service = S3UserKeyManagementService(db)
    metadata_service = AccessKeyMetadataService(db)
    try:
        metadata_service.validate_payload(context, payload)
    except PermissionError as exc:
        raise_http_exception_from_exception(status.HTTP_403_FORBIDDEN, exc)
    except ValueError as exc:
        raise_http_exception_from_exception(status.HTTP_400_BAD_REQUEST, exc)
    try:
        existing = next((key for key in service.list_keys(s3_user_id) if key.access_key_id == access_key), None)
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access key not found")
        if metadata_service.expiration_requested(payload) and existing.is_ui_managed:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Expiration cannot be managed for BucketReef interface keys",
            )
        row = metadata_service.set_s3_user_metadata(s3_user_id, access_key, payload)
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="update_s3_user_access_key_metadata",
            entity_type="s3_user",
            entity_id=str(s3_user_id),
            execution_context=context,
            metadata={
                "access_key_id": access_key,
                "has_name": bool(row and row.name),
                "has_notes": bool(row and row.notes),
                "has_expiration": bool(row and row.expires_at),
            },
        )
        return metadata_service.to_api(row)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


@router.put("/{access_key}/status", response_model=S3UserAccessKey)
def update_ceph_access_key_status(
    access_key: str,
    payload: AccessKeyStatusChange,
    context: S3ExecutionContext = Depends(require_manager_rgw_access_key_management),
    current_user: User = Depends(get_current_account_user),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> S3UserAccessKey:
    s3_user_id = _resolve_s3_user_id(context)
    _ensure_unmanaged_key(db, s3_user_id, access_key)
    service = S3UserKeyManagementService(db)
    if payload.active and AccessKeyMetadataService(db).expiration_due(
        s3_user_id=s3_user_id,
        access_key_id=access_key,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Remove or move the expired access-key expiration before enabling this key",
        )
    try:
        updated = service.set_key_status(s3_user_id, access_key, payload.active)
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="update_s3_user_access_key_status",
            entity_type="s3_user",
            entity_id=str(s3_user_id),
            execution_context=context,
            metadata={"access_key_id": access_key, "active": payload.active},
        )
        return updated
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


@router.delete(
    "/{access_key}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_ceph_access_key(
    access_key: str,
    context: S3ExecutionContext = Depends(require_manager_rgw_access_key_management),
    current_user: User = Depends(get_current_account_user),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> Response:
    s3_user_id = _resolve_s3_user_id(context)
    _ensure_unmanaged_key(db, s3_user_id, access_key)
    service = S3UserKeyManagementService(db)
    try:
        service.delete_key(s3_user_id, access_key)
        AccessKeyMetadataService(db).delete_s3_user_metadata(s3_user_id, access_key)
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="delete_s3_user_access_key",
            entity_type="s3_user",
            entity_id=str(s3_user_id),
            execution_context=context,
            metadata={"access_key_id": access_key},
        )
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
