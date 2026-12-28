# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from collections.abc import Iterator

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.routers.ceph_admin.dependencies import get_ceph_admin_context
from app.services.ceph_admin_context import CephAdminContext
from app.services.storage_allocation_guards import (
    AllocatedResourceMutationError, hold_rgw_identity_mutation, require_unallocated_rgw_identity,
)
from app.services.storage_allocation_ledger import ResourceKind
from app.utils.http_errors import raise_bad_request_from_value_error, raise_http_exception_from_exception


def require_unallocated_ceph_target(
    request: Request,
    db: Session = Depends(get_db),
    _: CephAdminContext = Depends(get_ceph_admin_context),
) -> Iterator[None]:
    if "account_id" in request.path_params:
        kind, identifier, tenant = "account", request.path_params["account_id"], None
    else:
        kind, identifier, tenant = (
            "s3_user", request.path_params.get("uid", request.path_params.get("user_id")),
            request.query_params.get("tenant"),
        )
        if identifier is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "RGW identity is required.")
    try:
        with hold_rgw_identity_mutation(db, kind, identifier, tenant, legacy=True):
            require_unallocated_ceph_identity(db, kind, identifier, tenant)
            yield
    except AllocatedResourceMutationError as exc:
        raise_http_exception_from_exception(status.HTTP_409_CONFLICT, exc)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)


def require_unallocated_ceph_identity(
    db: Session, kind: ResourceKind, identifier: str, tenant: str | None = None,
) -> None:
    try:
        require_unallocated_rgw_identity(db, kind, identifier, tenant)
    except AllocatedResourceMutationError as exc:
        raise_http_exception_from_exception(status.HTTP_409_CONFLICT, exc)
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)
