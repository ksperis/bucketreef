# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import asyncio

import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import Timeout as RequestsTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

from app import main
from app.core.domain_errors import CompensationFailureError, ResourceConflictError, ResourceNotFoundError
from app.core.sensitive_data import sanitize_error_detail
from app.utils.http_errors import (
    http_exception_from_exception,
    is_upstream_timeout,
    raise_bad_gateway_from_runtime,
    raise_http_error_from_value_error,
    raise_bad_request_from_value_error,
    raise_http_exception_from_exception,
)


class _StatusError(RuntimeError):
    def __init__(self, status_code: int):
        super().__init__(f"upstream status {status_code}")
        self.status_code = status_code


def _request(path: str = "/api/browser/buckets/demo") -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("utf-8"),
            "query_string": b"",
            "headers": [],
            "server": ("testserver", 80),
            "client": ("testclient", 12345),
        }
    )


def test_raise_bad_gateway_from_runtime_does_not_infer_timeout_from_message():
    try:
        raise_bad_gateway_from_runtime(RuntimeError("backend timeout"))
    except HTTPException as exc:
        assert exc.status_code == 502
        assert exc.detail == "backend timeout"
    else:
        raise AssertionError("Expected HTTPException")


@pytest.mark.parametrize(
    ("cause", "expected_status"),
    [
        (RequestsTimeout("slow upstream"), 504),
        (RequestsConnectionError("socket unavailable"), 503),
        (
            ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "GetObject",
            ),
            403,
        ),
        (
            ClientError(
                {
                    "Error": {"Code": "PreconditionFailed", "Message": "conflict"},
                    "ResponseMetadata": {"HTTPStatusCode": 412},
                },
                "PutObject",
            ),
            409,
        ),
        (
            ClientError(
                {
                    "Error": {"Code": "XNotImplemented", "Message": "unsupported"},
                    "ResponseMetadata": {"HTTPStatusCode": 405},
                },
                "GetBucketLogging",
            ),
            501,
        ),
        (
            ClientError(
                {
                    "Error": {"Code": "InternalError", "Message": "unsupported"},
                    "ResponseMetadata": {"HTTPStatusCode": 501},
                },
                "GetBucketNotificationConfiguration",
            ),
            501,
        ),
        (_StatusError(503), 503),
        (_StatusError(504), 504),
        (_StatusError(501), 501),
    ],
)
def test_raise_bad_gateway_from_runtime_uses_structured_causes(cause, expected_status):
    wrapped = RuntimeError("upstream request failed")
    wrapped.__cause__ = cause

    with pytest.raises(HTTPException) as raised:
        raise_bad_gateway_from_runtime(wrapped)

    assert raised.value.status_code == expected_status
    if expected_status == 501:
        assert raised.value.detail == {
            "code": "feature_not_implemented",
            "message": "upstream request failed",
        }
    else:
        assert raised.value.detail == "upstream request failed"


@pytest.mark.parametrize("cause", [RequestsTimeout("timeout"), _StatusError(403), _StatusError(409), _StatusError(501)])
def test_raise_bad_gateway_from_runtime_prioritizes_failed_compensation(cause):
    compensation = CompensationFailureError("remote cleanup failed")
    compensation.__cause__ = cause
    wrapped = RuntimeError("workflow failed; remote cleanup failed")
    wrapped.__cause__ = compensation

    with pytest.raises(HTTPException) as raised:
        raise_bad_gateway_from_runtime(wrapped)

    assert raised.value.status_code == 502
    assert raised.value.detail == "workflow failed; remote cleanup failed"


def test_raise_bad_gateway_from_runtime_does_not_treat_generic_405_as_unsupported():
    wrapped = RuntimeError("upstream request failed")
    wrapped.__cause__ = ClientError(
        {
            "Error": {"Code": "MethodNotAllowed", "Message": "method not allowed"},
            "ResponseMetadata": {"HTTPStatusCode": 405},
        },
        "GetBucketLogging",
    )

    with pytest.raises(HTTPException) as raised:
        raise_bad_gateway_from_runtime(wrapped)

    assert raised.value.status_code == 502
    assert raised.value.detail == "upstream request failed"


def test_raise_bad_gateway_from_runtime_does_not_infer_access_denied_from_message():
    with pytest.raises(HTTPException) as raised:
        raise_bad_gateway_from_runtime(RuntimeError("AccessDenied 403"))

    assert raised.value.status_code == 502
    assert raised.value.detail == "AccessDenied 403"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RequestsTimeout("request timed out"), True),
        (RequestsConnectionError("socket unavailable"), False),
        (RequestsConnectionError("connection timeout"), False),
        (RuntimeError("read timeout"), False),
    ],
)
def test_is_upstream_timeout_uses_structured_exception_types(error, expected):
    assert is_upstream_timeout(error) is expected


