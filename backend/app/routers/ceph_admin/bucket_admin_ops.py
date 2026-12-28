# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.ceph_admin import (
    CephAdminAdminOpsResult,
    CephAdminBucketDeleteRequest,
    CephAdminBucketLinkRequest,
    CephAdminAdminOpsConfirmation,
)
from app.routers.ceph_admin.admin_ops_common import (
    admin_ops_network_failure as _network_failure,
    execute_admin_operation as _execute,
    invalidate_all_admin_ops_caches,
    require_confirmation,
)
from app.routers.ceph_admin.allocation_guards import require_unallocated_ceph_identity
from app.routers.ceph_admin.dependencies import ceph_admin_bucket_target, get_ceph_admin_context
from app.services.ceph_admin_context import CephAdminContext
from app.services.ceph_admin_audit import record_ceph_admin_action
from app.services.rgw_admin import RGWAdminError
from app.services.bucket_ui_tags_service import BucketUiTagsService
from app.services.rgw_bucket_target import RgwBucketTarget
from app.utils.rgw_identifiers import is_rgw_account_id
from app.utils.normalize import normalize_optional_string
from app.utils.rgw_payloads import extract_rgw_account_ids, extract_rgw_user_identity

router = APIRouter()


def _bucket_value(payload: Any, *keys: str) -> Optional[str]:
    if not isinstance(payload, dict):
        return None
    candidates = [payload]
    for nested_key in ("bucket", "data", "stats"):
        nested = payload.get(nested_key)
        if isinstance(nested, dict):
            candidates.append(nested)
    for candidate in candidates:
        for key in keys:
            value = normalize_optional_string(candidate.get(key))
            if value:
                return value
    return None


def _verified_account_target(payload: Any, expected_id: str) -> bool:
    if not isinstance(payload, dict) or payload.get("not_found") or payload.get("conflict"):
        return False
    return extract_rgw_account_ids(payload) == {expected_id}


def _verified_user_target(payload: Any, expected_uid: str, expected_tenant: Optional[str]) -> bool:
    if not isinstance(payload, dict) or payload.get("not_found") or payload.get("conflict"):
        return False
    try:
        actual_uid, actual_tenant = extract_rgw_user_identity(payload)
    except ValueError:
        return False
    if actual_uid != expected_uid:
        return False
    if expected_tenant:
        return actual_tenant == expected_tenant
    return actual_tenant is None


def _load_bucket_info(
    ctx: CephAdminContext,
    *,
    target: RgwBucketTarget,
    operation: str,
    action: str,
) -> dict[str, Any] | JSONResponse:
    try:
        bucket_info = ctx.rgw_admin.get_bucket_info(
            target.name,
            tenant=target.tenant or None,
            stats=False,
            allow_not_found=True,
        )
    except RGWAdminError as exc:
        return _network_failure(
            ctx,
            operation=operation,
            action=action,
            entity_type="rgw_bucket",
            entity_id=target.admin_ops_name,
            exc=exc,
        )
    if not isinstance(bucket_info, dict) or not bucket_info:
        record_ceph_admin_action(
            ctx,
            action=action,
            entity_type="rgw_bucket",
            entity_id=target.admin_ops_name,
            status="failure",
            message="RGW bucket was not found.",
            metadata={"validation": "bucket_not_found"},
        )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="RGW bucket not found.")
    return bucket_info


@router.delete("/buckets/{bucket}", response_model=CephAdminAdminOpsResult)
def delete_bucket(
    bucket: str,
    payload: CephAdminBucketDeleteRequest,
    tenant: Optional[str] = Query(default=None),
    ctx: CephAdminContext = Depends(get_ceph_admin_context),
    db: Session = Depends(get_db),
) -> JSONResponse:
    operation = "delete_bucket"
    action = "ceph_admin.bucket.delete"
    target = ceph_admin_bucket_target(ctx, bucket, tenant)
    expected = (
        f"PURGE AND DELETE BUCKET {target.admin_ops_name}"
        if payload.purge_objects
        else f"DELETE BUCKET {target.admin_ops_name}"
    )
    require_confirmation(
        ctx,
        actual=payload.confirmation,
        expected=expected,
        action=action,
        entity_type="rgw_bucket",
        entity_id=target.admin_ops_name,
    )
    options = {
        "purge_objects": payload.purge_objects,
        "bypass_gc": payload.bypass_gc,
    }
    response = _execute(
        ctx,
        operation=operation,
        action=action,
        entity_type="rgw_bucket",
        entity_id=target.admin_ops_name,
        call=lambda: ctx.rgw_admin.delete_bucket_operation(
            target.name,
            tenant=target.tenant or None,
            purge_objects=payload.purge_objects,
            bypass_gc=payload.bypass_gc,
        ),
        metadata={"options": options},
        invalidate=invalidate_all_admin_ops_caches,
    )
    if response.status_code == status.HTTP_200_OK:
        BucketUiTagsService(db).cleanup_deleted_bucket(target)
    return response


