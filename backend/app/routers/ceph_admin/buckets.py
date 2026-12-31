# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import logging
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.bucket_listing import BucketListingRequest
from app.models.ceph_admin import PaginatedCephAdminBucketsResponse
from app.routers.ceph_admin import bucket_config, bucket_tools
from app.routers.ceph_admin.dependencies import get_ceph_admin_context
from app.services.ceph_admin_context import CephAdminContext
from app.routers.listing_common import stream_listing_response
from app.services.bucket_listing_shared import BucketListingFilterError
from app.services.bucket_ui_tags_service import BucketUiTagsService
from app.services.ceph_admin_bucket_listing_service import compute_ceph_admin_bucket_listing
from app.services.ceph_admin_bucket_listing_snapshot import RequiredBucketStatsUnavailableError
from app.services.listing_progress import ListingProgressSnapshot
from app.services.rgw_admin import RGWAdminError
from app.utils.http_errors import (
    raise_bad_gateway_from_runtime,
    raise_http_exception_from_exception,
)

router = APIRouter(prefix="/ceph-admin/endpoints/{endpoint_id}/buckets", tags=["ceph-admin-buckets"])
router.include_router(bucket_config.router)
router.include_router(bucket_tools.router)
logger = logging.getLogger(__name__)


@router.get("", response_model=PaginatedCephAdminBucketsResponse)
def list_buckets(
    query: Annotated[BucketListingRequest, Query()],
    ctx: CephAdminContext = Depends(get_ceph_admin_context),
    db: Session = Depends(get_db),
) -> PaginatedCephAdminBucketsResponse:
    return _compute_bucket_listing(
        query=query,
        ctx=ctx,
        db=db,
    )


@router.post("/query", response_model=PaginatedCephAdminBucketsResponse)
def query_buckets(
    payload: BucketListingRequest,
    ctx: CephAdminContext = Depends(get_ceph_admin_context),
    db: Session = Depends(get_db),
) -> PaginatedCephAdminBucketsResponse:
    return _compute_bucket_listing(
        query=payload,
        ctx=ctx,
        db=db,
    )


def _compute_bucket_listing(
    *,
    query: BucketListingRequest,
    ctx: CephAdminContext,
    db: Session | None = None,
    progress_callback: Callable[[ListingProgressSnapshot], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> PaginatedCephAdminBucketsResponse:
    try:
        actor = ctx.actor
        tag_service = BucketUiTagsService(db) if isinstance(db, Session) and actor is not None else None
        return compute_ceph_admin_bucket_listing(
            request=query,
            bucket_ui_tags_service=tag_service,
            actor_user_id=int(actor.id) if actor is not None else None,
            ctx=ctx,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
        )
    except BucketListingFilterError as exc:
        raise_http_exception_from_exception(status.HTTP_400_BAD_REQUEST, exc)
    except RequiredBucketStatsUnavailableError as exc:
        raise_http_exception_from_exception(status.HTTP_502_BAD_GATEWAY, exc)
    except RGWAdminError as exc:
        raise_bad_gateway_from_runtime(exc)


@router.post("/stream")
async def stream_buckets(
    request: Request,
    payload: BucketListingRequest,
    ctx: CephAdminContext = Depends(get_ceph_admin_context),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    # The stream carries the same structured listing body as POST /query, so
    # a search keeps one contract whether it resolves directly or streams.
    return stream_listing_response(
        request,
        compute=lambda progress_callback, cancel_check: _compute_bucket_listing(
            query=payload,
            ctx=ctx,
            db=db,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
        ),
        logger=logger,
        failure_message="Bucket streaming search failed",
    )
