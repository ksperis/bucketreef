# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.domain_errors import (
    S3ConnectionConflictError,
    S3ConnectionNotFoundError,
)
from app.db import User
from app.models.managed_private_access import NativeS3Access
from app.models.s3_connection import (
    S3Connection,
    S3ConnectionCreate,
    S3ConnectionCredentialsValidationRequest,
    S3ConnectionCredentialsValidationResult,
    S3ConnectionUpdate,
)
from app.models.storage_endpoint import StorageEndpointPublic
from app.models.tagging import TagDefinitionListResponse
from app.routers.dependencies import get_current_account_user
from app.services.audit_service import AuditService
from app.services.effective_access_service import EffectiveAccessService
from app.services.native_s3_access_service import NativeS3AccessService
from app.services.s3_connections_service import S3ConnectionsService
from app.services.managed_private_access_errors import (
    ManagedPrivateAccessCleanupPending,
    ManagedPrivateAccessConflict,
)
from app.services.managed_private_access_cleanup_service import (
    ManagedPrivateAccessCleanupService,
)
from app.services.s3_connection_query_service import S3ConnectionQueryService
from app.services.s3_connection_validation_service import S3ConnectionValidationService
from app.services.storage_endpoint_repository import StorageEndpointRepository
from app.services.tags_service import TagsService, serialize_tag_summaries
from app.utils.tagging import TAG_DOMAIN_PRIVATE_CONNECTION_USER
from app.core.sensitive_data import sanitize_error_detail
from app.utils.http_errors import (
    raise_http_error_from_value_error,
    raise_http_exception_from_exception,
)

router = APIRouter(prefix="/connections", tags=["connections"])
managed_access_router = APIRouter(prefix="/connections", tags=["connections"])


_SENSITIVE_UPDATE_FIELDS = frozenset(
    {
        "provider_hint",
        "storage_endpoint_id",
        "rgw_user_uid",
        "rgw_tenant",
        "rgw_account_id",
        "endpoint_url",
        "region",
        "access_key_id",
        "secret_access_key",
        "force_path_style",
        "verify_tls",
    }
)


def _ensure_manual_private_connection_creation_allowed(db: Session, user: User) -> None:
    if EffectiveAccessService(db).resolve_user(user).can_create_manual_private_connections:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Manual private S3 connection creation is not allowed for this user",
    )


