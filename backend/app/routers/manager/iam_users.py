# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.domain_errors import CompensationFailureError
from app.core.domain_errors import ResourceNameValidationError
from app.services.access_context_contracts import ManagerActor
from app.services.s3_execution_context import S3ExecutionContext
from app.models.access_key_metadata import AccessKeyMetadata, AccessKeyMetadataInput, AccessKeyStatusChange
from app.models.iam import (
    AccessKey,
    IAMDetailedPageRequest,
    IAMUser,
    IAMUserCreate,
    IAMUserPage,
    IAMUserUpdate,
    IAMUserWithKey,
)
from app.models.policy import InlinePolicy, Policy
from app.routers.dependencies import (
    get_s3_execution_context,
    get_audit_service,
    require_iam_capable_manager,
)
from app.utils.http_errors import (
    raise_bad_gateway_from_runtime,
    raise_http_error_from_value_error,
    raise_http_exception_from_exception,
)
from app.routers.manager.iam_common import (
    ensure_unmanaged_iam_user,
    ensure_inline_policy_name,
    get_iam_service_for_context,
    run_audited_iam_mutation,
    run_iam_read,
)
from app.routers.resource_name_validation import (
    raise_resource_name_validation_error,
    validate_inline_policy_request,
)
from app.services.audit_service import AuditService
from app.services.access_key_metadata_service import AccessKeyMetadataService
from app.services.manager_iam_support import (
    attach_iam_policy,
    create_iam_user,
    load_iam_user_details,
    load_inline_policies,
    managed_iam_user_source,
    portal_iam_owner,
    save_inline_policy,
    update_iam_user,
    validate_iam_user_create,
)
from app.services.managed_private_access_query_service import (
    ManagedPrivateAccessQueryService,
)
from app.services.managed_private_access_sources import iam_source_reference
from app.services.manager_personal_access_service import ManagerPersonalAccessService, owner_label
from app.services.rgw_iam import RGWIAMError, RGWIAMService

router = APIRouter(prefix="/manager/iam/users", tags=["manager-iam-users"])


def _annotate_managed_user(db: Session, context: S3ExecutionContext, item: IAMUser) -> IAMUser:
    managed = managed_iam_user_source(db, context, item.name)
    if managed is not None:
        item.is_bucketreef_managed = True
        item.management_source = managed[0]
        if managed[0] in {"private_access", "private_connection"}:
            item.is_private_access_managed = True
            item.managed_connection_id = managed[1]
            source = iam_source_reference(context)
            row = ManagedPrivateAccessQueryService(db).managed_iam_user(*source, item.name) if source else None
            item.management_owner = owner_label(row) if row is not None else None
        else:
            item.management_owner = portal_iam_owner(db, context, item.name)
    return item


def _ensure_unmanaged_user(db: Session, context: S3ExecutionContext, user_name: str) -> None:
    ensure_unmanaged_iam_user(db, context, user_name)


@router.get("/page", response_model=IAMUserPage)
def list_users_page(
    query: Annotated[IAMDetailedPageRequest, Depends()],
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    db: Session = Depends(get_db),
    _: ManagerActor = Depends(require_iam_capable_manager),
) -> IAMUserPage:
    service = get_iam_service_for_context(context)
    try:
        users, next_marker = service.list_users_page(
            marker=query.marker,
            max_items=query.page_size,
            search=query.search,
        )
        if query.include_details:
            users = [load_iam_user_details(service, user) for user in users]
        return IAMUserPage(
            items=[_annotate_managed_user(db, context, user) for user in users],
            next_marker=next_marker,
        )
    except RGWIAMError as exc:
        raise_bad_gateway_from_runtime(exc)


@router.get("/{user_name}", response_model=IAMUser)
def get_user(
    user_name: str,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    db: Session = Depends(get_db),
    _: ManagerActor = Depends(require_iam_capable_manager),
) -> IAMUser:
    service = get_iam_service_for_context(context)
    try:
        user = service.get_user(user_name)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        return _annotate_managed_user(db, context, load_iam_user_details(service, user))
    except RGWIAMError as exc:
        raise_bad_gateway_from_runtime(exc)


