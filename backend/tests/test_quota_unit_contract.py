# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest
from pydantic import ValidationError

from app.models.bucket import BucketQuotaUpdate
from app.models.portal_requests import PortalAccountQuotaChangeRequestCreate
from app.models.s3_account import S3AccountCreate, S3AccountUpdate
from app.models.s3_user import S3UserCreate, S3UserUpdate


VALID_QUOTA_UNITS = ("MiB", "GiB", "TiB")


def _validate_all_quota_writes(unit: str) -> None:
    BucketQuotaUpdate(enabled=True, max_size_gb=1, max_size_unit=unit)
    PortalAccountQuotaChangeRequestCreate(
        request_type="account_quota_change",
        direction="increase",
        target_quota_value=1,
        target_quota_unit=unit,
    )


@pytest.mark.parametrize("unit", VALID_QUOTA_UNITS)
def test_quota_write_models_accept_canonical_size_units(unit: str) -> None:
    _validate_all_quota_writes(unit)


@pytest.mark.parametrize("unit", ("B", "GB", "gib"))
def test_quota_write_models_reject_noncanonical_size_units(unit: str) -> None:
    validators = (
        lambda: BucketQuotaUpdate(enabled=True, max_size_gb=1, max_size_unit=unit),
        lambda: PortalAccountQuotaChangeRequestCreate(
            request_type="account_quota_change",
            direction="increase",
            target_quota_value=1,
            target_quota_unit=unit,
        ),
    )

    for validate in validators:
        with pytest.raises(ValidationError):
            validate()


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
