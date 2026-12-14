# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.db import User
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.routers.bucket_config_errors import run_bucket_config_action
from app.services.manager_managed_buckets import ensure_manager_bucket_removal_allowed
from app.services.access_context_contracts import ManagerActor
from app.models.bucket_purge import BucketPurgeRequest
from app.routers.bucket_purge_stream import stream_audited_resolved_bucket_purge
from app.routers.dependencies import (
    get_s3_execution_context,
    get_current_account_admin,
    require_bucket_purge_enabled,
)
from app.routers.manager.access import require_bucket_management_context
from app.services.bucket_purge_service import BucketPurgeOptions
from app.services.s3_execution_context import ResolvedS3BucketTarget, S3ExecutionContext

router = APIRouter(prefix="/manager/bucket-purge", tags=["manager-bucket-purge"])
logger = logging.getLogger(__name__)


@router.post("/stream")
def stream_manager_bucket_purge(
    payload: BucketPurgeRequest,
    request: Request,
    tool_user: User = Depends(require_bucket_purge_enabled),
    context: S3ExecutionContext = Depends(get_s3_execution_context),
    _: ManagerActor = Depends(get_current_account_admin),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    bucket_names = payload.targets
    require_bucket_management_context(context)
    run_bucket_config_action(ensure_manager_bucket_removal_allowed, db=db, context=context, bucket_names=set(bucket_names))
    options = BucketPurgeOptions(parallelism=payload.parallelism, include_versions=payload.include_versions)
    targets = [
        ResolvedS3BucketTarget.from_context(context, bucket_name)
        for bucket_name in bucket_names
    ]
    base_metadata = {
        "target_count": len(bucket_names),
        "bucket_sample": bucket_names[:20],
        "parallelism": options.parallelism,
        "include_versions": options.include_versions,
        "context_id": context.context_id,
    }
    return stream_audited_resolved_bucket_purge(
        request,
        user=tool_user,
        scope="manager",
        base_metadata=base_metadata,
        execution_context=context,
        targets=targets,
        options=options,
        logger=logger,
        failure_message="Manager bucket purge failed.",
    )
