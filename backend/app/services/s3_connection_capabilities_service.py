# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db_transactions import has_pending_db_changes
from app.core.domain_errors import S3ConnectionConflictError, StorageEndpointNotFoundError
from app.db import S3Connection, StorageEndpoint
from app.services.iam_capability_probe import probe_iam_list_users
from app.services.rgw_iam import get_iam_client
from app.utils.s3_connection_capabilities import with_s3_connection_can_manage_iam
from app.utils.s3_connection_endpoint import resolve_connection_iam_options


@dataclass(frozen=True)
class S3ConnectionCapabilityProbe:
    iam_options: tuple[str | None, str | None, bool]
    managed_endpoint_url: str | None
    can_manage_iam: bool


def _resolve_probe_endpoint(
    db: Session, connection: S3Connection, *, for_update: bool = False,
) -> tuple[tuple[str | None, str | None, bool], str | None]:
    endpoint = None
    if connection.storage_endpoint_id is not None:
        statement = select(StorageEndpoint).where(StorageEndpoint.id == connection.storage_endpoint_id)
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        endpoint = db.scalar(statement)
        if endpoint is None:
            raise StorageEndpointNotFoundError("Storage endpoint not found")
    # Changing the foreign key does not invalidate a previously loaded relationship.
    connection.storage_endpoint = endpoint
    return resolve_connection_iam_options(connection), endpoint.endpoint_url if endpoint is not None else None


def prepare_connection_capability_probe(
    db: Session, connection: S3Connection, *, expected_managed_endpoint_url: str | None = None,
) -> S3ConnectionCapabilityProbe:
    """Probe a transient connection after ending the caller's read transaction."""
    if has_pending_db_changes(db):
        raise RuntimeError("Connection capability preparation requires a clean caller session")
    options, managed_url = _resolve_probe_endpoint(db, connection)
    if expected_managed_endpoint_url is not None and managed_url != expected_managed_endpoint_url:
        raise S3ConnectionConflictError("Storage endpoint configuration changed; retry connection operation")
    access_key, secret_key = connection.access_key_id, connection.secret_access_key
    db.rollback()
    return S3ConnectionCapabilityProbe(
        options, managed_url, probe_connection_iam_options(access_key, secret_key, options),
    )


def apply_prepared_connection_capability_probe(
    db: Session, connection: S3Connection, probe: S3ConnectionCapabilityProbe,
) -> None:
    """Apply a prepared result in a local write after locking its endpoint."""
    if _resolve_probe_endpoint(db, connection, for_update=True) != (probe.iam_options, probe.managed_endpoint_url):
        raise S3ConnectionConflictError("Storage endpoint configuration changed; retry connection operation")
    connection.capabilities = with_s3_connection_can_manage_iam(
        connection.capabilities, can_manage_iam=probe.can_manage_iam,
    )


def probe_connection_iam_options(
    access_key: str | None,
    secret_key: str | None,
    options: tuple[str | None, str | None, bool],
) -> bool:
    iam_endpoint, iam_region, verify_tls = options
    if not iam_endpoint or not access_key or not secret_key:
        return False
    return probe_iam_list_users(
        access_key,
        secret_key,
        endpoint=iam_endpoint,
        region=iam_region,
        verify_tls=verify_tls,
        client_factory=get_iam_client,
    )