@router.patch("/{user_name}", response_model=IAMUser)
def update_user(
    user_name: str,
    payload: IAMUserUpdate,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> IAMUser:
    service = get_iam_service_for_context(context)
    try:
        result = update_iam_user(db, context, service, user_name, payload)
        if result.name_updated or result.path_updated:
            audit_service.record_action(
                user=current_user,
                scope="manager",
                action="update_iam_user",
                entity_type="iam_user",
                entity_id=result.user.name,
                execution_context=context,
                metadata={
                    "previous_name": result.previous_name,
                    "name_updated": result.name_updated,
                    "path_updated": result.path_updated,
                },
            )
        return _annotate_managed_user(db, context, result.user)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    except RGWIAMError as exc:
        raise_bad_gateway_from_runtime(exc)


@router.post("", response_model=IAMUserWithKey, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: IAMUserCreate,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> IAMUserWithKey:
    try:
        validate_iam_user_create(payload, context)
    except ResourceNameValidationError as exc:
        raise_resource_name_validation_error(exc)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    ensure_unmanaged_iam_user(db, context, payload.name, allow_personal_access=False)
    service = get_iam_service_for_context(context)
    try:
        result = create_iam_user(service, payload)
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="create_iam_user",
            entity_type="iam_user",
            entity_id=payload.name,
            execution_context=context,
            metadata={
                "create_key": payload.create_key,
                "groups": payload.groups,
                "policies": payload.policies,
                "inline_policies": [p.name for p in payload.inline_policies],
                "access_key_created": result.access_key is not None,
            },
        )
        return result
    except RGWIAMError as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)


@router.delete("/{user_name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_name: str,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> None:
    _ensure_unmanaged_user(db, context, user_name)
    service = get_iam_service_for_context(context)
    try:
        personal = ManagerPersonalAccessService(db)
        record_id = personal.prepare(iam_source_reference(context), username=user_name)
        if record_id is not None:
            db.rollback()
        service.delete_user(user_name)
        personal.reconcile(record_id, username=user_name, deleted_user=True)
        if context.id is not None:
            AccessKeyMetadataService(db).delete_iam_principal_metadata(context.id, user_name)
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="delete_iam_user",
            entity_type="iam_user",
            entity_id=user_name,
            execution_context=context,
        )
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    except RGWIAMError as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)


@router.get("/{user_name}/keys", response_model=list[AccessKey])
def list_access_keys(
    user_name: str,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    _: ManagerActor = Depends(require_iam_capable_manager),
    db: Session = Depends(get_db),
) -> list[AccessKey]:
    service = get_iam_service_for_context(context)
    try:
        keys = service.list_access_keys(user_name)
        metadata_service = AccessKeyMetadataService(db)
        if context.id is not None:
            metadata_service.apply_metadata(
                keys,
                metadata_service.iam_metadata(context.id, user_name),
                include_labels=metadata_service.metadata_enabled_for_context(context),
            )
        source = iam_source_reference(context)
        if source is not None:
            managed = {
                row.access_key_id: row
                for row in ManagedPrivateAccessQueryService(db).managed_resources_for_source(*source)
                if row.iam_username == user_name and row.access_key_id
            }
            for key in keys:
                provisioning = managed.get(key.access_key_id)
                if provisioning is not None:
                    key.is_private_access_managed = True
                    key.managed_connection_id = provisioning.s3_connection_id
                    key.management_source = "private_access" if source[0] == "account" else "private_connection"
                    key.management_owner = owner_label(provisioning)
        principal_source = managed_iam_user_source(db, context, user_name)
        for key in keys:
            if not key.is_private_access_managed and principal_source is not None:
                if principal_source[0] == "portal":
                    key.management_source = "portal"
                    key.management_owner = (portal_iam_owner(db, context, user_name, access_key_id=key.access_key_id)
                                            or portal_iam_owner(db, context, user_name))
                elif principal_source[0] == "private_connection" and source is not None:
                    key.management_source = "private_connection"
                    row = ManagedPrivateAccessQueryService(db).managed_iam_user(*source, user_name)
                    key.management_owner = owner_label(row) if row is not None else None
        return keys
    except RGWIAMError as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)


