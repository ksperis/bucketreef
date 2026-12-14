# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""IAM source authorization for managed private access."""

from __future__ import annotations

from app.db import S3Account
from app.services.managed_private_access_errors import (
    ManagedPrivateAccessError,
    ManagedPrivateAccessForbidden,
)
from app.services.managed_private_access_sources import ManagedPrivateAccessSource
from app.services.managed_resource_naming import managed_browser_iam_username
from app.utils.storage_endpoint_features import resolve_feature_flags


class ManagedPrivateAccessIAMSourceService:
    """Authorize account and connection contexts for managed IAM provisioning."""

    @staticmethod
    def account_source(user_id: int, source_account: S3Account | None) -> ManagedPrivateAccessSource:
        if source_account is None or source_account.storage_endpoint is None:
            raise ManagedPrivateAccessError(
                "The account has no usable storage endpoint"
            )
        if not resolve_feature_flags(source_account.storage_endpoint).iam_enabled:
            raise ManagedPrivateAccessForbidden(
                "IAM is disabled for this endpoint"
            )
        username = managed_browser_iam_username(user_id, source_account.id)
        return ManagedPrivateAccessSource(
            "account",
            source_account.id,
            "iam_user",
            username,
            username,
        )
