# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Mapping

from app.services.rgw_admin import RGWAdminError


@dataclass(frozen=True)
class RgwQuotaUpdate:
    max_size_bytes: int | None
    max_objects: int | None
    enabled: bool


def prepare_rgw_quota_update(
    max_size_bytes: int | None,
    max_objects: int | None,
) -> RgwQuotaUpdate:
    if max_size_bytes is not None and max_size_bytes < 0:
        raise ValueError("Quota size must be non-negative")
    return RgwQuotaUpdate(
        max_size_bytes=max_size_bytes,
        max_objects=max_objects,
        enabled=max_size_bytes is not None or max_objects is not None,
    )


def prepare_rgw_quota_patch(
    previous: RgwQuotaUpdate,
    max_size_bytes: int | None,
    max_objects: int | None,
    *,
    fields: set[str],
) -> RgwQuotaUpdate:
    """Translate explicitly cleared dimensions to RGW's unlimited sentinel."""
    size_requested = "quota_max_size_bytes" in fields
    objects_requested = "quota_max_objects" in fields
    size = (-1 if max_size_bytes is None else max_size_bytes) if size_requested else None
    objects = (-1 if max_objects is None else max_objects) if objects_requested else None

    effective_size = size if size_requested else previous.max_size_bytes if previous.enabled else None
    effective_objects = objects if objects_requested else previous.max_objects if previous.enabled else None
    enabled = any(value is not None and value >= 0 for value in (effective_size, effective_objects))

    if enabled and not previous.enabled:
        # Enabling a quota must not reactivate an omitted, previously disabled limit.
        if not size_requested:
            size = -1
        if not objects_requested:
            objects = -1

    return RgwQuotaUpdate(size, objects, enabled)


def validate_rgw_quota_update_response(
    response: Mapping[str, object],
    *,
    subject: str,
    identifier: str,
) -> None:
    if response.get("not_found"):
        raise ValueError(f"RGW {subject} not found for quota update: {identifier}")
    if response.get("not_implemented"):
        raise ValueError(f"RGW {subject} quota update is not supported on this cluster.")


def execute_rgw_quota_update(
    operation: Callable[[], Mapping[str, object]],
    *,
    subject: str,
    identifier: str,
) -> None:
    try:
        response = operation()
    except RGWAdminError as exc:
        raise ValueError(f"RGW {subject} quota update failed: {exc}") from exc
    validate_rgw_quota_update_response(
        response,
        subject=subject,
        identifier=identifier,
    )