def test_raise_bad_request_from_value_error_redacts_sensitive_user_input():
    try:
        raise_bad_request_from_value_error(ValueError("invalid callback secret_access_key=abc123"))
    except HTTPException as exc:
        assert exc.status_code == 400
        assert exc.detail == "invalid callback secret_access_key=<redacted>"
    else:
        raise AssertionError("Expected HTTPException")


def test_raise_http_error_from_value_error_maps_domain_absence_to_not_found():
    try:
        raise_http_error_from_value_error(ResourceNotFoundError("missing resource"))
    except HTTPException as exc:
        assert exc.status_code == 404
        assert exc.detail == "missing resource"
    else:
        raise AssertionError("Expected HTTPException")


def test_raise_http_error_from_value_error_keeps_other_value_errors_as_bad_request():
    try:
        raise_http_error_from_value_error(ValueError("invalid request"))
    except HTTPException as exc:
        assert exc.status_code == 400
        assert exc.detail == "invalid request"
    else:
        raise AssertionError("Expected HTTPException")


def test_raise_http_error_from_value_error_maps_domain_conflict_to_conflict():
    try:
        raise_http_error_from_value_error(ResourceConflictError("resource is busy"))
    except HTTPException as exc:
        assert exc.status_code == 409
        assert exc.detail == "resource is busy"
    else:
        raise AssertionError("Expected HTTPException")


def test_raise_http_exception_from_exception_preserves_status_and_redacts_detail():
    try:
        raise_http_exception_from_exception(404, RuntimeError("missing token=leaked"))
    except HTTPException as exc:
        assert exc.status_code == 404
        assert exc.detail == "missing token=<redacted>"
    else:
        raise AssertionError("Expected HTTPException")


def test_raise_http_exception_from_exception_supports_safe_context_prefix():
    try:
        raise_http_exception_from_exception(
            502,
            RuntimeError("request failed token=leaked"),
            detail_prefix="Unable to fetch buckets: ",
        )
    except HTTPException as exc:
        assert exc.status_code == 502
        assert exc.detail == "Unable to fetch buckets: request failed token=<redacted>"
    else:
        raise AssertionError("Expected HTTPException")


def test_http_exception_from_exception_builds_sanitized_exception_without_raising():
    exc = http_exception_from_exception(409, RuntimeError("busy token=leaked"))

    assert exc.status_code == 409
    assert exc.detail == "busy token=<redacted>"


def test_sanitize_error_detail_redacts_presigned_urls_and_credentials():
    detail = sanitize_error_detail(
        "S3 request failed for https://rgw.internal/demo/key?"
        "X-Amz-Credential=AKIA1234567890ABCDEF/20260619/us-east-1/s3/aws4_request&"
        "X-Amz-Signature=deadbeef&X-Amz-Security-Token=session-token "
        "secret_access_key=wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY "
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz"
    )

    assert detail == (
        "S3 request failed for <redacted-url> "
        "secret_access_key=<redacted> "
        "Authorization: <redacted>"
    )
    assert "rgw.internal" not in detail
    assert "AKIA1234567890ABCDEF" not in detail
    assert "deadbeef" not in detail
    assert "session-token" not in detail
    assert "wJalrXUtnFEMI" not in detail
    assert "abcdefghijklmnopqrstuvwxyz" not in detail


def test_sanitize_error_detail_redacts_nested_sensitive_values():
    detail = sanitize_error_detail(
        {
            "message": "Unable to fetch bucket demo-bucket",
            "access_key_id": "AKIA1234567890ABCDEF",
            "metadata": {"token": "secret-token", "error": "AccessDenied"},
        }
    )

    assert detail == {
        "message": "Unable to fetch bucket demo-bucket",
        "access_key_id": "<redacted>",
        "metadata": {"token": "<redacted>", "error": "AccessDenied"},
    }


def test_log_http_exceptions_sanitizes_5xx_response_detail():
    exc = StarletteHTTPException(
        status_code=502,
        detail=(
            "Unable to fetch https://rgw.internal/bucket/key?"
            "X-Amz-Signature=deadbeef token=leaked"
        ),
    )

    response = asyncio.run(main.log_http_exceptions(_request(), exc))

    assert response.status_code == 502
    body = response.body.decode("utf-8")
    assert "<redacted-url>" in body
    assert "token=<redacted>" in body
    assert "rgw.internal" not in body
    assert "deadbeef" not in body
    assert "token=leaked" not in body
