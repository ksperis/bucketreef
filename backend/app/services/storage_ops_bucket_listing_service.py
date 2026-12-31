# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Callable

from app.models.bucket_listing import BucketListingRequest
from app.models.storage_ops import (
    PaginatedStorageOpsBucketsResponse,
    StorageOpsBucketSummary,
    StorageOpsListingCoverage,
)
from app.services.bucket_ui_tags_service import (
    BucketUiTagsService,
    matches_bucket_ui_tag_filter,
)
from app.services.rgw_bucket_target import RgwBucketTarget
from app.services.buckets_service import BucketsService
from app.services.listing_progress import (
    ListingProgressEmitter,
    ListingProgressSnapshot,
    interpolate_progress_percent,
)
from app.services.s3_execution_context import S3ExecutionContext
from app.services.sequence_pagination import paginate_sequence
from app.services.storage_ops_bucket_filtering import sort_storage_ops_buckets
from app.services.storage_ops_bucket_listing_request import (
    StorageOpsBucketListingRequest,
    prepare_storage_ops_bucket_listing_request,
)
from app.services.storage_ops_context_bucket_listing import (
    StorageOpsContextListingResult,
    enrich_storage_ops_page_owner_metadata,
    list_storage_ops_context_buckets,
)
from app.services.storage_ops_context_resolution import (
    StorageOpsContextRef,
    StorageOpsResolvedContext,
    filter_storage_ops_context_refs_by_advanced_filter,
    resolve_storage_ops_contexts,
)
from app.utils.cancellation import invoke_cancel_check
from app.utils.tagging import TAG_DOMAIN_BUCKET_UI_STORAGE_OPS


STORAGE_OPS_CONTEXT_LISTING_MAX_WORKERS = 6

_CONTEXT_LISTING_CANCEL_POLL_SECONDS = 0.2

_PARTIAL_BUCKET_STATS_WARNING = (
    "Bucket usage metrics are unavailable for some authorized contexts; "
    "affected rows show no usage or quota values."
)