@router.post("/{user_name}/keys", response_model=AccessKey, status_code=status.HTTP_201_CREATED)
def create_access_key(
    user_name: str,
    payload: AccessKeyMetadataInput | None = None,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> AccessKey:
    _ensure_unmanaged_user(db, context, user_name)
    metadata_service = AccessKeyMetadataService(db)
    if payload is not None and payload.model_fields_set:
        if context.id is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access-key details are not available for this context")
        try:
            metadata_service.validate_payload(context, payload)
        except PermissionError as exc:
            raise_http_exception_from_exception(status.HTTP_403_FORBIDDEN, exc)
        except ValueError as exc:
            raise_http_exception_from_exception(status.HTTP_400_BAD_REQUEST, exc)
    service = get_iam_service_for_context(context)
    try:
        key = service.create_access_key(user_name)
        if payload is not None and payload.model_fields_set and context.id is not None:
            try:
                row = metadata_service.set_iam_metadata(context.id, user_name, key.access_key_id, payload)
            except Exception:
                try:
                    service.delete_access_key(user_name, key.access_key_id)
                except Exception as cleanup_exc:
                    raise CompensationFailureError(
                        "Unable to persist IAM access-key metadata and remote key cleanup failed"
                    ) from cleanup_exc
                raise
            if row is not None:
                metadata_service.apply_metadata([key], {key.access_key_id: row})
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="create_access_key",
            entity_type="iam_user",
            entity_id=user_name,
            execution_context=context,
            metadata={"access_key_id": key.access_key_id},
        )
        return key
    except RGWIAMError as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)


@router.patch("/{user_name}/keys/{access_key_id}/metadata", response_model=AccessKeyMetadata)
def update_access_key_metadata(
    user_name: str,
    access_key_id: str,
    payload: AccessKeyMetadataInput,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> AccessKeyMetadata:
    _ensure_unmanaged_user(db, context, user_name)
    metadata_service = AccessKeyMetadataService(db)
    if context.id is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access-key details are not available for this context")
    try:
        metadata_service.validate_payload(context, payload)
    except PermissionError as exc:
        raise_http_exception_from_exception(status.HTTP_403_FORBIDDEN, exc)
    except ValueError as exc:
        raise_http_exception_from_exception(status.HTTP_400_BAD_REQUEST, exc)
    service = get_iam_service_for_context(context)
    try:
        if not any(key.access_key_id == access_key_id for key in service.list_access_keys(user_name)):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Access key not found")
        row = metadata_service.set_iam_metadata(context.id, user_name, access_key_id, payload)
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="update_access_key_metadata",
            entity_type="iam_user",
            entity_id=user_name,
            execution_context=context,
            metadata={
                "access_key_id": access_key_id,
                "has_name": bool(row and row.name),
                "has_notes": bool(row and row.notes),
                "has_expiration": bool(row and row.expires_at),
            },
        )
        return metadata_service.to_api(row)
    except RGWIAMError as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)


@router.put("/{user_name}/keys/{access_key_id}/status", response_model=AccessKey)
def update_access_key_status(
    user_name: str,
    access_key_id: str,
    payload: AccessKeyStatusChange,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> AccessKey:
    _ensure_unmanaged_user(db, context, user_name)
    if payload.active and context.id is not None and AccessKeyMetadataService(db).expiration_due(
        account_id=context.id,
        principal_name=user_name,
        access_key_id=access_key_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Remove or move the expired access-key expiration before enabling this key",
        )
    service = get_iam_service_for_context(context)
    status_value = "Active" if payload.active else "Inactive"
    try:
        personal = ManagerPersonalAccessService(db)
        record_id = personal.prepare(iam_source_reference(context), username=user_name, access_key=access_key_id)
        if record_id is not None:
            db.rollback()
        service.update_access_key_status(user_name, access_key_id, status_value)
        personal.reconcile(record_id, username=user_name, active=payload.active, access_key=access_key_id)
        updated = next(
            (key for key in service.list_access_keys(user_name) if key.access_key_id == access_key_id),
            None,
        )
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="update_access_key_status",
            entity_type="iam_user",
            entity_id=user_name,
            execution_context=context,
            metadata={"access_key_id": access_key_id, "active": payload.active},
        )
        if updated:
            return updated
        return AccessKey(access_key_id=access_key_id, status=status_value)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    except RGWIAMError as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)


