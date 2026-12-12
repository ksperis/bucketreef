# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.utils.normalize import normalize_optional_string
from app.utils.rgw_identifiers import is_rgw_account_id, validate_rgw_user_uid

if TYPE_CHECKING:
    from app.db.s3_connection import S3Connection
    from app.models.s3_connection import S3ConnectionUpdate
    from app.models.s3_connection_admin import S3ConnectionAdminUpdate


RGW_IDENTITY_FIELDS = {"rgw_user_uid", "rgw_tenant", "rgw_account_id"}


def normalize_connection_rgw_identity(
    user_uid: str | None,
    tenant: str | None,
    account_id: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Normalize the persisted RGW identity attached to an S3 connection.

    User UID, Ceph tenant and RGW Account ID are stored independently. Historical
    qualified-UID and owner-type syntaxes are intentionally rejected here;
    migration code owns that one-time conversion.
    """
    normalized_uid = normalize_optional_string(user_uid)
    normalized_tenant = normalize_optional_string(tenant)
    normalized_account = normalize_optional_string(account_id)

    if normalized_account:
        if not is_rgw_account_id(normalized_account):
            raise ValueError("RGW account ID must use the canonical RGW000... format.")
        normalized_account = normalized_account.upper()

    if normalized_uid:
        if "$" in normalized_uid or ":" in normalized_uid or normalized_uid.lower().startswith("iam:"):
            raise ValueError("RGW user UID must be unqualified; store its tenant separately.")
        normalized_tenant = normalized_tenant or ""
        validate_rgw_user_uid(normalized_uid, normalized_tenant)
    elif normalized_tenant:
        raise ValueError("RGW tenant requires an RGW user UID.")
    else:
        normalized_tenant = None

    if not normalized_uid and not normalized_account:
        return None, None, None
    return normalized_uid, normalized_tenant, normalized_account


@dataclass(frozen=True)
class S3ConnectionRgwIdentityPlan:
    user_uid: str | None
    tenant: str | None
    account_id: str | None

    @classmethod
    def from_update(
        cls,
        row: S3Connection,
        payload: S3ConnectionUpdate | S3ConnectionAdminUpdate,
    ) -> S3ConnectionRgwIdentityPlan | None:
        fields_set = payload.model_fields_set
        if not RGW_IDENTITY_FIELDS.intersection(fields_set):
            return None
        return cls(*normalize_connection_rgw_identity(
            payload.rgw_user_uid if "rgw_user_uid" in fields_set else row.rgw_user_uid,
            payload.rgw_tenant if "rgw_tenant" in fields_set else row.rgw_tenant,
            payload.rgw_account_id if "rgw_account_id" in fields_set else row.rgw_account_id,
        ))

    def matches(self, row: S3Connection) -> bool:
        return (self.user_uid, self.tenant, self.account_id) == (
            row.rgw_user_uid, row.rgw_tenant, row.rgw_account_id,
        )

    def apply(self, row: S3Connection) -> None:
        row.rgw_user_uid = self.user_uid
        row.rgw_tenant = self.tenant
        row.rgw_account_id = self.account_id
