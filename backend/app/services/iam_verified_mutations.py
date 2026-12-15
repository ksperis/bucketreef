# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""IAM mutations whose success must be confirmed by a provider read."""

from app.models.iam import AccessKey
from app.services.rgw_iam import RGWIAMError, RGWIAMService
from app.utils.s3_errors import matches_s3_error


def update_iam_access_key_status(
    service: RGWIAMService, user_name: str, access_key_id: str, status: str,
) -> AccessKey:
    service.update_access_key_status(user_name, access_key_id, status)
    updated = next(
        (key for key in service.list_access_keys(user_name) if key.access_key_id == access_key_id),
        None,
    )
    if updated is None or updated.status != status:
        raise RGWIAMError("IAM access key status update could not be confirmed")
    return updated


def delete_iam_access_key(service: RGWIAMService, user_name: str, access_key_id: str) -> None:
    service.delete_access_key(user_name, access_key_id)
    try:
        remaining = service.list_access_keys(user_name)
    except RGWIAMError as exc:
        # ListAccessKeys returns NoSuchEntity when the user has already disappeared.
        if matches_s3_error(exc, codes={"NoSuchEntity"}):
            return
        raise
    if any(key.access_key_id == access_key_id for key in remaining):
        raise RGWIAMError("IAM access key deletion could not be confirmed")


def delete_iam_user(service: RGWIAMService, user_name: str) -> None:
    service.delete_user(user_name)
    if service.get_user(user_name) is not None:
        raise RGWIAMError("IAM user deletion could not be confirmed")
