# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from collections.abc import Callable
from typing import Any

from botocore.exceptions import ClientError

from app.services.rgw_iam_errors import RGWIAMPaginationError


IAMPageMatcher = Callable[[dict, str], bool]
IAMInitialErrorHandler = Callable[[ClientError], None]


def _request_page(
    client: Any,
    operation_name: str,
    request: dict,
    on_initial_error: IAMInitialErrorHandler | None,
) -> dict:
    try:
        return getattr(client, operation_name)(**request)
    except ClientError as exc:
        if on_initial_error is not None and "Marker" not in request:
            on_initial_error(exc)
        raise


def list_iam_all(
    client: Any,
    operation_name: str,
    result_key: str,
    *,
    on_initial_error: IAMInitialErrorHandler | None = None,
    **kwargs,
) -> list[Any]:
    items: list[Any] = []
    marker: str | None = None
    seen_markers: set[str] = set()
    while True:
        request = dict(kwargs)
        if marker is not None:
            request["Marker"] = marker
        response = _request_page(client, operation_name, request, on_initial_error)
        items.extend(response.get(result_key, []) or [])
        if not response.get("IsTruncated"):
            return items
        next_marker = response.get("Marker")
        if not isinstance(next_marker, str) or not next_marker or next_marker in seen_markers:
            raise RGWIAMPaginationError(
                f"IAM pagination for {operation_name} returned IsTruncated without a usable Marker"
            )
        seen_markers.add(next_marker)
        marker = next_marker


def list_iam_page(
    client: Any,
    operation_name: str,
    result_key: str,
    *,
    marker: str | None = None,
    max_items: int = 25,
    search: str | None = None,
    matcher: IAMPageMatcher | None = None,
    max_requests: int = 20,
    on_initial_error: IAMInitialErrorHandler | None = None,
    **kwargs,
) -> tuple[list[Any], str | None]:
    """Return a bounded IAM page without materializing the full RGW catalog."""
    items: list[Any] = []
    current_marker = marker
    needle = (search or "").strip().lower()
    request_count = 0
    seen_markers: set[str] = set()
    while len(items) < max_items and request_count < max_requests:
        request = dict(kwargs)
        request["MaxItems"] = max(1, max_items - len(items))
        if current_marker:
            request["Marker"] = current_marker
        response = _request_page(client, operation_name, request, on_initial_error if marker is None else None)
        request_count += 1
        page_items = response.get(result_key, []) or []
        if needle and matcher is not None:
            page_items = [item for item in page_items if matcher(item, needle)]
        items.extend(page_items)
        if not response.get("IsTruncated"):
            return items[:max_items], None
        next_marker = response.get("Marker")
        if not isinstance(next_marker, str) or not next_marker or next_marker in seen_markers:
            raise RGWIAMPaginationError(
                f"IAM pagination for {operation_name} returned IsTruncated without a usable Marker"
            )
        seen_markers.add(next_marker)
        current_marker = next_marker
    return items[:max_items], current_marker


def iam_matches_fields(data: dict, needle: str, *fields: str) -> bool:
    return any(needle in str(data.get(field) or "").lower() for field in fields)
