# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Local S3 connection lifecycle for managed private access."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.db import ManagedPrivateAccess, S3Account, S3Connection, StorageEndpoint, User
from app.models.managed_private_access import (
    ManagedIAMPrivateAccessRequest,
    ManagedPrivateAccessResult,
    ManagedRGWUserPrivateAccessRequest,
)
from app.services.managed_private_access_audit_service import (
    ManagedPrivateAccessAuditService,
)
from app.services.managed_private_access_errors import (
    ManagedPrivateAccessError,
)
from app.services.managed_private_access_destination_service import (
    ManagedPrivateAccessDestination,
)
from app.services.s3_connection_capabilities_service import (
    refresh_connection_detected_capabilities,
)
from app.services.s3_connection_query_service import S3ConnectionQueryService
from app.services.personal_key_service import stage_personal_key_revocations
from app.utils.connection_rgw_identity import normalize_connection_rgw_identity
from app.utils.rgw_payloads import extract_rgw_user_identity
from app.utils.s3_connection_capabilities import DEFAULT_S3_CONNECTION_CAPABILITIES
from app.utils.time import utcnow


ManagedPrivateAccessRequest = ManagedIAMPrivateAccessRequest | ManagedRGWUserPrivateAccessRequest


class ManagedPrivateAccessConnectionService:
    """Persist and serialize the local connection owned by a managed-access saga."""

    def __init__(
        self,
        db: Session,
        *,
        audit: ManagedPrivateAccessAuditService | None = None,
        connection_queries: S3ConnectionQueryService | None = None,
    ) -> None:
        self.db = db
        self.audit = audit or ManagedPrivateAccessAuditService(db)
        self.connection_queries = connection_queries or S3ConnectionQueryService(db)

    def activate(
        self,
        *,
        user: User,
        provisioning: ManagedPrivateAccess,
        destination: ManagedPrivateAccessDestination,
        payload: ManagedPrivateAccessRequest,
        access_key_id: str,
        secret_access_key: str,
    ) -> ManagedPrivateAccessResult:
        rgw_user_uid, rgw_tenant, rgw_account_id = self._rgw_identity(provisioning)
        provisioning_id = int(provisioning.id)
        created_by_user_id = int(user.id)
        created_at = utcnow()
        updated_at = utcnow()
        provisioning_updated_at = utcnow()
        connection_values = dict(
            created_by_user_id=created_by_user_id,
            name=payload.connection_name,
            is_shared=False,
            is_active=True,
            access_manager=False,
            access_browser=False,
            server_managed=True,
            rgw_user_uid=rgw_user_uid,
            rgw_tenant=rgw_tenant,
            rgw_account_id=rgw_account_id,
            **destination.persistence_values(),
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            created_at=created_at,
            updated_at=updated_at,
        )
        probe_connection = S3Connection(
            **connection_values,
            capabilities=dict(DEFAULT_S3_CONNECTION_CAPABILITIES),
        )
        if destination.storage_endpoint_id is not None:
            probe_connection.storage_endpoint = self.db.get(
                StorageEndpoint,
                destination.storage_endpoint_id,
            )
        refresh_connection_detected_capabilities(probe_connection)
        capabilities = probe_connection.capabilities

        def persist_once(write_db: Session) -> int:
            current_provisioning = write_db.get(ManagedPrivateAccess, provisioning_id, with_for_update=True)
            if current_provisioning is None:
                raise RuntimeError("Managed private access disappeared before activation")
            # A migrated or manually created private connection may already have
            # this display name. Allocate a distinct name without touching it.
            name = connection_values["name"]
            existing_names = set(write_db.scalars(
                select(S3Connection.name).where(
                    S3Connection.created_by_user_id == created_by_user_id,
                    S3Connection.is_shared.is_(False),
                )
            ))
            candidate = name
            suffix = 2
            while candidate in existing_names:
                ending = f" ({suffix})"
                candidate = name[:255 - len(ending)] + ending
                suffix += 1
            connection = S3Connection(
                **{**connection_values, "name": candidate},
                capabilities=capabilities,
            )
            write_db.add(connection)
            write_db.flush()
            current_provisioning.s3_connection_id = connection.id
            current_provisioning.state = "active"
            current_provisioning.cleanup_error = None
            current_provisioning.updated_at = provisioning_updated_at
            # A Browser grant can disappear during provisioning. The Browser
            # caller handles pending retirement outside provisioning compensation.
            stage_personal_key_revocations(write_db, {provisioning_id})
            return int(connection.id)

        connection_id = run_replayable_db_unit(self.db, persist_once)
        connection = self.db.get(S3Connection, connection_id, populate_existing=True)
        if connection is None:  # pragma: no cover - defensive consistency check
            raise RuntimeError("Managed private access connection could not be reloaded")
        self.db.refresh(provisioning)
        result = ManagedPrivateAccessResult(
            provisioning_id=provisioning_id,
            status="active",
            connection=self.connection_queries.serialize(connection),
        )
        self.audit.record(user, provisioning, "managed_private_access.provision.success")
        return result

    def _rgw_identity(
        self,
        provisioning: ManagedPrivateAccess,
    ) -> tuple[str | None, str | None, str | None]:
        user_uid = None
        tenant = None
        account_id = None
        if provisioning.remote_principal_type == "iam_user":
            if provisioning.source_context_type == "account":
                source_account = self.db.get(S3Account, provisioning.source_context_id)
                if source_account is not None:
                    user_uid = source_account.rgw_user_uid
                    tenant = source_account.rgw_tenant
                    account_id = source_account.rgw_account_id
            elif provisioning.source_context_type == "connection":
                source_connection = self.db.get(S3Connection, provisioning.source_context_id)
                if source_connection is not None:
                    user_uid = source_connection.rgw_user_uid
                    tenant = source_connection.rgw_tenant
                    account_id = source_connection.rgw_account_id
        elif provisioning.remote_principal_type == "rgw_user":
            user_uid, tenant = extract_rgw_user_identity(
                {"uid": provisioning.remote_principal_identifier}
            )
        else:
            raise ManagedPrivateAccessError(
                f"Unsupported remote principal type: {provisioning.remote_principal_type}"
            )
        return normalize_connection_rgw_identity(user_uid, tenant, account_id)
