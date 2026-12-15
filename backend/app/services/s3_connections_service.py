# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db_transactions import (
    acquire_sqlite_write_transaction,
    has_pending_db_changes,
    run_replayable_db_unit,
)
from app.core.domain_errors import S3ConnectionConflictError, StorageEndpointNotFoundError
from app.db.s3_connection import S3Connection as DBS3Connection
from app.db.storage_endpoint import StorageEndpoint
from app.models.s3_connection import (
    S3_CONNECTION_ENDPOINT_FIELDS,
    S3Connection,
    S3ConnectionCreate,
    S3ConnectionCreationPayload,
    S3ConnectionUpdate,
)
from app.models.s3_connection_admin import (
    S3ConnectionAdminCreate,
    S3ConnectionAdminUpdate,
)
from app.services.resource_deletion_purge_service import ResourceDeletionPurgeService
from app.services.s3_connection_associations_service import (
    S3ConnectionAssociationPlan,
    S3ConnectionAssociationsService,
)
from app.services.s3_connection_capabilities_service import probe_connection_iam_options
from app.services.s3_connection_endpoint_planner import (
    S3ConnectionEndpointPlan,
    S3ConnectionEndpointPlanner,
)
from app.services.s3_connection_query_service import S3ConnectionQueryService
from app.services.app_settings_service import load_app_settings_for_db
from app.services.feature_policy_service import validate_manager_overrides
from app.services.managed_private_access_query_service import (
    ManagedPrivateAccessQueryService,
)
from app.services.tags_service import TagsService
from app.utils.connection_rgw_identity import (
    RGW_IDENTITY_FIELDS,
    S3ConnectionRgwIdentityPlan,
    normalize_connection_rgw_identity,
)
from app.utils.s3_connection_capabilities import (
    DEFAULT_S3_CONNECTION_CAPABILITIES,
    with_s3_connection_can_manage_iam,
)
from app.utils.s3_connection_endpoint import resolve_connection_iam_options
from app.utils.time import utcnow


ACTIVE_MANAGED_SOURCE_DELETE_ERROR = (
    "Delete managed private accesses created from this source connection first"
)
ACTIVE_MANAGED_SOURCE_UPDATE_ERROR = (
    "Connection endpoint and provenance are locked while managed private accesses depend on it"
)
ACTIVE_MANAGED_SOURCE_CREDENTIALS_ERROR = (
    "Connection credentials are locked while managed private accesses depend on this source"
)
S3_CONNECTION_NAME_CONFLICT_ERROR = "An S3 connection with this name already exists"
_ADMIN_SHARED_SOURCE_IMMUTABLE_FIELDS = (
    S3_CONNECTION_ENDPOINT_FIELDS | RGW_IDENTITY_FIELDS | {"is_active"}
)
_CONNECTION_CREDENTIAL_FIELDS = {"access_key_id", "secret_access_key"}
_CAPABILITY_PROBE_FIELDS = {
    "storage_endpoint_id",
    "endpoint_url",
    "region",
    "verify_tls",
    "provider_hint",
}
_PRIVATE_SERVER_MANAGED_IMMUTABLE_FIELDS = (
    S3_CONNECTION_ENDPOINT_FIELDS
    | RGW_IDENTITY_FIELDS
    | _CONNECTION_CREDENTIAL_FIELDS
)
_PRIVATE_MANAGED_SOURCE_IMMUTABLE_FIELDS = (
    S3_CONNECTION_ENDPOINT_FIELDS | _CONNECTION_CREDENTIAL_FIELDS
)


@dataclass(frozen=True)
class S3ConnectionCreatePlan:
    """Prepared local connection state whose persistence is safe to replay."""

    values: dict[str, Any] = field(repr=False)
    tags: tuple[dict[str, str], ...]
    iam_options: tuple[str | None, str | None, bool]
    managed_endpoint_url: str | None