@router.delete("/{user_name}/keys/{access_key_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_access_key(
    user_name: str,
    access_key_id: str,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> None:
    _ensure_unmanaged_user(db, context, user_name)
    service = get_iam_service_for_context(context)
    try:
        personal = ManagerPersonalAccessService(db)
        record_id = personal.prepare(iam_source_reference(context), username=user_name, access_key=access_key_id)
        if record_id is not None:
            db.rollback()
        service.delete_access_key(user_name, access_key_id)
        personal.reconcile(record_id, username=user_name, deleted_key=access_key_id)
        if context.id is not None:
            AccessKeyMetadataService(db).delete_iam_metadata(context.id, user_name, access_key_id)
        audit_service.record_action(
            user=current_user,
            scope="manager",
            action="delete_access_key",
            entity_type="iam_user",
            entity_id=user_name,
            execution_context=context,
            metadata={"access_key_id": access_key_id},
        )
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    except RGWIAMError as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)


@router.get("/{user_name}/inline-policies", response_model=list[InlinePolicy])
def list_user_inline_policies(
    user_name: str,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    _: ManagerActor = Depends(require_iam_capable_manager),
) -> list[InlinePolicy]:
    service = get_iam_service_for_context(context)
    return run_iam_read(
        lambda: load_inline_policies(
            user_name,
            list_names_fn=service.list_user_inline_policies,
            get_policy_fn=service.get_user_inline_policy,
        )
    )


@router.put("/{user_name}/inline-policies/{policy_name}", response_model=InlinePolicy)
def put_user_inline_policy(
    user_name: str,
    policy_name: str,
    payload: InlinePolicy,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> InlinePolicy:
    _ensure_unmanaged_user(db, context, user_name)
    validate_inline_policy_request(payload.name, "user", context)
    validate_inline_policy_request(policy_name, "user", context, loc=("path", "policy_name"))
    ensure_inline_policy_name(payload, policy_name)
    service = get_iam_service_for_context(context)
    return run_audited_iam_mutation(
        mutation=lambda: save_inline_policy(
            user_name,
            policy_name=policy_name,
            document=payload.document,
            put_policy_fn=service.put_user_inline_policy,
            get_policy_fn=service.get_user_inline_policy,
        ),
        audit_service=audit_service,
        current_user=current_user,
        context=context,
        action="put_user_inline_policy",
        entity_type="iam_user",
        entity_id=user_name,
        metadata={"policy_name": policy_name},
    )


@router.delete("/{user_name}/inline-policies/{policy_name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user_inline_policy(
    user_name: str,
    policy_name: str,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> None:
    _ensure_unmanaged_user(db, context, user_name)
    service = get_iam_service_for_context(context)
    run_audited_iam_mutation(
        mutation=lambda: service.delete_user_inline_policy(user_name, policy_name),
        audit_service=audit_service,
        current_user=current_user,
        context=context,
        action="delete_user_inline_policy",
        entity_type="iam_user",
        entity_id=user_name,
        metadata={"policy_name": policy_name},
    )


@router.get("/{user_name}/policies", response_model=list[Policy])
def list_user_policies(
    user_name: str,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    _: ManagerActor = Depends(require_iam_capable_manager),
) -> list[Policy]:
    service = get_iam_service_for_context(context)
    return run_iam_read(lambda: service.list_user_policies(user_name))


@router.post("/{user_name}/policies", response_model=Policy, status_code=status.HTTP_201_CREATED)
def attach_user_policy(
    user_name: str,
    payload: Policy,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> Policy:
    _ensure_unmanaged_user(db, context, user_name)
    service = get_iam_service_for_context(context)
    return run_audited_iam_mutation(
        mutation=lambda: attach_iam_policy(
            user_name,
            payload,
            attach_policy_fn=service.attach_user_policy,
            get_policy_fn=service.get_policy,
        ),
        audit_service=audit_service,
        current_user=current_user,
        context=context,
        action="attach_user_policy",
        entity_type="iam_user",
        entity_id=user_name,
        metadata={"policy_arn": payload.arn},
    )


@router.delete("/{user_name}/policies/{policy_arn:path}", status_code=status.HTTP_204_NO_CONTENT)
def detach_user_policy(
    user_name: str,
    policy_arn: str,
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    current_user: ManagerActor = Depends(require_iam_capable_manager),
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> None:
    _ensure_unmanaged_user(db, context, user_name)
    service = get_iam_service_for_context(context)
    run_audited_iam_mutation(
        mutation=lambda: service.detach_user_policy(user_name, policy_arn),
        audit_service=audit_service,
        current_user=current_user,
        context=context,
        action="detach_user_policy",
        entity_type="iam_user",
        entity_id=user_name,
        metadata={"policy_arn": policy_arn},
    )
