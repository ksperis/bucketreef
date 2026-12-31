# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.operation import OperationSkippedResponse
from app.models.retention import HistoryRetentionPurgeResponse
from app.routers.dependencies import require_internal_cron_token
from app.routers.internal.operation_common import run_internal_leased_operation
from app.services.data_retention_service import DataRetentionService
from app.services.operation_lease_service import (
    HISTORY_RETENTION_PURGE_OPERATION,
    default_operation_lease_ttl_seconds,
)


router = APIRouter(
    prefix="/internal/history",
    tags=["internal-history-retention"],
)


@router.post(
    "/purge",
    response_model=HistoryRetentionPurgeResponse | OperationSkippedResponse,
)
def purge_history(
    _: None = Depends(require_internal_cron_token),
    db: Session = Depends(get_db),
) -> HistoryRetentionPurgeResponse | OperationSkippedResponse:
    return run_internal_leased_operation(
        db,
        HISTORY_RETENTION_PURGE_OPERATION,
        ttl_seconds=default_operation_lease_ttl_seconds(),
        work=lambda: _purge_history(db),
    )


def _purge_history(db: Session) -> HistoryRetentionPurgeResponse:
    result = DataRetentionService(db).purge_expired_history()
    return HistoryRetentionPurgeResponse(
        status="completed",
        quota_history=result["quota_history"],
        cost_history=result["cost_history"],
    )