@dataclass(frozen=True)
class S3ConnectionUpdateSource:
    endpoint: S3ConnectionEndpointPlan
    credentials: tuple[str, str] = field(repr=False)
    rgw_identity: S3ConnectionRgwIdentityPlan
    is_active: bool

    @classmethod
    def from_connection(cls, row: DBS3Connection) -> "S3ConnectionUpdateSource":
        return cls(
            S3ConnectionEndpointPlan.from_connection(row),
            (row.access_key_id, row.secret_access_key),
            S3ConnectionRgwIdentityPlan(row.rgw_user_uid, row.rgw_tenant, row.rgw_account_id),
            row.is_active,
        )

    def validate(self, row: DBS3Connection) -> None:
        if self != self.from_connection(row):
            raise S3ConnectionConflictError("Connection source changed; retry connection update")


@dataclass(frozen=True)
class S3ConnectionUpdateProbe:
    iam_options: tuple[str | None, str | None, bool]
    managed_endpoint_url: str | None
    can_manage_iam: bool


@dataclass(frozen=True)
class S3ConnectionAdminUpdatePlan:
    """Validated endpoint, RGW identity, and association changes for one shared update."""

    endpoint: S3ConnectionEndpointPlan | None
    rgw_identity: S3ConnectionRgwIdentityPlan | None
    associations: S3ConnectionAssociationPlan
    source: S3ConnectionUpdateSource


