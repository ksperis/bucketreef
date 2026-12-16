# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations
from typing import NoReturn

from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    ConnectionClosedError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from fastapi import HTTPException, status
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import Timeout as RequestsTimeout

from app.core.domain_errors import CompensationFailureError, ResourceConflictError, ResourceNotFoundError
from app.core.sensitive_data import sanitize_error_detail
from app.utils.exception_chain import iter_exception_chain
from app.utils.s3_errors import matches_s3_error


_CONFLICT_ERROR_CODES = frozenset({"preconditionfailed", "conditionalrequestconflict"})
_FORBIDDEN_ERROR_CODES = frozenset(
    {"accessdenied", "invalidaccesskeyid", "signaturedoesnotmatch"}
)
_NOT_IMPLEMENTED_ERROR_CODES = frozenset({"notimplemented", "xnotimplemented"})


def _client_error_status_code(exc: ClientError) -> int | None:
    if matches_s3_error(
        exc,
        codes=_NOT_IMPLEMENTED_ERROR_CODES,
        status_codes={501},
    ):
        return status.HTTP_501_NOT_IMPLEMENTED
    if matches_s3_error(
        exc,
        codes=_CONFLICT_ERROR_CODES,
        status_codes={409, 412},
    ):
        return status.HTTP_409_CONFLICT
    if matches_s3_error(
        exc,
        codes=_FORBIDDEN_ERROR_CODES,
        status_codes={401, 403},
    ):
        return status.HTTP_403_FORBIDDEN
    return None


def _exception_status_code(exc: Exception) -> int | None:
    upstream_status = getattr(exc, "status_code", None)
    if upstream_status == 501:
        return status.HTTP_501_NOT_IMPLEMENTED
    if upstream_status in {409, 412}:
        return status.HTTP_409_CONFLICT
    if upstream_status in {401, 403}:
        return status.HTTP_403_FORBIDDEN
    if upstream_status in {408, 504}:
        return status.HTTP_504_GATEWAY_TIMEOUT
    if upstream_status == 503:
        return status.HTTP_503_SERVICE_UNAVAILABLE
    return None


def _structured_upstream_status_code(exc: Exception) -> int | None:
    for current in iter_exception_chain(exc):
        if isinstance(current, (ConnectTimeoutError, ReadTimeoutError, RequestsTimeout, TimeoutError)):
            return status.HTTP_504_GATEWAY_TIMEOUT
        if isinstance(current, (EndpointConnectionError, ConnectionClosedError, RequestsConnectionError)):
            return status.HTTP_503_SERVICE_UNAVAILABLE
        if isinstance(current, ClientError):
            client_status = _client_error_status_code(current)
            if client_status is not None:
                return client_status
        exception_status = _exception_status_code(current)
        if exception_status is not None:
            return exception_status
    return None


def raise_bad_gateway_from_runtime(exc: RuntimeError) -> NoReturn:
    status_code = _upstream_status_code(exc)
    if status_code == status.HTTP_501_NOT_IMPLEMENTED:
        raise HTTPException(
            status_code=status_code,
            detail={
                "code": "feature_not_implemented",
                "message": sanitize_error_detail(str(exc)),
            },
        ) from exc
    raise_http_exception_from_exception(status_code, exc)


def is_upstream_timeout(exc: Exception) -> bool:
    return _structured_upstream_status_code(exc) == status.HTTP_504_GATEWAY_TIMEOUT


def _upstream_status_code(exc: Exception) -> int:
    # A failed compensation is a workflow failure regardless of the initial
    # provider rejection; the remote state may still contain partial changes.
    if any(isinstance(current, CompensationFailureError) for current in iter_exception_chain(exc)):
        return status.HTTP_502_BAD_GATEWAY
    structured_status = _structured_upstream_status_code(exc)
    if structured_status is not None:
        return structured_status
    return status.HTTP_502_BAD_GATEWAY


def raise_bad_request_from_value_error(exc: ValueError) -> NoReturn:
    raise_http_exception_from_exception(status.HTTP_400_BAD_REQUEST, exc)


def raise_http_error_from_value_error(exc: ValueError) -> NoReturn:
    if isinstance(exc, ResourceNotFoundError):
        status_code = status.HTTP_404_NOT_FOUND
    elif isinstance(exc, ResourceConflictError):
        status_code = status.HTTP_409_CONFLICT
    else:
        status_code = status.HTTP_400_BAD_REQUEST
    raise_http_exception_from_exception(status_code, exc)


def http_exception_from_exception(
    status_code: int,
    exc: Exception,
    *,
    detail_prefix: str = "",
) -> HTTPException:
    detail = sanitize_error_detail(str(exc))
    return HTTPException(
        status_code=status_code,
        detail=f"{detail_prefix}{detail}",
    )


def raise_http_exception_from_exception(
    status_code: int,
    exc: Exception,
    *,
    detail_prefix: str = "",
) -> NoReturn:
    raise http_exception_from_exception(
        status_code,
        exc,
        detail_prefix=detail_prefix,
    ) from exc
