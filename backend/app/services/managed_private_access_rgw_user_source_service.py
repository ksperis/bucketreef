# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""RGW User source authorization for managed private access."""

from __future__ import annotations


from app.db import S3User
from app.core.domain_enums import StorageProvider
from app.services.managed_private_access_errors import (
    ManagedPrivateAccessError,
    ManagedPrivateAccessForbidden,
)
from app.services.managed_private_access_sources import ManagedPrivateAccessSource
from app.services.rgw_admin import RGWAdminError
from app.utils.rgw_identifiers import rgw_tenant_or_default
from app.utils.rgw_payloads import rgw_qualified_uid
from app.utils.storage_endpoint_features import resolve_feature_flags


class ManagedPrivateAccessRGWUserSourceService:
    """Authorize assigned Ceph RGW User contexts for managed key provisioning."""

    def native_source(self, s3_user: S3User) -> ManagedPrivateAccessSource:
        self._require_managed_ceph_source(s3_user)
        principal = self._principal(s3_user)
        return ManagedPrivateAccessSource(
            "s3_user",
            s3_user.id,
            "rgw_user",
            principal,
            None,
        )

    def _require_managed_ceph_source(self, s3_user: S3User) -> None:
        endpoint = s3_user.storage_endpoint
        if (
            endpoint is None
            or endpoint.provider != StorageProvider.CEPH.value
            or not resolve_feature_flags(endpoint).admin_enabled
            or not (endpoint.admin_access_key or "").strip()
            or not (endpoint.admin_secret_key or "").strip()
        ):
            raise ManagedPrivateAccessForbidden(
                "Managed Ceph private access is not allowed for this context"
            )

    @staticmethod
    def _principal(s3_user: S3User) -> str:
        try:
            return rgw_qualified_uid(s3_user.rgw_user_uid, rgw_tenant_or_default(s3_user.rgw_tenant))
        except (ValueError, RGWAdminError) as exc:
            raise ManagedPrivateAccessError("The RGW User tenant could not be verified") from exc
