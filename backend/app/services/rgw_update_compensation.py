# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Compensating remote mutations for RGW account and user updates."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import logging
from typing import Literal

from sqlalchemy.orm import Session

from app.core.db_transactions import rollback_safely
from app.core.domain_errors import CompensationFailureError
from app.core.sensitive_data import sanitized_error_log_detail


logger = logging.getLogger(__name__)


@contextmanager
def compensate_failed_rgw_update(
    db: Session, *, subject: Literal["account", "user"], resource_id: int,
) -> Iterator[Callable[[str, Callable[[], None]], None]]:
    """Register restoration before a remote mutation; restore in reverse order on failure.

    The scope ends at local commit, before any post-commit synchronization or
    response serialization. Even a failed remote call may have mutated RGW.
    """
    restorations: list[tuple[str, Callable[[], None]]] = []

    def register(operation: str, restore: Callable[[], None]) -> None:
        restorations.append((operation, restore))

    try:
        yield register
    except Exception as exc:
        rollback_error = rollback_safely(db)
        failed = rollback_error is not None
        if rollback_error is not None:
            logger.error(
                "Unable to roll back failed S3 %s update for %s: %s",
                subject, resource_id, sanitized_error_log_detail(rollback_error),
            )
        for operation, restore in reversed(restorations):
            try:
                restore()
            except Exception as rollback_exc:
                failed = True
                logger.error(
                    "Unable to restore RGW %s after failed S3 %s update for %s: %s",
                    operation, subject, resource_id, sanitized_error_log_detail(rollback_exc),
                )
        if failed:
            raise CompensationFailureError(
                f"Unable to update S3 {subject}. Local or RGW rollback also failed."
            ) from exc
        raise