@router.get("", response_model=list[S3Connection])
def list_connections(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> list[S3Connection]:
    return S3ConnectionQueryService(db).list_owned_private(user.id)


@managed_access_router.get("/managed-access", response_model=list[NativeS3Access])
def list_native_s3_access(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> list[NativeS3Access]:
    return NativeS3AccessService(db).list(user)


@router.delete("/managed-access/{provisioning_id}/self-service", status_code=204)
def remove_native_self_service(
    provisioning_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> Response:
    if not NativeS3AccessService(db).remove_self_service(user, user.id, provisioning_id=provisioning_id):
        raise HTTPException(status_code=404, detail="Self-service access not found")
    return Response(status_code=204)

@router.get("/storage-endpoints", response_model=list[StorageEndpointPublic])
def list_private_connection_storage_endpoints(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> list[StorageEndpointPublic]:
    _ensure_manual_private_connection_creation_allowed(db, user)
    return [
        StorageEndpointPublic(
            id=endpoint.id,
            name=endpoint.name,
            endpoint_url=endpoint.endpoint_url,
            is_default=endpoint.is_default,
        )
        for endpoint in StorageEndpointRepository(db).list_ordered()
    ]


@router.get("/tag-definitions", response_model=TagDefinitionListResponse)
def list_private_connection_tag_definitions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> TagDefinitionListResponse:
    service = TagsService(db)
    return TagDefinitionListResponse(
        items=service.list_definitions(
            domain_kind=TAG_DOMAIN_PRIVATE_CONNECTION_USER,
            owner_user_id=user.id,
        )
    )


@router.post("/validate-credentials", response_model=S3ConnectionCredentialsValidationResult)
def validate_connection_credentials(
    payload: S3ConnectionCredentialsValidationRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> S3ConnectionCredentialsValidationResult:
    _ensure_manual_private_connection_creation_allowed(db, user)
    service = S3ConnectionValidationService(db)
    try:
        return service.validate_credentials(payload, enforce_manual_endpoint_policy=True)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


@router.post("", response_model=S3Connection, status_code=status.HTTP_201_CREATED)
def create_connection(
    payload: S3ConnectionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> S3Connection:
    _ensure_manual_private_connection_creation_allowed(db, user)
    service = S3ConnectionsService(db)
    audit = AuditService(db)
    try:
        created = service.create(user.id, payload)
        audit.record_action(
            user=user,
            scope="browser",
            action="connection.create",
            entity_type="S3Connection",
            entity_id=created.id,
            metadata={
                "name": created.name,
                "endpoint_url": created.endpoint_url,
                "provider_hint": created.provider_hint,
                "is_shared": created.is_shared,
                "created_by_user_id": created.created_by_user_id,
                "access_manager": created.access_manager,
                "access_browser": created.access_browser,
                "can_manage_iam": created.capabilities["can_manage_iam"],
                "access_key_id": created.access_key_id,
                "tags": serialize_tag_summaries(created.tags),
            },
        )
        return created
    except ValueError as exc:
        raise_http_error_from_value_error(exc)


@router.patch("/{connection_id}", response_model=S3Connection)
def update_connection(
    connection_id: int,
    payload: S3ConnectionUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> S3Connection:
    service = S3ConnectionsService(db)
    queries = S3ConnectionQueryService(db)
    audit = AuditService(db)
    try:
        queries.get_owned(user.id, connection_id)
        if _SENSITIVE_UPDATE_FIELDS.intersection(payload.model_fields_set):
            _ensure_manual_private_connection_creation_allowed(db, user)
        updated = service.update(user.id, connection_id, payload)
        audit.record_action(
            user=user,
            scope="browser",
            action="connection.update",
            entity_type="S3Connection",
            entity_id=updated.id,
            metadata={
                "name": updated.name,
                "endpoint_url": updated.endpoint_url,
                "provider_hint": updated.provider_hint,
                "is_shared": updated.is_shared,
                "created_by_user_id": updated.created_by_user_id,
                "access_manager": updated.access_manager,
                "access_browser": updated.access_browser,
                "can_manage_iam": updated.capabilities["can_manage_iam"],
                "tags": serialize_tag_summaries(updated.tags),
            },
        )
        return updated
    except ValueError as exc:
        raise_http_error_from_value_error(exc)



@router.delete(
    "/{connection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_connection(
    connection_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_account_user),
) -> Response:
    service = S3ConnectionsService(db)
    queries = S3ConnectionQueryService(db)
    audit = AuditService(db)
    try:
        connection = queries.get_owned(user.id, connection_id)
        managed = connection.managed_private_access
        if managed is not None and managed.source_context_type in {"account", "s3_user"}:
            if not NativeS3AccessService(db).remove_self_service(user, user.id, connection_id=connection_id):
                raise HTTPException(status_code=404, detail="Self-service access not found")
            return Response(status_code=204)
        if ManagedPrivateAccessCleanupService(db).delete_owned_connection(
            user=user,
            connection_id=connection_id,
        ):
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        # Read minimal metadata for audit before deletion
        row = queries.get_owned(user.id, connection_id)
        from app.utils.s3_connection_endpoint import resolve_connection_details

        details = resolve_connection_details(row)
        audit_meta = {
            "name": row.name,
            "endpoint_url": details.endpoint_url,
            "provider_hint": details.provider,
        }
        service.delete(user.id, connection_id)
        audit.record_action(
            user=user,
            scope="browser",
            action="connection.delete",
            entity_type="S3Connection",
            entity_id=connection_id,
            metadata=audit_meta,
        )
    except S3ConnectionNotFoundError as exc:
        raise_http_error_from_value_error(exc)
    except ManagedPrivateAccessCleanupPending as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=sanitize_error_detail({"message": str(exc), "provisioning_id": exc.provisioning_id}),
        ) from exc
    except (ManagedPrivateAccessConflict, S3ConnectionConflictError) as exc:
        raise_http_error_from_value_error(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
