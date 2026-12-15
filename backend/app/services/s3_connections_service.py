# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db_transactions import acquire_sqlite_write_transaction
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
from app.services.s3_connection_capabilities_service import (
    probe_connection_iam_options,
    refresh_connection_detected_capabilities,
)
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

    values: dict[str, Any]
    tags: tuple[dict[str, str], ...]
    iam_options: tuple[str | None, str | None, bool]
    managed_endpoint_url: str | None


@dataclass(frozen=True)
class S3ConnectionAdminUpdatePlan:
    """Validated endpoint, RGW identity, and association changes for one shared update."""

    endpoint: S3ConnectionEndpointPlan | None
    rgw_identity: S3ConnectionRgwIdentityPlan | None
    associations: S3ConnectionAssociationPlan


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
    def _write_transaction(
        self,
        *,
        commit: bool,
        name_conflict_key: tuple[int, str, bool, int | None] | None = None,
    ) -> Iterator[None]:
        try:
            if commit:
                self._acquire_sqlite_write_transaction()
            yield
            if commit:
                self.db.commit()
        except IntegrityError as exc:
            if not commit:
                raise
            self.db.rollback()
            if name_conflict_key is not None and self._connection_name_exists(
                *name_conflict_key
            ):
                raise S3ConnectionConflictError(
                    S3_CONNECTION_NAME_CONFLICT_ERROR
                ) from exc
            raise
        except Exception:
            if commit:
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
        row = self._new_connection_row(
            created_by_user_id,
            payload,
            enforce_manual_endpoint_policy=False,
            is_shared=True,
            access_manager=True,
            access_browser=False,
        )
        self._persist_created_connection(row, payload.tags, commit=True)
        return row

    def update_admin_shared(
        self,
        row: DBS3Connection,
        payload: S3ConnectionAdminUpdate,
        *,
        plan: S3ConnectionAdminUpdatePlan,
    ) -> DBS3Connection:
        fields_set = payload.model_fields_set
        name_conflict_key = self._update_name_conflict_key(
            row,
            payload.name if "name" in fields_set else None,
        )
        if name_conflict_key is not None:
            self._ensure_connection_name_available(*name_conflict_key)
        with self._write_transaction(
            commit=True,
            name_conflict_key=name_conflict_key,
        ):
            endpoint_changed = self._apply_admin_shared_values(
                row,
                payload,
                fields_set=fields_set,
                endpoint_plan=plan.endpoint,
            )
            if plan.rgw_identity is not None:
                plan.rgw_identity.apply(row)
            access_key_changed = self._apply_admin_shared_credentials(row, payload)
            self._clear_rgw_identity_after_source_change(
                row,
                fields_set=fields_set,
                source_changed=endpoint_changed or access_key_changed,
            )
            if "tags" in fields_set:
                self.tags.replace_connection_tags(row, payload.tags)
            self.associations.replace_links(
                row.id,
                plan.associations,
            )
            if _CAPABILITY_PROBE_FIELDS & fields_set or "credentials" in fields_set:
                self._refresh_detected_capabilities(row)
            row.updated_at = utcnow()
        self.db.refresh(row)
        return row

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

    def create(self, user_id: int, payload: S3ConnectionCreate, *, commit: bool = True) -> S3Connection:
        access_manager, access_browser = self._resolve_access_flags(
            access_manager=payload.access_manager,
            access_browser=payload.access_browser,
        )
        row = self._new_connection_row(
            user_id,
            payload,
            enforce_manual_endpoint_policy=True,
            is_shared=False,
            access_manager=access_manager,
            access_browser=access_browser,
        )
        self._persist_created_connection(row, payload.tags, commit=commit)
        return self.queries.serialize(row)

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
        values = self._new_connection_values(
            user_id,
            payload,
            enforce_manual_endpoint_policy=enforce_manual_endpoint_policy,
            is_shared=False,
            access_manager=access_manager,
            access_browser=access_browser,
        )
        self._ensure_connection_name_available(user_id, payload.name, False)
        probe = DBS3Connection(
            **values,
            capabilities=dict(DEFAULT_S3_CONNECTION_CAPABILITIES),
        )
        if probe.storage_endpoint_id is not None:
            endpoint = self.db.get(StorageEndpoint, probe.storage_endpoint_id)
            if endpoint is None:
                raise StorageEndpointNotFoundError("Storage endpoint not found")
            if expected_managed_endpoint_url is not None and endpoint.endpoint_url != expected_managed_endpoint_url:
                raise ValueError("Storage endpoint configuration changed; retry connection creation")
            probe.storage_endpoint = endpoint
        iam_options = resolve_connection_iam_options(probe)
        managed_endpoint_url = probe.storage_endpoint.endpoint_url if probe.storage_endpoint else None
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
        if row.storage_endpoint_id is not None:
            endpoint = self.db.scalar(
                select(StorageEndpoint)
                .where(StorageEndpoint.id == row.storage_endpoint_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if endpoint is None:
                raise StorageEndpointNotFoundError("Storage endpoint not found")
            row.storage_endpoint = endpoint
            if (
                endpoint.endpoint_url != plan.managed_endpoint_url
                or resolve_connection_iam_options(row) != plan.iam_options
            ):
                raise ValueError("Storage endpoint configuration changed; retry connection creation")
        self._persist_created_connection(
            row,
            list(plan.tags),
            commit=False,
            refresh_capabilities=False,
        )
        return int(row.id)

    def ensure_prepared_create_name_available(self, plan: S3ConnectionCreatePlan) -> None:
        self._ensure_connection_name_available(
            plan.values["created_by_user_id"], plan.values["name"], plan.values["is_shared"],
        )

    def _new_connection_row(
        self,
        created_by_user_id: int,
        payload: S3ConnectionCreationPayload,
        *,
        enforce_manual_endpoint_policy: bool,
        is_shared: bool,
        access_manager: bool,
        access_browser: bool,
    ) -> DBS3Connection:
        return DBS3Connection(
            **self._new_connection_values(
                created_by_user_id,
                payload,
                enforce_manual_endpoint_policy=enforce_manual_endpoint_policy,
                is_shared=is_shared,
                access_manager=access_manager,
                access_browser=access_browser,
            )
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

    def _persist_created_connection(
        self,
        row: DBS3Connection,
        tags: object,
        *,
        commit: bool,
        refresh_capabilities: bool = True,
    ) -> None:
        conflict_key = (row.created_by_user_id, row.name, row.is_shared)
        with self._write_transaction(
            commit=commit,
            name_conflict_key=(*conflict_key, None),
        ):
            self._ensure_connection_name_available(*conflict_key)
            self.db.add(row)
            self.db.flush()
            self.tags.replace_connection_tags(row, tags)
            if refresh_capabilities:
                self._refresh_detected_capabilities(row)
            if not commit:
                self.db.flush()
        if commit:
            self.db.refresh(row)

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
        if requested_name is None or requested_name == row.name:
            return None
        return (
            row.created_by_user_id,
            requested_name,
            row.is_shared,
            row.id,
        )

    def update(self, user_id: int, connection_id: int, payload: S3ConnectionUpdate) -> S3Connection:
        row = self.queries.get_owned(user_id, connection_id)
        payload_data = payload.model_dump(exclude_unset=True)
        self._validate_private_update_mutability(row, payload_data)
        endpoint_plan = self._plan_private_endpoint_update(row, payload, payload_data)
        name_conflict_key = self._update_name_conflict_key(
            row,
            payload.name if "name" in payload_data else None,
        )
        if name_conflict_key is not None:
            self._ensure_connection_name_available(*name_conflict_key)
        with self._write_transaction(
            commit=True,
            name_conflict_key=name_conflict_key,
        ):
            should_probe_iam = self._apply_private_update(
                row,
                payload,
                payload_data,
                endpoint_plan=endpoint_plan,
            )
            if should_probe_iam:
                self._refresh_detected_capabilities(row)
            row.updated_at = utcnow()
        self.db.refresh(row)
        return self.queries.serialize(row)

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
    ) -> bool:
        if "name" in payload_data:
            row.name = payload.name
        if "is_active" in payload_data:
            row.is_active = payload.is_active
        should_probe_iam, endpoint_changed, access_key_changed = (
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
        return should_probe_iam

    def _apply_private_endpoint_credentials(
        self,
        row: DBS3Connection,
        payload: S3ConnectionUpdate,
        payload_data: dict[str, Any],
        *,
        endpoint_plan: Optional[S3ConnectionEndpointPlan],
    ) -> tuple[bool, bool, bool]:
        endpoint_changed = endpoint_plan is not None and not endpoint_plan.matches(row)
        should_probe_iam = False
        if endpoint_plan is not None:
            endpoint_plan.apply(row)
            should_probe_iam = bool(_CAPABILITY_PROBE_FIELDS & payload_data.keys())
        access_key_changed = (
            "access_key_id" in payload_data
            and row.access_key_id != payload.access_key_id
        )
        if "access_key_id" in payload_data:
            row.access_key_id = payload.access_key_id
            should_probe_iam = True
        if "secret_access_key" in payload_data:
            row.secret_access_key = payload.secret_access_key
            should_probe_iam = True
        return should_probe_iam, endpoint_changed, access_key_changed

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
        endpoint_plan = None
        if S3_CONNECTION_ENDPOINT_FIELDS & fields_set:
            endpoint_plan = self.endpoint_planner.plan(
                row,
                payload,
                enforce_manual_endpoint_policy=False,
            )
        return S3ConnectionAdminUpdatePlan(
            endpoint=endpoint_plan,
            rgw_identity=S3ConnectionRgwIdentityPlan.from_update(row, payload),
            associations=self.associations.prepare_update(row.id, payload),
        )

    def _delete_entry(self, row: DBS3Connection) -> None:
        context_id = f"conn-{row.id}"
        purge = ResourceDeletionPurgeService(self.db)
        try:
            purge.validate_execution_context_cleanup(context_id)
        except ValueError as exc:
            raise S3ConnectionConflictError(str(exc)) from exc
        domain_kind, _owner_user_id = self.tags.resolve_connection_domain(row)
        with self._write_transaction(commit=True):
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

    def _refresh_detected_capabilities(self, row: DBS3Connection) -> None:
        refresh_connection_detected_capabilities(row)

    def touch_usage(self, row: DBS3Connection) -> None:
        now = utcnow()
        with self._write_transaction(commit=True):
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
