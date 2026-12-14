# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.db import User
from app.routers.dependencies import get_current_account_user
from app.core.sensitive_data import sanitize_error_detail
from app.services.managed_private_access_errors import (
    ManagedPrivateAccessCleanupPending,
    ManagedPrivateAccessConflict,
    ManagedPrivateAccessError,
    ManagedPrivateAccessForbidden,
    ManagedPrivateAccessNotFound,
)
from app.services.managed_private_access_cleanup_service import (
    ManagedPrivateAccessCleanupService,
)
from app.utils.http_errors import http_exception_from_exception

router = APIRouter(prefix="/manager/private-access", tags=["manager-private-access"])


def _translate_error(exc: ManagedPrivateAccessError) -> HTTPException:
    if isinstance(exc, ManagedPrivateAccessNotFound):
        return http_exception_from_exception(status.HTTP_404_NOT_FOUND, exc)
    if isinstance(exc, ManagedPrivateAccessForbidden):
        return http_exception_from_exception(status.HTTP_403_FORBIDDEN, exc)
    if isinstance(exc, ManagedPrivateAccessCleanupPending):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=sanitize_error_detail({"message": str(exc), "provisioning_id": exc.provisioning_id}),
        )
    if isinstance(exc, ManagedPrivateAccessConflict):
        return http_exception_from_exception(status.HTTP_409_CONFLICT, exc)
    return http_exception_from_exception(status.HTTP_400_BAD_REQUEST, exc)


@router.post("/{connection_id}/retry-cleanup", status_code=status.HTTP_204_NO_CONTENT)
def retry_private_access_cleanup(
    connection_id: int,
    user: User = Depends(get_current_account_user),
    db: Session = Depends(get_db),
) -> Response:
    try:
        ManagedPrivateAccessCleanupService(db).retry_cleanup(
            user=user,
            connection_id=connection_id,
        )
    except ManagedPrivateAccessError as exc:
        raise _translate_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/provisionings/{provisioning_id}/retry-cleanup", status_code=status.HTTP_204_NO_CONTENT)
def retry_private_access_provisioning_cleanup(
    provisioning_id: int,
    user: User = Depends(get_current_account_user),
    db: Session = Depends(get_db),
) -> Response:
    try:
        ManagedPrivateAccessCleanupService(db).retry_provisioning_cleanup(
            user=user,
            provisioning_id=provisioning_id,
        )
    except ManagedPrivateAccessError as exc:
        raise _translate_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
