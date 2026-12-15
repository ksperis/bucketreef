# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.domain_errors import BucketConfigValidationError, ResourceConflictError
from app.models.bucket import (
    BucketCors,
    BucketObjectLock,
    BucketObjectLockUpdate,
    BucketPublicAccessBlock,
    BucketPublicAccessBlockUpdate,
    BucketQuotaUpdate,
    BucketWebsiteConfiguration,
    BucketVersioningUpdate,
)
from app.services import bucket_config_actions
from app.routers.bucket_config_errors import run_bucket_config_action, run_bucket_delete_action
from app.services.bucket_quota_service import BucketQuotaOperationError
from app.services.s3_client import S3OperationError
from app.services.s3_deletion import BucketNotEmptyError
from app.services.s3_execution_context import S3ExecutionContext


def _context() -> S3ExecutionContext:
    return S3ExecutionContext(
        context_id="account-a",
        context_kind="account",
        name="account-a",
        access_key=None,
        secret_key=None,
    )


def test_public_access_block_read_and_write_contracts_are_explicit() -> None:
    expected_fields = {
        "block_public_acls",
        "ignore_public_acls",
        "block_public_policy",
        "restrict_public_buckets",
    }
    assert set(BucketPublicAccessBlock.model_json_schema()["required"]) == expected_fields
    assert set(BucketPublicAccessBlockUpdate.model_json_schema()["required"]) == expected_fields

    with pytest.raises(ValidationError):
        BucketPublicAccessBlockUpdate.model_validate({"block_public_acls": True})


def test_object_lock_read_and_write_contracts_are_explicit() -> None:
    expected_fields = {"enabled", "mode", "days", "years"}
    assert set(BucketObjectLock.model_json_schema()["required"]) == expected_fields
    assert set(BucketObjectLockUpdate.model_json_schema()["required"]) == expected_fields

    with pytest.raises(ValidationError):
        BucketObjectLockUpdate.model_validate({"enabled": True})


def test_website_contract_is_explicit() -> None:
    expected_fields = {
        "index_document",
        "error_document",
        "redirect_all_requests_to",
        "routing_rules",
    }
    assert set(BucketWebsiteConfiguration.model_json_schema()["required"]) == expected_fields

    with pytest.raises(ValidationError):
        BucketWebsiteConfiguration.model_validate({"routing_rules": []})


def test_bucket_quota_write_contract_is_explicit() -> None:
    assert "enabled" in BucketQuotaUpdate.model_json_schema()["required"]

    with pytest.raises(ValidationError):
        BucketQuotaUpdate.model_validate({"max_objects": 100})
    with pytest.raises(ValidationError):
        BucketQuotaUpdate(enabled=True)
    with pytest.raises(ValidationError):
        BucketQuotaUpdate(enabled=False, max_objects=100)
    with pytest.raises(ValidationError):
        BucketQuotaUpdate(enabled=True, max_size_gb=1)

    assert BucketQuotaUpdate(enabled=False).model_dump() == {
        "enabled": False,
        "max_size_bytes": None,
        "max_objects": None,
    }


def test_get_bucket_cors_config_uses_dedicated_cors_service():
    calls: dict[str, int] = {"cors": 0}

    class FakeBucketsService:
        def get_bucket_cors(self, bucket_name, account):  # noqa: ANN001
            calls["cors"] += 1
            assert bucket_name == "demo-bucket"
            assert account.name == "account-a"
            return [{"AllowedMethods": ["GET"], "AllowedOrigins": ["*"]}]

        def get_bucket_properties(self, bucket_name, account):  # noqa: ANN001
            raise AssertionError("get_bucket_properties should not be used for CORS")

    result = bucket_config_actions.get_bucket_cors_config(
        service=FakeBucketsService(),
        context=_context(),
        bucket_name="demo-bucket",
    )

    assert result == BucketCors(rules=[{"AllowedMethods": ["GET"], "AllowedOrigins": ["*"]}])
    assert calls == {"cors": 1}


def test_update_bucket_versioning_config_returns_domain_result_and_metadata():
    calls: list[tuple[str, bool]] = []

    class FakeConfigurationService:
        def set_versioning(self, bucket_name, account, enabled):  # noqa: ANN001
            assert account.name == "account-a"
            calls.append((bucket_name, enabled))

    result, metadata = bucket_config_actions.update_bucket_versioning_config(
        service=FakeConfigurationService(),
        context=_context(),
        bucket_name="demo-bucket",
        payload=BucketVersioningUpdate(enabled=True),
    )

    assert result is None
    assert metadata == {"enabled": True}
    assert calls == [("demo-bucket", True)]


def test_bucket_config_action_maps_domain_validation_error_to_bad_request():
    def reject() -> None:
        raise BucketConfigValidationError("invalid configuration")

    with pytest.raises(HTTPException) as exc_info:
        run_bucket_config_action(reject)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "invalid configuration"


def test_bucket_config_action_sanitizes_domain_conflict_detail():
    def reject() -> None:
        raise ResourceConflictError("resource is busy token=example-value")

    with pytest.raises(HTTPException) as exc_info:
        run_bucket_config_action(reject)

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "resource is busy token=<redacted>"


@pytest.mark.parametrize(
    "error",
    [
        S3OperationError("provider unavailable"),
        BucketQuotaOperationError("provider unavailable"),
    ],
)
def test_bucket_config_action_maps_expected_operation_error_to_bad_gateway(error):
    def fail() -> None:
        raise error

    with pytest.raises(HTTPException) as exc_info:
        run_bucket_config_action(fail)

    assert exc_info.value.status_code == 502
    assert exc_info.value.detail == "provider unavailable"


def test_bucket_config_action_propagates_unexpected_runtime_error():
    def fail() -> None:
        raise RuntimeError("unexpected config regression")

    with pytest.raises(RuntimeError, match="unexpected config regression"):
        run_bucket_config_action(fail)


def test_bucket_delete_action_preserves_structured_not_empty_contract():
    def reject(*, bucket_name: str) -> None:
        raise BucketNotEmptyError(f"Bucket '{bucket_name}' is not empty.")

    with pytest.raises(HTTPException) as exc_info:
        run_bucket_delete_action(reject, bucket_name="demo-bucket")

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == {
        "code": "bucket_not_empty",
        "message": "Bucket 'demo-bucket' is not empty. Empty it before deleting.",
    }


def test_bucket_delete_action_maps_expected_s3_error_to_bad_gateway():
    def fail(*, bucket_name: str) -> None:
        raise S3OperationError(f"Unable to delete bucket '{bucket_name}'")

    with pytest.raises(HTTPException) as exc_info:
        run_bucket_delete_action(fail, bucket_name="demo-bucket")

    assert exc_info.value.status_code == 502
    assert exc_info.value.detail == "Unable to delete bucket 'demo-bucket'"


def test_bucket_delete_action_propagates_unexpected_runtime_error():
    def fail(*, bucket_name: str) -> None:
        raise RuntimeError(f"unexpected deletion regression for {bucket_name}")

    with pytest.raises(RuntimeError, match="unexpected deletion regression"):
        run_bucket_delete_action(fail, bucket_name="demo-bucket")