@router.post("/buckets/{bucket}/unlink", response_model=CephAdminAdminOpsResult)
def unlink_bucket(
    bucket: str,
    payload: CephAdminAdminOpsConfirmation,
    tenant: Optional[str] = Query(default=None),
    ctx: CephAdminContext = Depends(get_ceph_admin_context),
    db: Session = Depends(get_db),
) -> JSONResponse:
    operation = "unlink_bucket"
    action = "ceph_admin.bucket.unlink"
    target = ceph_admin_bucket_target(ctx, bucket, tenant)
    require_confirmation(
        ctx,
        actual=payload.confirmation,
        expected=f"UNLINK BUCKET {target.admin_ops_name}",
        action=action,
        entity_type="rgw_bucket",
        entity_id=target.admin_ops_name,
    )
    bucket_info = _load_bucket_info(
        ctx,
        target=target,
        operation=operation,
        action=action,
    )
    if isinstance(bucket_info, JSONResponse):
        return bucket_info
    current_owner = _bucket_value(bucket_info, "owner")
    if not current_owner:
        record_ceph_admin_action(
            ctx,
            action=action,
            entity_type="rgw_bucket",
            entity_id=target.admin_ops_name,
            status="failure",
            message="RGW did not return a current bucket owner.",
            metadata={"validation": "owner_missing"},
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The current RGW bucket owner could not be resolved.",
        )
    unlink_identity = (
        {"account_id": current_owner}
        if is_rgw_account_id(current_owner)
        else {"uid": current_owner}
    )
    require_unallocated_ceph_identity(db, "account" if "account_id" in unlink_identity else "s3_user", current_owner)
    return _execute(
        ctx,
        operation=operation,
        action=action,
        entity_type="rgw_bucket",
        entity_id=target.admin_ops_name,
        call=lambda: ctx.rgw_admin.unlink_bucket_operation(
            target,
            **unlink_identity,
        ),
        metadata={"old_owner": current_owner, "new_owner": None, "options": {}},
        invalidate=invalidate_all_admin_ops_caches,
    )


def _validate_link_target(
    ctx: CephAdminContext,
    *,
    payload: CephAdminBucketLinkRequest,
    operation: str,
    action: str,
    bucket_target: str,
) -> str | JSONResponse:
    raw_target = payload.target_id.strip()
    try:
        if payload.target_type == "account":
            target = ctx.rgw_admin.get_account(
                raw_target,
                allow_not_found=True,
                allow_not_implemented=True,
            )
            exists = _verified_account_target(target, raw_target)
        else:
            target_tenant = None
            target_uid = raw_target
            if "$" in raw_target:
                target_tenant, target_uid = raw_target.split("$", 1)
            target = ctx.rgw_admin.get_user(
                target_uid,
                tenant=target_tenant,
                allow_not_found=True,
            )
            exists = _verified_user_target(target, target_uid, target_tenant)
    except RGWAdminError as exc:
        return _network_failure(
            ctx,
            operation=operation,
            action=action,
            entity_type="rgw_bucket",
            entity_id=bucket_target,
            exc=exc,
            metadata={"new_owner": raw_target, "target_type": payload.target_type},
        )
    if not exists:
        missing = not isinstance(target, dict) or not target or target.get("not_found")
        record_ceph_admin_action(
            ctx,
            action=action,
            entity_type="rgw_bucket",
            entity_id=bucket_target,
            status="failure",
            message="The selected RGW link target could not be verified.",
            metadata={
                "validation": "target_not_found" if missing else "target_unverified",
                "new_owner": raw_target,
                "target_type": payload.target_type,
            },
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND if missing else status.HTTP_409_CONFLICT,
            detail=("The selected RGW User or Account was not found." if missing
                    else "The selected RGW User or Account identity could not be verified."),
        )
    return raw_target


@router.put("/buckets/{bucket}/link", response_model=CephAdminAdminOpsResult)
def link_bucket(
    bucket: str,
    payload: CephAdminBucketLinkRequest,
    tenant: Optional[str] = Query(default=None),
    ctx: CephAdminContext = Depends(get_ceph_admin_context),
    db: Session = Depends(get_db),
) -> JSONResponse:
    operation = "link_bucket"
    action = "ceph_admin.bucket.link"
    target = ceph_admin_bucket_target(ctx, bucket, tenant)
    selected_target = payload.target_id.strip()
    require_confirmation(
        ctx,
        actual=payload.confirmation,
        expected=f"LINK BUCKET {target.admin_ops_name} TO {selected_target}",
        action=action,
        entity_type="rgw_bucket",
        entity_id=target.admin_ops_name,
    )
    bucket_info = _load_bucket_info(
        ctx,
        target=target,
        operation=operation,
        action=action,
    )
    if isinstance(bucket_info, JSONResponse):
        return bucket_info
    current_owner = _bucket_value(bucket_info, "owner")
    if current_owner is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The current RGW bucket owner could not be resolved.")
    require_unallocated_ceph_identity(db, "account" if is_rgw_account_id(current_owner) else "s3_user", current_owner)
    require_unallocated_ceph_identity(
        db, "account" if payload.target_type == "account" else "s3_user", selected_target,
    )
    validated_target = _validate_link_target(
        ctx,
        payload=payload,
        operation=operation,
        action=action,
        bucket_target=target.admin_ops_name,
    )
    if isinstance(validated_target, JSONResponse):
        return validated_target
    bucket_id = _bucket_value(bucket_info, "id", "bucket_id", "bucket-id")
    metadata = {
        "old_owner": current_owner,
        "new_owner": validated_target,
        "target_type": payload.target_type,
        "bucket_id": bucket_id,
        "options": {},
    }
    link_identity = (
        {"account_id": validated_target}
        if payload.target_type == "account"
        else {"uid": validated_target}
    )
    return _execute(
        ctx,
        operation=operation,
        action=action,
        entity_type="rgw_bucket",
        entity_id=target.admin_ops_name,
        call=lambda: ctx.rgw_admin.link_bucket_operation(
            target,
            **link_identity,
            bucket_id=bucket_id,
        ),
        metadata=metadata,
        invalidate=invalidate_all_admin_ops_caches,
    )