class S3ConnectionsService:
    """CRUD for S3 connections."""

    def __init__(self, db: Session):
        self.db = db
        self.tags = TagsService(db)
        self.associations = S3ConnectionAssociationsService(db)
        self.endpoint_planner = S3ConnectionEndpointPlanner(db)
        self.queries = S3ConnectionQueryService(db)
        self.managed_private_access_queries = ManagedPrivateAccessQueryService(db)

    @contextmanager
    def _write_transaction(self) -> Iterator[None]:
        try:
            self._acquire_sqlite_write_transaction()
            yield
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def _acquire_sqlite_write_transaction(self) -> None:
        def acquire_once(write_db: Session) -> None:
            write_db.execute(
                text("UPDATE s3_connections SET id = id WHERE 0")
            )

        acquire_sqlite_write_transaction(self.db, acquire_once)

    def create_admin_shared(
        self,
        created_by_user_id: int,
        payload: S3ConnectionAdminCreate,
    ) -> DBS3Connection:
        plan = self._prepare_create(
            created_by_user_id,
            payload,
            enforce_manual_endpoint_policy=False,
            is_shared=True,
            access_manager=True,
            access_browser=False,
        )
        return self._commit_prepared_create(plan)

    def update_admin_shared(
        self,
        row: DBS3Connection,
        payload: S3ConnectionAdminUpdate,
        *,
        plan: S3ConnectionAdminUpdatePlan,
    ) -> DBS3Connection:
        self._ensure_clean_update_session()
        plan.source.validate(row)
        connection_id = row.id
        fields_set = payload.model_fields_set
        name_conflict_key = self._update_name_conflict_key(
            row,
            payload.name if "name" in fields_set else None,
        )
        if name_conflict_key is not None:
            self._ensure_connection_name_available(*name_conflict_key)
        probe = None
        if _CAPABILITY_PROBE_FIELDS & fields_set or payload.credentials is not None:
            credentials = payload.credentials
            probe = self._prepare_update_probe(
                plan.endpoint or plan.source.endpoint,
                (credentials.access_key_id, credentials.secret_access_key)
                if credentials is not None else plan.source.credentials,
            )

        def persist(write_db: Session) -> int:
            scoped = self if write_db is self.db else S3ConnectionsService(write_db)
            current = scoped.queries.get_admin_shared(connection_id, for_update=True)
            plan.source.validate(current)
            scoped._validate_admin_shared_mutability(current, payload)
            if name_conflict_key is not None:
                scoped._ensure_connection_name_available(*name_conflict_key)
            endpoint_changed = scoped._apply_admin_shared_values(
                current,
                payload,
                fields_set=fields_set,
                endpoint_plan=plan.endpoint,
            )
            if plan.rgw_identity is not None:
                plan.rgw_identity.apply(current)
            access_key_changed = scoped._apply_admin_shared_credentials(current, payload)
            scoped._clear_rgw_identity_after_source_change(
                current,
                fields_set=fields_set,
                source_changed=endpoint_changed or access_key_changed,
            )
            if "tags" in fields_set:
                scoped.tags.replace_connection_tags(current, payload.tags)
            scoped.associations.replace_links(
                current.id,
                plan.associations,
            )
            if probe is not None:
                scoped._apply_update_probe(current, probe)
            current.updated_at = utcnow()
            return connection_id

        return self._commit_prepared_update(persist, name_conflict_key)

    def _ensure_clean_update_session(self) -> None:
        if has_pending_db_changes(self.db):
            raise RuntimeError("Connection update requires a clean caller session")

    def _resolve_probe_endpoint(
        self, row: DBS3Connection, *, for_update: bool = False,
    ) -> tuple[tuple[str | None, str | None, bool], str | None]:
        endpoint = None
        if row.storage_endpoint_id is not None:
            statement = select(StorageEndpoint).where(StorageEndpoint.id == row.storage_endpoint_id)
            if for_update:
                statement = statement.with_for_update().execution_options(populate_existing=True)
            endpoint = self.db.scalar(statement)
            if endpoint is None:
                raise StorageEndpointNotFoundError("Storage endpoint not found")
        # A foreign-key change alone does not invalidate a previously loaded
        # relationship in the caller's identity map.
        row.storage_endpoint = endpoint
        return (
            resolve_connection_iam_options(row),
            endpoint.endpoint_url if endpoint is not None else None,
        )

    def _prepare_update_probe(
        self, endpoint_plan: S3ConnectionEndpointPlan, credentials: tuple[str, str],
    ) -> S3ConnectionUpdateProbe:
        projected = DBS3Connection(**endpoint_plan.persistence_values())
        iam_options, managed_url = self._resolve_probe_endpoint(projected)
        self.db.rollback()
        return S3ConnectionUpdateProbe(
            iam_options, managed_url, probe_connection_iam_options(*credentials, iam_options),
        )

    def _apply_update_probe(self, row: DBS3Connection, probe: S3ConnectionUpdateProbe) -> None:
        options, managed_url = self._resolve_probe_endpoint(row, for_update=True)
        if (options, managed_url) != (probe.iam_options, probe.managed_endpoint_url):
            raise S3ConnectionConflictError("Storage endpoint configuration changed; retry connection update")
        row.capabilities = with_s3_connection_can_manage_iam(
            row.capabilities, can_manage_iam=probe.can_manage_iam,
        )

    def _commit_prepared_update(
        self, persist: Callable[[Session], int],
        name_conflict_key: tuple[int, str, bool, int] | None,
    ) -> DBS3Connection:
        try:
            connection_id = run_replayable_db_unit(self.db, persist)
        except IntegrityError:
            if name_conflict_key is not None:
                self._ensure_connection_name_available(*name_conflict_key)
            raise
        return self.queries.get_record(connection_id)

    def _apply_admin_shared_values(
        self,
        row: DBS3Connection,
        payload: S3ConnectionAdminUpdate,
        *,
        fields_set: set[str],
        endpoint_plan: Optional[S3ConnectionEndpointPlan],
    ) -> bool:
        endpoint_changed = endpoint_plan is not None and not endpoint_plan.matches(row)
        if "name" in fields_set:
            row.name = payload.name
        if "is_active" in fields_set:
            row.is_active = payload.is_active
        if endpoint_plan is not None:
            endpoint_plan.apply(row)
        row.access_browser = False
        if payload.remediation_action == "activate_manager":
            row.access_manager = True
            row.remediation_required = False
            row.remediation_reason = None
            row.is_active = True
        if "allow_activity_history" in fields_set:
            row.allow_activity_history = payload.allow_activity_history
        return endpoint_changed

    @staticmethod
    def _apply_admin_shared_credentials(
        row: DBS3Connection,
        payload: S3ConnectionAdminUpdate,
    ) -> bool:
        credentials = payload.credentials
        if credentials is None:
            return False
        access_key_changed = row.access_key_id != credentials.access_key_id
        row.access_key_id = credentials.access_key_id
        row.secret_access_key = credentials.secret_access_key
        return access_key_changed

    @staticmethod
    def _clear_rgw_identity_after_source_change(
        row: DBS3Connection,
        *,
        fields_set: set[str],
        source_changed: bool,
    ) -> None:
        if not source_changed or RGW_IDENTITY_FIELDS.intersection(fields_set):
            return
        row.rgw_user_uid = None
        row.rgw_tenant = None
        row.rgw_account_id = None

    def create(self, user_id: int, payload: S3ConnectionCreate) -> S3Connection:
        plan = self.prepare_private_create(user_id, payload)
        return self.queries.serialize(self._commit_prepared_create(plan))

    def prepare_private_create(
        self,
        user_id: int,
        payload: S3ConnectionCreate,
        *,
        enforce_manual_endpoint_policy: bool = True,
        expected_managed_endpoint_url: str | None = None,
    ) -> S3ConnectionCreatePlan:
        """Resolve and probe a private connection before replayable DB persistence."""

        access_manager, access_browser = self._resolve_access_flags(
            access_manager=payload.access_manager,
            access_browser=payload.access_browser,
        )
        return self._prepare_create(
            user_id,
            payload,
            enforce_manual_endpoint_policy=enforce_manual_endpoint_policy,
            is_shared=False,
            access_manager=access_manager,
            access_browser=access_browser,
            expected_managed_endpoint_url=expected_managed_endpoint_url,
        )

    def _prepare_create(
        self,
        user_id: int,
        payload: S3ConnectionCreationPayload,
        *,
        enforce_manual_endpoint_policy: bool,
        is_shared: bool,
        access_manager: bool,
        access_browser: bool,
        expected_managed_endpoint_url: str | None = None,
    ) -> S3ConnectionCreatePlan:
        if has_pending_db_changes(self.db):
            raise RuntimeError("Connection creation preparation requires a clean caller session")
        values = self._new_connection_values(
            user_id,
            payload,
            enforce_manual_endpoint_policy=enforce_manual_endpoint_policy,
            is_shared=is_shared,
            access_manager=access_manager,
            access_browser=access_browser,
        )
        self._ensure_connection_name_available(user_id, payload.name, is_shared)
        probe = DBS3Connection(
            **values,
            capabilities=dict(DEFAULT_S3_CONNECTION_CAPABILITIES),
        )
        iam_options, managed_endpoint_url = self._resolve_probe_endpoint(probe)
        if expected_managed_endpoint_url is not None and managed_endpoint_url != expected_managed_endpoint_url:
            raise ValueError("Storage endpoint configuration changed; retry connection creation")
        self.db.rollback()
        can_manage_iam = probe_connection_iam_options(
            values["access_key_id"], values["secret_access_key"], iam_options,
        )
        return S3ConnectionCreatePlan(
            values={**values, "capabilities": with_s3_connection_can_manage_iam(
                DEFAULT_S3_CONNECTION_CAPABILITIES, can_manage_iam=can_manage_iam,
            )},
            tags=tuple(tag.model_dump(mode="json") for tag in payload.tags),
            iam_options=iam_options,
            managed_endpoint_url=managed_endpoint_url,
        )

    def persist_prepared_create(self, plan: S3ConnectionCreatePlan) -> int:
        """Persist a prepared connection without repeating external capability probes."""

        row = DBS3Connection(**plan.values)
        options, managed_url = self._resolve_probe_endpoint(row, for_update=True)
        if (options, managed_url) != (plan.iam_options, plan.managed_endpoint_url):
            raise ValueError("Storage endpoint configuration changed; retry connection creation")
        self.ensure_prepared_create_name_available(plan)
        self.db.add(row)
        self.db.flush()
        self.tags.replace_connection_tags(row, list(plan.tags))
        self.db.flush()
        return int(row.id)

    def _commit_prepared_create(self, plan: S3ConnectionCreatePlan) -> DBS3Connection:
        def persist(write_db: Session) -> int:
            scoped = self if write_db is self.db else S3ConnectionsService(write_db)
            return scoped.persist_prepared_create(plan)

        try:
            connection_id = run_replayable_db_unit(self.db, persist)
        except IntegrityError:
            self.ensure_prepared_create_name_available(plan)
            raise
        return self.queries.get_record(connection_id)

    def ensure_prepared_create_name_available(self, plan: S3ConnectionCreatePlan) -> None:
        self._ensure_connection_name_available(
            plan.values["created_by_user_id"], plan.values["name"], plan.values["is_shared"],
        )

    def _new_connection_values(
        self,
        created_by_user_id: int,
        payload: S3ConnectionCreationPayload,
        *,
        enforce_manual_endpoint_policy: bool,
        is_shared: bool,
        access_manager: bool,
        access_browser: bool,
    ) -> dict[str, Any]:
        endpoint_plan = self.endpoint_planner.plan(
            None,
            payload,
            enforce_manual_endpoint_policy=enforce_manual_endpoint_policy,
        )
        rgw_user_uid, rgw_tenant, rgw_account_id = normalize_connection_rgw_identity(
            payload.rgw_user_uid,
            payload.rgw_tenant,
            payload.rgw_account_id,
        )
        return dict(
            created_by_user_id=created_by_user_id,
            name=payload.name,
            **endpoint_plan.persistence_values(),
            is_shared=is_shared,
            is_active=True,
            access_manager=access_manager,
            access_browser=access_browser,
            rgw_user_uid=rgw_user_uid,
            rgw_tenant=rgw_tenant,
            rgw_account_id=rgw_account_id,
            access_key_id=payload.access_key_id,
            secret_access_key=payload.secret_access_key,
            created_at=utcnow(),
            updated_at=utcnow(),
        )

    def _ensure_connection_name_available(
        self,
        created_by_user_id: int,
        name: str,
        is_shared: bool,
        exclude_connection_id: int | None = None,
    ) -> None:
        if self._connection_name_exists(
            created_by_user_id,
            name,
            is_shared,
            exclude_connection_id,
        ):
            raise S3ConnectionConflictError(S3_CONNECTION_NAME_CONFLICT_ERROR)

    def _connection_name_exists(
        self,
        created_by_user_id: int,
        name: str,
        is_shared: bool,
        exclude_connection_id: int | None = None,
    ) -> bool:
        predicates = [
            DBS3Connection.name == name,
            DBS3Connection.is_shared.is_(is_shared),
        ]
        if not is_shared:
            predicates.append(DBS3Connection.created_by_user_id == created_by_user_id)
        if exclude_connection_id is not None:
            predicates.append(DBS3Connection.id != exclude_connection_id)
        return (
            self.db.scalar(
                select(DBS3Connection.id)
                .where(*predicates)
                .limit(1)
            )
            is not None
        )

    @staticmethod
    def _update_name_conflict_key(
        row: DBS3Connection,
        requested_name: str | None,
    ) -> tuple[int, str, bool, int] | None:
        if requested_name is None:
            return None
        return (
            row.created_by_user_id,
            requested_name,
            row.is_shared,
            row.id,
        )

    def update(self, user_id: int, connection_id: int, payload: S3ConnectionUpdate) -> S3Connection:
        self._ensure_clean_update_session()
        row = self.queries.get_owned(user_id, connection_id)
        source = S3ConnectionUpdateSource.from_connection(row)
        payload_data = payload.model_dump(exclude_unset=True)
        self._validate_private_update_mutability(row, payload_data)
        endpoint_plan = self._plan_private_endpoint_update(row, payload, payload_data)
        name_conflict_key = self._update_name_conflict_key(
            row,
            payload.name if "name" in payload_data else None,
        )
        if name_conflict_key is not None:
            self._ensure_connection_name_available(*name_conflict_key)
        probe = None
        if (_CAPABILITY_PROBE_FIELDS | _CONNECTION_CREDENTIAL_FIELDS) & payload_data.keys():
            probe = self._prepare_update_probe(
                endpoint_plan or source.endpoint,
                (
                    payload.access_key_id if "access_key_id" in payload_data else source.credentials[0],
                    payload.secret_access_key if "secret_access_key" in payload_data else source.credentials[1],
                ),
            )

        def persist(write_db: Session) -> int:
            scoped = self if write_db is self.db else S3ConnectionsService(write_db)
            current = scoped.queries.get_owned(user_id, connection_id, for_update=True)
            source.validate(current)
            scoped._validate_private_update_mutability(current, payload_data)
            if name_conflict_key is not None:
                scoped._ensure_connection_name_available(*name_conflict_key)
            scoped._apply_private_update(
                current,
                payload,
                payload_data,
                endpoint_plan=endpoint_plan,
            )
            if probe is not None:
                scoped._apply_update_probe(current, probe)
            current.updated_at = utcnow()
            return connection_id

        return self.queries.serialize(self._commit_prepared_update(persist, name_conflict_key))

    def _validate_private_update_mutability(
        self,
        row: DBS3Connection,
        payload_data: dict[str, Any],
    ) -> None:
        managed = row.managed_private_access
        if managed is not None and managed.source_context_type in {"account", "s3_user"}:
            raise S3ConnectionConflictError("Manage native S3 access through its workspace grant")
        if row.server_managed and _PRIVATE_SERVER_MANAGED_IMMUTABLE_FIELDS.intersection(payload_data):
            raise S3ConnectionConflictError(
                "Server-managed connection provenance, endpoint, and credentials are immutable"
            )
        if (
            self.managed_private_access_queries.has_active_source("connection", row.id)
            and _PRIVATE_MANAGED_SOURCE_IMMUTABLE_FIELDS.intersection(payload_data)
        ):
            raise S3ConnectionConflictError(
                "Connection endpoint and credentials are locked while managed private accesses depend on it"
            )

    def _plan_private_endpoint_update(
        self,
        row: DBS3Connection,
        payload: S3ConnectionUpdate,
        payload_data: dict[str, Any],
    ) -> Optional[S3ConnectionEndpointPlan]:
        should_validate_existing_manual_endpoint = (
            not row.server_managed and row.storage_endpoint_id is None
        )
        if (
            S3_CONNECTION_ENDPOINT_FIELDS & payload_data.keys()
            or should_validate_existing_manual_endpoint
        ):
            return self.endpoint_planner.plan(
                row,
                payload,
                enforce_manual_endpoint_policy=True,
            )
        return None

    def _apply_private_update(
        self,
        row: DBS3Connection,
        payload: S3ConnectionUpdate,
        payload_data: dict[str, Any],
        *,
        endpoint_plan: Optional[S3ConnectionEndpointPlan],
    ) -> None:
        if "name" in payload_data:
            row.name = payload.name
        if "is_active" in payload_data:
            row.is_active = payload.is_active
        endpoint_changed, access_key_changed = (
            self._apply_private_endpoint_credentials(
                row,
                payload,
                payload_data,
                endpoint_plan=endpoint_plan,
            )
        )
        self._apply_private_access_flags(row, payload, payload_data)
        rgw_identity = S3ConnectionRgwIdentityPlan.from_update(row, payload)
        if rgw_identity is not None:
            rgw_identity.apply(row)
        self._clear_rgw_identity_after_source_change(
            row,
            fields_set=payload_data,
            source_changed=access_key_changed or endpoint_changed,
        )
        if "tags" in payload_data:
            self.tags.replace_connection_tags(row, payload.tags)

    def _apply_private_endpoint_credentials(
        self,
        row: DBS3Connection,
        payload: S3ConnectionUpdate,
        payload_data: dict[str, Any],
        *,
        endpoint_plan: Optional[S3ConnectionEndpointPlan],
    ) -> tuple[bool, bool]:
        endpoint_changed = endpoint_plan is not None and not endpoint_plan.matches(row)
        if endpoint_plan is not None:
            endpoint_plan.apply(row)
        access_key_changed = (
            "access_key_id" in payload_data
            and row.access_key_id != payload.access_key_id
        )
        if "access_key_id" in payload_data:
            row.access_key_id = payload.access_key_id
        if "secret_access_key" in payload_data:
            row.secret_access_key = payload.secret_access_key
        return endpoint_changed, access_key_changed

    def _apply_private_access_flags(
        self,
        row: DBS3Connection,
        payload: S3ConnectionUpdate,
        payload_data: dict[str, Any],
    ) -> None:
        if "access_manager" not in payload_data and "access_browser" not in payload_data:
            return
        access_manager, access_browser = self._resolve_access_flags(
            access_manager=(
                payload.access_manager
                if "access_manager" in payload_data
                else row.access_manager
            ),
            access_browser=(
                payload.access_browser
                if "access_browser" in payload_data
                else row.access_browser
            ),
        )
        row.access_manager = access_manager
        row.access_browser = access_browser

    def delete(self, user_id: int, connection_id: int) -> None:
        row = self.queries.get_owned(user_id, connection_id)
        if row.server_managed:
            raise S3ConnectionConflictError(
                "Server-managed connections must be deleted by the provisioning service"
            )
        if self.managed_private_access_queries.has_active_source("connection", row.id):
            raise S3ConnectionConflictError(ACTIVE_MANAGED_SOURCE_DELETE_ERROR)
        self._delete_entry(row)

    def delete_admin_shared(self, row: DBS3Connection) -> None:
        if self.managed_private_access_queries.has_active_source("connection", row.id):
            raise S3ConnectionConflictError(ACTIVE_MANAGED_SOURCE_DELETE_ERROR)
        self._delete_entry(row)

    def prepare_admin_shared_update(
        self,
        row: DBS3Connection,
        payload: S3ConnectionAdminUpdate,
    ) -> S3ConnectionAdminUpdatePlan:
        self._validate_admin_shared_mutability(row, payload)
        endpoint_plan = None
        if S3_CONNECTION_ENDPOINT_FIELDS & payload.model_fields_set:
            endpoint_plan = self.endpoint_planner.plan(
                row,
                payload,
                enforce_manual_endpoint_policy=False,
            )
        return S3ConnectionAdminUpdatePlan(
            endpoint=endpoint_plan,
            rgw_identity=S3ConnectionRgwIdentityPlan.from_update(row, payload),
            associations=self.associations.prepare_update(row.id, payload),
            source=S3ConnectionUpdateSource.from_connection(row),
        )

    def _validate_admin_shared_mutability(
        self, row: DBS3Connection, payload: S3ConnectionAdminUpdate,
    ) -> None:
        validate_manager_overrides(
            payload,
            load_app_settings_for_db(self.db).manager.feature_policies,
            row,
        )
        fields_set = payload.model_fields_set
        source_fields = _ADMIN_SHARED_SOURCE_IMMUTABLE_FIELDS | {"credentials"}
        if source_fields & fields_set and self.managed_private_access_queries.has_active_source(
            "connection", row.id,
        ):
            if _ADMIN_SHARED_SOURCE_IMMUTABLE_FIELDS & fields_set:
                raise S3ConnectionConflictError(ACTIVE_MANAGED_SOURCE_UPDATE_ERROR)
            raise S3ConnectionConflictError(ACTIVE_MANAGED_SOURCE_CREDENTIALS_ERROR)

    def _delete_entry(self, row: DBS3Connection) -> None:
        context_id = f"conn-{row.id}"
        purge = ResourceDeletionPurgeService(self.db)
        try:
            purge.validate_execution_context_cleanup(context_id)
        except ValueError as exc:
            raise S3ConnectionConflictError(str(exc)) from exc
        domain_kind, _owner_user_id = self.tags.resolve_connection_domain(row)
        with self._write_transaction():
            purge.purge_execution_context_data(context_id)
            self.db.delete(row)
            self.db.flush()
            self.tags.cleanup_orphan_definitions(domain_kinds=[domain_kind])

    def _resolve_access_flags(self, *, access_manager: Optional[bool], access_browser: Optional[bool]) -> tuple[bool, bool]:
        manager = bool(access_manager)
        browser = bool(access_browser)
        if not manager and not browser:
            raise ValueError("At least one access flag must be enabled")
        return manager, browser

    def touch_usage(self, row: DBS3Connection) -> None:
        now = utcnow()
        with self._write_transaction():
            self.db.execute(
                update(DBS3Connection)
                .where(DBS3Connection.id == row.id)
                .values(
                    last_used_at=now,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
        self.db.refresh(row)

    def touch_usage_best_effort(self, row: DBS3Connection) -> None:
        try:
            self.touch_usage(row)
        except SQLAlchemyError:
            return
