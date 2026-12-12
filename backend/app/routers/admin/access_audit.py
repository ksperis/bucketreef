# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Admin effective-access audit endpoints."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db import User
from app.models.access_audit import (
    AccessAuditFilters,
    AccessAuditListingRequest,
    PaginatedAccessAuditResponse,
)
from app.models.managed_private_access import NativeS3Access
from app.routers.dependencies import get_current_ui_admin
from app.routers.identity_security_policy import ensure_actor_can_manage_user, require_admin_sensitive_action
from app.services.access_audit_service import AccessAuditService
from app.services.managed_private_access_cleanup_service import ManagedPrivateAccessCleanupService
from app.services.managed_private_access_errors import ManagedPrivateAccessConflict, ManagedPrivateAccessNotFound
from app.services.native_s3_access_service import NativeS3AccessService
from app.utils.http_headers import build_attachment_content_disposition
from app.utils.http_errors import http_exception_from_exception

router = APIRouter(prefix="/admin/access-audit", tags=["admin-access-audit"])


@router.get("/export.csv")
def export_access_audit_csv(
    filters: Annotated[AccessAuditFilters, Query()],
    _: User = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> Response:
    filename, payload = AccessAuditService(db).export_csv(filters)
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": build_attachment_content_disposition(filename)},
    )


@router.get("", response_model=PaginatedAccessAuditResponse)
def list_access_audit(
    query: Annotated[AccessAuditListingRequest, Query()],
    _: User = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> PaginatedAccessAuditResponse:
    return AccessAuditService(db).paginate(query)


@router.delete("/browser-self-service/{kind}/{resource_id}/{user_id}", status_code=204)
def remove_browser_self_service(
    request: Request,
    kind: Literal["account", "s3_user"],
    resource_id: int,
    user_id: int,
    actor: User = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> Response:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Self-service access not found")
    ensure_actor_can_manage_user(actor, target)
    require_admin_sensitive_action(request, db, actor)
    if not NativeS3AccessService(db).remove_self_service(actor, user_id, resource=(kind, resource_id)):
        raise HTTPException(status_code=404, detail="Self-service access not found")
    return Response(status_code=204)


@router.get("/managed-access/{user_id}", response_model=list[NativeS3Access])
def list_managed_native_access(
    user_id: int,
    actor: User = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> list[NativeS3Access]:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="UI user not found")
    ensure_actor_can_manage_user(actor, target)
    return NativeS3AccessService(db).list(target)


@router.delete("/managed-access/{user_id}/{provisioning_id}", status_code=204)
def delete_unused_managed_native_access(
    request: Request,
    user_id: int,
    provisioning_id: int,
    actor: User = Depends(get_current_ui_admin),
    db: Session = Depends(get_db),
) -> Response:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="UI user not found")
    ensure_actor_can_manage_user(actor, target)
    require_admin_sensitive_action(request, db, actor)
    try:
        ManagedPrivateAccessCleanupService(db).delete_unused_native_access(
            user=target, provisioning_id=provisioning_id, actor=actor,
        )
    except ManagedPrivateAccessNotFound as exc:
        raise http_exception_from_exception(404, exc) from exc
    except ManagedPrivateAccessConflict as exc:
        raise http_exception_from_exception(409, exc) from exc
    return Response(status_code=204)
