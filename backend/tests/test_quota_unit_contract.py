# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest
from pydantic import ValidationError

from app.models.bucket import BucketQuotaUpdate
from app.models.portal_requests import PortalAccountQuotaChangeRequestCreate
from app.models.s3_account import S3AccountCreate, S3AccountUpdate
from app.models.s3_user import S3UserCreate, S3UserUpdate


VALID_QUOTA_UNITS = ("MiB", "GiB", "TiB")


@pytest.mark.parametrize("unit", VALID_QUOTA_UNITS)
def test_portal_quota_request_accepts_canonical_size_units(unit: str) -> None:
    PortalAccountQuotaChangeRequestCreate(
        request_type="account_quota_change",
        direction="increase",
        target_quota_bytes=1,
        target_quota_unit=unit,
    )


@pytest.mark.parametrize("unit", ("B", "GB", "gib"))
def test_portal_quota_request_rejects_noncanonical_size_units(unit: str) -> None:
    with pytest.raises(ValidationError):
        PortalAccountQuotaChangeRequestCreate(
            request_type="account_quota_change",
            direction="increase",
            target_quota_bytes=1,
            target_quota_unit=unit,
        )


@pytest.mark.parametrize("value", [None, 0, -1, 0.5, "1024", True])
def test_portal_quota_request_rejects_non_positive_integer_bytes(value):
    with pytest.raises(ValidationError):
        PortalAccountQuotaChangeRequestCreate(
            request_type="account_quota_change",
            direction="increase",
            target_quota_bytes=value,
            target_quota_unit="GiB",
        )


def test_portal_quota_request_rejects_legacy_value():
    with pytest.raises(ValidationError):
        PortalAccountQuotaChangeRequestCreate(
            request_type="account_quota_change",
            direction="increase",
            target_quota_value=1,
            target_quota_unit="GiB",
        )


@pytest.mark.parametrize("value", [None, 0, 1024**4 + 1024])
def test_bucket_quota_accepts_exact_bytes(value):
    assert BucketQuotaUpdate(enabled=True, max_size_bytes=value, max_objects=1).max_size_bytes == value


@pytest.mark.parametrize("value", [-1, 0.5, "1024", True])
def test_bucket_quota_rejects_non_integer_or_negative_bytes(value):
    with pytest.raises(ValidationError):
        BucketQuotaUpdate(enabled=True, max_size_bytes=value)


@pytest.mark.parametrize("field", ["max_size_gb", "max_size_unit"])
def test_bucket_quota_rejects_legacy_fields(field):
    with pytest.raises(ValidationError):
        BucketQuotaUpdate(enabled=True, max_objects=1, **{field: 1})


@pytest.fixture(params=[
    lambda **kwargs: S3AccountCreate(name="quota-account", rgw_tenant="", storage_endpoint_id=1, **kwargs),
    S3AccountUpdate,
    lambda **kwargs: S3UserCreate(name="quota-user", rgw_tenant="", storage_endpoint_id=1, **kwargs),
    S3UserUpdate,
])
def resource_quota_model(request):
    return request.param


@pytest.mark.parametrize("value", [None, 0, 1024**4 + 1024])
def test_resource_quota_accepts_exact_bytes(resource_quota_model, value):
    assert resource_quota_model(quota_max_size_bytes=value).quota_max_size_bytes == value


@pytest.mark.parametrize("value", [-1, 0.5, "1024", True])
def test_resource_quota_rejects_non_integer_or_negative_bytes(resource_quota_model, value):
    with pytest.raises(ValidationError):
        resource_quota_model(quota_max_size_bytes=value)


@pytest.mark.parametrize("field", ["quota_max_size_gb", "quota_max_size_unit"])
def test_resource_quota_rejects_legacy_fields(resource_quota_model, field):
    with pytest.raises(ValidationError):
        resource_quota_model(**{field: 1})