class _StorageOpsBucketListingPipeline:
    def __init__(
        self,
        *,
        load_context_refs: Callable[[], list[StorageOpsContextRef]],
        resolve_context: Callable[[StorageOpsContextRef], S3ExecutionContext | None],
        service: BucketsService,
        request: BucketListingRequest,
        bucket_ui_tags_service: BucketUiTagsService | None,
        actor_user_id: int | None,
        progress_callback: Callable[[ListingProgressSnapshot], None] | None,
        cancel_check: Callable[[], None] | None,
    ) -> None:
        self.load_context_refs = load_context_refs
        self.resolve_context = resolve_context
        self.service = service
        self.request = request
        self.ui_tag_ids = tuple(
            dict.fromkeys(int(item) for item in request.ui_tag_ids if int(item) > 0)
        )
        self.ui_tag_match = request.ui_tag_match
        self.bucket_ui_tags_service = bucket_ui_tags_service
        self.actor_user_id = actor_user_id
        self.progress = ListingProgressEmitter(progress_callback)
        self.cancel_check = cancel_check

    def run(self) -> PaginatedStorageOpsBucketsResponse:
        self.progress.emit(
            percent=5,
            stage="prepare",
            processed=0,
            total=0,
            message="Preparing Storage Ops search",
            force=True,
        )
        invoke_cancel_check(self.cancel_check)
        query = prepare_storage_ops_bucket_listing_request(
            filter=self.request.filter,
            advanced_filter=self.request.advanced_filter,
            include=self.request.include,
            with_stats=self.request.with_stats,
            sort_by=self.request.sort_by,
        )
        contexts, attempted_contexts = self._resolve_contexts(query)
        listing_results = self._list_contexts(contexts, query)
        listed_results = [
            result for result in listing_results if result.status == "ok"
        ]
        failed_contexts = len(listing_results) - len(listed_results)
        unresolved_contexts = max(attempted_contexts - len(contexts), 0)
        contexts_without_stats = (
            sum(1 for result in listed_results if not result.stats_available)
            if query.needs_stats
            else 0
        )
        coverage = StorageOpsListingCoverage(
            contexts_total=attempted_contexts,
            contexts_listed=len(listed_results),
            contexts_failed=failed_contexts,
            contexts_unresolved=unresolved_contexts,
            contexts_without_stats=contexts_without_stats,
            complete=failed_contexts == 0 and unresolved_contexts == 0,
        )
        results = [
            bucket
            for result in listed_results
            for bucket in result.buckets
        ]
        results = self._apply_ui_tags(results)
        page_items, total, has_next = self._paginate(results)
        page_items = self._enrich_page(page_items, contexts, query)
        invoke_cancel_check(self.cancel_check)
        self.progress.emit(
            percent=100,
            stage="finalize",
            processed=total,
            total=total,
            message=(
                "Search completed"
                if coverage.complete
                else "Search completed with partial coverage"
            ),
            force=True,
        )
        degraded_stats = contexts_without_stats > 0
        return PaginatedStorageOpsBucketsResponse(
            items=page_items,
            total=total,
            page=self.request.page,
            page_size=self.request.page_size,
            has_next=has_next,
            stats_available=not degraded_stats,
            stats_warning=_PARTIAL_BUCKET_STATS_WARNING if degraded_stats else None,
            coverage=coverage,
        )

    def _apply_ui_tags(
        self,
        results: list[StorageOpsBucketSummary],
    ) -> list[StorageOpsBucketSummary]:
        if self.bucket_ui_tags_service is None or self.actor_user_id is None:
            return results
        targets = [self._physical_target(bucket) for bucket in results]
        physical_targets = [target for target in targets if target is not None]
        tags_by_target = {}
        if physical_targets:
            tags_by_target = self.bucket_ui_tags_service.get_tags_for_targets(
                domain_kind=TAG_DOMAIN_BUCKET_UI_STORAGE_OPS,
                actor_user_id=self.actor_user_id,
                targets=physical_targets,
            )
        requested = set(self.ui_tag_ids)
        matched: list[StorageOpsBucketSummary] = []
        for bucket, target in zip(results, targets):
            bucket.ui_tags = list(tags_by_target.get(target, [])) if target is not None else []
            if matches_bucket_ui_tag_filter(
                bucket.ui_tags,
                requested,
                self.ui_tag_match,
            ):
                matched.append(bucket)
        return matched

    @staticmethod
    def _physical_target(
        bucket: StorageOpsBucketSummary,
    ) -> RgwBucketTarget | None:
        endpoint_id = int(bucket.endpoint_id or 0)
        if endpoint_id <= 0:
            return None
        return RgwBucketTarget.create(
            endpoint_id,
            bucket.tenant,
            bucket.bucket_name or bucket.name,
        )

    def _resolve_contexts(
        self,
        query: StorageOpsBucketListingRequest,
    ) -> tuple[list[StorageOpsResolvedContext], int]:
        refs = self.load_context_refs()
        self.progress.emit(
            percent=10,
            stage="collect_contexts",
            processed=len(refs),
            total=len(refs),
            message="Collecting Storage Ops contexts",
            force=True,
        )
        invoke_cancel_check(self.cancel_check)
        refs = filter_storage_ops_context_refs_by_advanced_filter(
            refs,
            query.parsed_filter,
        )
        self.progress.emit(
            percent=15,
            stage="filter_contexts",
            processed=len(refs),
            total=len(refs),
            message="Filtering Storage Ops contexts",
            force=True,
        )
        contexts = resolve_storage_ops_contexts(
            refs=refs,
            resolve_context=self.resolve_context,
            progress=self.progress,
            cancel_check=self.cancel_check,
        )
        self.progress.emit(
            percent=25,
            stage="resolve_contexts",
            processed=len(contexts),
            total=len(refs),
            message="Storage Ops contexts resolved",
            force=True,
        )
        invoke_cancel_check(self.cancel_check)
        return contexts, len(refs)

    def _list_contexts(
        self,
        contexts: list[StorageOpsResolvedContext],
        query: StorageOpsBucketListingRequest,
    ) -> list[StorageOpsContextListingResult]:
        total = len(contexts)
        self.progress.emit(
            percent=30 if total else 75,
            stage="context_listing",
            processed=0,
            total=total,
            message="Loading context bucket listings",
            force=True,
        )
        if total <= 1:
            return self._list_contexts_serially(contexts, query)
        return self._list_contexts_concurrently(contexts, query)

    def _list_context_buckets(
        self,
        context: StorageOpsResolvedContext,
        query: StorageOpsBucketListingRequest,
    ) -> StorageOpsContextListingResult:
        return list_storage_ops_context_buckets(
            context=context,
            service=self.service,
            query=query,
            cancel_check=self.cancel_check,
            force_refresh=self.request.force_refresh,
        )

    def _list_contexts_serially(
        self,
        contexts: list[StorageOpsResolvedContext],
        query: StorageOpsBucketListingRequest,
    ) -> list[StorageOpsContextListingResult]:
        results: list[StorageOpsContextListingResult] = []
        total = len(contexts)
        for index, context in enumerate(contexts, start=1):
            invoke_cancel_check(self.cancel_check)
            results.append(self._list_context_buckets(context, query))
            self._emit_context_listing_progress(index, total)
            invoke_cancel_check(self.cancel_check)
        return results

    def _list_contexts_concurrently(
        self,
        contexts: list[StorageOpsResolvedContext],
        query: StorageOpsBucketListingRequest,
    ) -> list[StorageOpsContextListingResult]:
        results: list[StorageOpsContextListingResult] = []
        total = len(contexts)
        max_workers = min(STORAGE_OPS_CONTEXT_LISTING_MAX_WORKERS, total)
        executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="storage-ops-list",
        )
        try:
            pending = {
                executor.submit(self._list_context_buckets, context, query)
                for context in contexts
            }
            processed = 0
            while pending:
                invoke_cancel_check(self.cancel_check)
                done, _ = wait(
                    pending,
                    timeout=_CONTEXT_LISTING_CANCEL_POLL_SECONDS,
                    return_when=FIRST_COMPLETED,
                )
                for future in done:
                    pending.discard(future)
                    results.append(future.result())
                    processed += 1
                    self._emit_context_listing_progress(processed, total)
        finally:
            # A closed stream must not start the queued contexts; a listing
            # already in flight finishes and releases its own resources.
            executor.shutdown(wait=False, cancel_futures=True)
        return results

    def _emit_context_listing_progress(self, processed: int, total: int) -> None:
        self.progress.emit(
            percent=interpolate_progress_percent(
                30,
                75,
                processed=processed,
                total=total,
            ),
            stage="context_listing",
            processed=processed,
            total=total,
            message="Loading context bucket listings",
        )

    def _paginate(
        self,
        results: list[StorageOpsBucketSummary],
    ) -> tuple[list[StorageOpsBucketSummary], int, bool]:
        self.progress.emit(
            percent=85,
            stage="sort_paginate",
            processed=len(results),
            total=len(results),
            message="Sorting and paginating bucket results",
            force=True,
        )
        invoke_cancel_check(self.cancel_check)
        sorted_items = sort_storage_ops_buckets(
            results,
            sort_by=self.request.sort_by,
            sort_dir=self.request.sort_dir,
        )
        return paginate_sequence(
            sorted_items,
            page=self.request.page,
            page_size=self.request.page_size,
        )

    def _enrich_page(
        self,
        page_items: list[StorageOpsBucketSummary],
        contexts: list[StorageOpsResolvedContext],
        query: StorageOpsBucketListingRequest,
    ) -> list[StorageOpsBucketSummary]:
        requirements = query.requested_owner_metadata
        if not page_items or not requirements.required:
            return page_items
        self.progress.emit(
            percent=92,
            stage="page_enrichment",
            processed=0,
            total=len(page_items),
            message="Loading page owner metadata",
            force=True,
        )
        return enrich_storage_ops_page_owner_metadata(
            page_items=page_items,
            resolved_contexts_by_id={
                context.ref.context_id: context for context in contexts
            },
            include_name=requirements.name,
            include_suspended=requirements.suspended,
            include_quota=requirements.quota,
            progress=self.progress,
            cancel_check=self.cancel_check,
        )


def compute_storage_ops_bucket_listing(
    *,
    load_context_refs: Callable[[], list[StorageOpsContextRef]],
    resolve_context: Callable[[StorageOpsContextRef], S3ExecutionContext | None],
    service: BucketsService,
    request: BucketListingRequest,
    bucket_ui_tags_service: BucketUiTagsService | None = None,
    actor_user_id: int | None = None,
    progress_callback: Callable[[ListingProgressSnapshot], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> PaginatedStorageOpsBucketsResponse:
    return _StorageOpsBucketListingPipeline(
        load_context_refs=load_context_refs,
        resolve_context=resolve_context,
        service=service,
        request=request,
        bucket_ui_tags_service=bucket_ui_tags_service,
        actor_user_id=actor_user_id,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    ).run()
