# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Shared allocation-operation audit contract for the organization routers."""

from typing import Any

from app.db import StorageAllocationOperation
from app.models.organization import AllocationOperationOut


def allocation_operation_audit(
    outcome: StorageAllocationOperation,
) -> tuple[AllocationOperationOut, str, dict[str, Any]]:
    """Describe an allocation operation for the audit trail.

    Returns the response view, the audit action name and the shared metadata
    keys; each surface adds its own scope, actor and request fields around
    them so both routers record the same operation contract.
    """
    result = AllocationOperationOut.model_validate(outcome)
    metadata = {
        "allocation_id": outcome.allocation_id,
        "operation_id": outcome.id,
        "resource_id": result.resource_id,
        "resource_kind": result.resource_kind,
        "previous_bytes": outcome.expected_bytes,
        "target_bytes": result.target_bytes,
        "outcome": result.state,
    }
    return result, f"allocation_{result.action}", metadata