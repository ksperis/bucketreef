# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import logging
from typing import Optional
from uuid import uuid4

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db_transactions import (
    acquire_sqlite_write_transaction,
    commit_or_rollback,
    rollback_on_error,
    run_replayable_db_unit,
)
from app.core.domain_errors import StorageEndpointNotFoundError
from app.core.domain_enums import (
    MANAGED_SERVICE_IDENTITY_KINDS,
    SERVICE_IDENTITY_KINDS,
    StorageProvider,
)
from app.db import S3Account, S3Connection, S3User, StorageEndpoint, User
from app.models.storage_endpoint import (
    StorageEndpointFeatureDetectionRequest,
    StorageEndpointFeatureDetectionResult,
    StorageEndpoint as StorageEndpointSchema,
    StorageEndpointCreate,
    StorageEndpointTagsUpdate,
    StorageEndpointUpdate,
)
from app.services.resource_deletion_purge_service import ResourceDeletionPurgeService
from app.services.rgw_admin import get_rgw_admin_client
from app.services.storage_endpoint_feature_detection import (
    StorageEndpointFeatureDetector,
)
from app.services.storage_endpoint_query_service import StorageEndpointQueryService
from app.services.storage_endpoint_repository import StorageEndpointRepository
from app.services.storage_allocation_guards import endpoint_has_allocations, require_unchanged_allocation_backend
from app.services.endpoint_service_identity_reconciliation_policy import (
    needs_startup_reconciliation,
)
from app.services.deployment_configuration_state import (
    get_deployment_configuration,
    lock_deployment_configuration,
    require_editable_storage_endpoints,
    deployment_configuration_operation,
)
from app.services.storage_endpoint_normalization import (
    NormalizedEndpointState,
    normalize_storage_endpoint_state,
    normalize_storage_endpoint_update,
)
from app.services.storage_endpoint_state import apply_storage_endpoint_state
from app.services.storage_endpoint_uniqueness import (
    ensure_unique_storage_endpoint_name,
    ensure_unique_storage_endpoint_url,
)
from app.services.tags_service import TagsService
from app.utils.tagging import (
    TAG_DOMAIN_BUCKET_UI_CEPH_ADMIN,
    TAG_DOMAIN_BUCKET_UI_STORAGE_OPS,
    TAG_DOMAIN_ENDPOINT,
)
from app.utils.s3_endpoint import configured_s3_endpoint
from app.utils.storage_endpoint_features import (
    normalize_seed_features_config,
)

logger = logging.getLogger(__name__)
settings = get_settings()

class StorageEndpointsService:
    def __init__(self, db: Session, *, actor: User | None = None) -> None:
        self.db = db
        self.actor = actor
        self.repository = StorageEndpointRepository(db)
        self.tags = TagsService(db)
        self.query = StorageEndpointQueryService(
            db,
            repository=self.repository,
            tags=self.tags,
            admin_client_factory=get_rgw_admin_client,
        )

    def deployment_manages_endpoints(self) -> bool:
        state = get_deployment_configuration(self.db)
        return state is not None and state.storage_endpoints_managed

    def _require_editable_inventory(self) -> None:
        require_editable_storage_endpoints(get_deployment_configuration(self.db))

    def _resolve_actor(self, actor: User | None) -> User | None:
        return actor if actor is not None else self.actor

    def detect_features(
        self,
        payload: StorageEndpointFeatureDetectionRequest,
    ) -> StorageEndpointFeatureDetectionResult:
        return StorageEndpointFeatureDetector(
            self.db,
            get_rgw_admin_client,
        ).detect(payload)

    def reconcile_persisted_identities(self) -> None:
        from app.core.runtime_surfaces import endpoint_identity_management_enabled
        from app.services.endpoint_service_identities import EndpointServiceIdentityService
        if not endpoint_identity_management_enabled(settings):
            return
        identities = EndpointServiceIdentityService(self.db, actor=self.actor)
        for endpoint in self.db.scalars(
            select(StorageEndpoint).where(StorageEndpoint.provider == "ceph")
        ).all():
            if not needs_startup_reconciliation(endpoint):
                continue
            try:
                identities.reconcile(endpoint)
            except ValueError:
                self.db.rollback()
                logger.info("Endpoint %s identity reconciliation deferred; retry from endpoint settings.", endpoint.id)

    def update_endpoint_tags(self, endpoint_id: int, payload: StorageEndpointTagsUpdate) -> StorageEndpointSchema:
        def update_once(write_db: Session) -> int:
            endpoint = StorageEndpointRepository(write_db).get(endpoint_id)
            TagsService(write_db).replace_storage_endpoint_tags(endpoint, payload.tags)
            return int(endpoint.id)

        persisted_id = run_replayable_db_unit(self.db, update_once)
        endpoint = self.db.get(StorageEndpoint, persisted_id, populate_existing=True)
        if endpoint is None:  # pragma: no cover - defensive consistency check
            raise StorageEndpointNotFoundError("Endpoint not found.")
        return self.query.serialize_endpoint(endpoint)

    def _commit_endpoint(self, endpoint: StorageEndpoint) -> None:
        commit_or_rollback(self.db)
        self.db.refresh(endpoint)

    def _acquire_endpoint_write_transaction(self, endpoint_id: int) -> bool:
        def acquire_once(write_db: Session) -> bool:
            changed = write_db.execute(
                text("UPDATE storage_endpoints SET id = id WHERE id = :endpoint_id"),
                {"endpoint_id": endpoint_id},
            ).rowcount
            if changed != 1:
                raise StorageEndpointNotFoundError("Endpoint not found.")
            return True

        return acquire_sqlite_write_transaction(self.db, acquire_once) is True

    def _prepare_endpoint_update(
        self,
        endpoint_id: int,
        payload: StorageEndpointUpdate,
    ) -> tuple[StorageEndpoint, NormalizedEndpointState]:
        self._require_editable_inventory()
        endpoint = self.repository.get(endpoint_id)
        if not endpoint.is_editable:
            raise ValueError("This endpoint is protected and cannot be edited.")
        state = normalize_storage_endpoint_update(endpoint, payload)
        require_unchanged_allocation_backend(self.db, endpoint, state)
        ensure_unique_storage_endpoint_name(
            self.db,
            state.name,
            exclude_id=endpoint.id,
        )
        ensure_unique_storage_endpoint_url(
            self.db,
            state.endpoint_url,
            exclude_id=endpoint.id,
        )
        return endpoint, state

    def _ensure_endpoint_deletable(self, endpoint: StorageEndpoint) -> None:
        self._require_editable_inventory()
        if not endpoint.is_editable:
            raise ValueError("This endpoint is protected and cannot be deleted.")
        if endpoint_has_allocations(self.db, endpoint.id):
            raise ValueError("Cannot delete a storage backend while allocations reference it.")
        linked_accounts = self.db.scalar(
            select(func.count())
            .select_from(S3Account)
            .where(S3Account.storage_endpoint_id == endpoint.id)
        )
        linked_users = self.db.scalar(
            select(func.count())
            .select_from(S3User)
            .where(S3User.storage_endpoint_id == endpoint.id)
        )
        linked_connections = self.db.scalar(
            select(func.count())
            .select_from(S3Connection)
            .where(S3Connection.storage_endpoint_id == endpoint.id)
        )
        if any((linked_accounts, linked_users, linked_connections)):
            raise ValueError(
                "Unable to delete this endpoint: "
                f"accounts={linked_accounts}, users={linked_users}, "
                f"connections={linked_connections}."
            )
        if any(
            intent.key_type
            not in ("endpoint_runtime", "endpoint_supervision", "ceph_admin")
            for intent in endpoint.key_rotation_intents
        ):
            raise ValueError("Finish pending key rotations before deleting the endpoint.")

    def create_endpoint(
        self,
        payload: StorageEndpointCreate,
        *,
        actor: User | None = None,
    ) -> StorageEndpointSchema:
        self._require_editable_inventory()
        state = normalize_storage_endpoint_state(payload)
        identity_namespace = uuid4().hex

        def create_once(write_db: Session) -> int:
            require_editable_storage_endpoints(lock_deployment_configuration(write_db))
            ensure_unique_storage_endpoint_name(write_db, state.name)
            ensure_unique_storage_endpoint_url(write_db, state.endpoint_url)
            endpoint = StorageEndpoint(
                name=state.name,
                endpoint_url=state.endpoint_url,
                identity_namespace=identity_namespace,
            )
            apply_storage_endpoint_state(endpoint, state)
            endpoint.is_default = False
            endpoint.is_editable = True
            write_db.add(endpoint)
            write_db.flush()
            return int(endpoint.id)

        # Durable endpoint IDs are required before any remote validation or provisioning.
        endpoint_id = run_replayable_db_unit(self.db, create_once)
        endpoint = self.db.get(StorageEndpoint, endpoint_id, populate_existing=True)
        if endpoint is None:  # pragma: no cover - defensive consistency check
            raise StorageEndpointNotFoundError("Endpoint not found.")
        if endpoint.provider == "ceph":
            from app.services.endpoint_service_identities import EndpointServiceIdentityService
            EndpointServiceIdentityService(
                self.db,
                actor=self._resolve_actor(actor),
            ).reconcile(
                endpoint,
                provision_unprovisioned=False,
            )
        return self.query.serialize_endpoint(endpoint)

    def update_endpoint(
        self,
        endpoint_id: int,
        payload: StorageEndpointUpdate,
        *,
        actor: User | None = None,
    ) -> StorageEndpointSchema:
        with deployment_configuration_operation(self.db):
            self._require_editable_inventory()
            endpoint = self.repository.get(endpoint_id)
            if not endpoint.is_editable:
                raise ValueError("This endpoint is protected and cannot be edited.")
            from app.services.endpoint_service_identities import EndpointServiceIdentityService
            identities = EndpointServiceIdentityService(
                self.db,
                actor=self._resolve_actor(actor),
            )
            lease, handle = identities.lease(endpoint)
            try:
                # lease() refreshes the target. SQLite additionally becomes the writer
                # before any identity workflow can perform external side effects.
                self._acquire_endpoint_write_transaction(endpoint_id)
                endpoint, state = self._prepare_endpoint_update(endpoint_id, payload)
                revoked_kinds: list[str] = []
                if state.service_identity_mode == "external" or state.provider != StorageProvider.CEPH:
                    for kind in MANAGED_SERVICE_IDENTITY_KINDS:
                        identity = endpoint.service_identity(kind)
                        if identity is not None and identity.mode == "managed":
                            if not identities.revoke(endpoint, kind):
                                raise ValueError("Managed identity revocation is pending; retry before changing identity mode.")
                            revoked_kinds.append(kind)
                if state.provider != StorageProvider.CEPH and not identities.revoke(endpoint, "ceph_admin"):
                    raise ValueError("Ceph Admin revocation is pending; retry before changing provider.")

                # A revoke can commit its local revocation checkpoint before RGW I/O.
                # Re-acquire SQLite write intent and revalidate the latest endpoint
                # state before persisting the non-replayable workflow result.
                if self._acquire_endpoint_write_transaction(endpoint_id):
                    endpoint, state = self._prepare_endpoint_update(endpoint_id, payload)
                for kind in revoked_kinds:
                    identity = endpoint.service_identity(kind)
                    if identity is not None:
                        identity.mode = "external"
                apply_storage_endpoint_state(endpoint, state)
                self._commit_endpoint(endpoint)
                if endpoint.provider == "ceph":
                    identities.reconcile(
                        endpoint,
                        locked=True,
                        provision_unprovisioned=False,
                    )
            finally:
                lease.release(handle)
            return self.query.serialize_endpoint(endpoint)

    def reconcile_identities(
        self,
        endpoint_id: int,
        *,
        actor: User | None = None,
    ) -> StorageEndpointSchema:
        from app.services.endpoint_service_identities import EndpointServiceIdentityService
        endpoint = self.repository.get(endpoint_id)
        EndpointServiceIdentityService(
            self.db,
            actor=self._resolve_actor(actor),
        ).reconcile(
            endpoint,
            provision_unprovisioned=True,
        )
        return self.query.serialize_endpoint(endpoint)

    def delete_endpoint(self, endpoint_id: int) -> None:
        with deployment_configuration_operation(self.db):
            self._require_editable_inventory()
            endpoint = self.repository.get(endpoint_id)
            if not endpoint.is_editable:
                raise ValueError("This endpoint is protected and cannot be deleted.")
            from app.services.endpoint_service_identities import EndpointServiceIdentityService
            identities = EndpointServiceIdentityService(self.db, actor=self.actor)
            lease, handle = identities.lease(endpoint)
            try:
                with rollback_on_error(self.db):
                    self._acquire_endpoint_write_transaction(endpoint_id)
                    endpoint = self.repository.get(endpoint_id)
                    self._ensure_endpoint_deletable(endpoint)
                    for kind in SERVICE_IDENTITY_KINDS:
                        if not identities.revoke(endpoint, kind):
                            raise ValueError("Managed identity revocation is pending; retry before deleting the endpoint.")

                    # Identity revocation can release the SQLite writer while RGW I/O
                    # runs. Re-acquire it and re-check references before deleting.
                    if self._acquire_endpoint_write_transaction(endpoint_id):
                        endpoint = self.repository.get(endpoint_id)
                        self._ensure_endpoint_deletable(endpoint)
                    ResourceDeletionPurgeService(self.db).purge_endpoint_derived_data(endpoint.id)
                    self.db.delete(endpoint)
                    self.db.flush()
                    self.tags.cleanup_orphan_definitions(domain_kinds=[TAG_DOMAIN_ENDPOINT, TAG_DOMAIN_BUCKET_UI_CEPH_ADMIN, TAG_DOMAIN_BUCKET_UI_STORAGE_OPS])
                    self.db.commit()
            finally:
                lease.release(handle)

    def set_default_endpoint(self, endpoint_id: int) -> StorageEndpointSchema:
        self._require_editable_inventory()
        endpoint = self.repository.get(endpoint_id)
        if endpoint.is_default:
            return self.query.serialize_endpoint(endpoint)

        def set_default_once(write_db: Session) -> int:
            require_editable_storage_endpoints(lock_deployment_configuration(write_db))
            current = StorageEndpointRepository(write_db).get(endpoint_id)
            if not current.is_default:
                write_db.execute(
                    update(StorageEndpoint)
                    .where(
                        StorageEndpoint.is_default.is_(True),
                        StorageEndpoint.id != current.id,
                    )
                    .values(is_default=False)
                    .execution_options(synchronize_session=False)
                )
                current.is_default = True
            return int(current.id)

        persisted_id = run_replayable_db_unit(self.db, set_default_once)
        endpoint = self.db.get(StorageEndpoint, persisted_id, populate_existing=True)
        if endpoint is None:  # pragma: no cover - defensive consistency check
            raise StorageEndpointNotFoundError("Endpoint not found.")
        return self.query.serialize_endpoint(endpoint)

    def _env_endpoint_name(self) -> str:
        candidate = "Default"
        if self.db.scalar(
            select(StorageEndpoint.id).where(StorageEndpoint.name == candidate).limit(1)
        ) is None:
            return candidate
        suffix = self.db.scalar(select(func.count()).select_from(StorageEndpoint)) + 1
        return f"{candidate}-{suffix}"

    def ensure_default_endpoint(self) -> Optional[StorageEndpointSchema]:
        if self.deployment_manages_endpoints():
            return None
        endpoint_url = configured_s3_endpoint()
        if not endpoint_url:
            return None
        if self.db.scalar(select(func.count()).select_from(StorageEndpoint)) > 0:
            return None
        admin_access = settings.seed_rgw_admin_access_key or settings.seed_s3_access_key
        admin_secret = settings.seed_rgw_admin_secret_key or settings.seed_s3_secret_key
        supervision_access = settings.seed_supervision_access_key
        supervision_secret = settings.seed_supervision_secret_key
        provider = (
            StorageProvider.CEPH if admin_access and admin_secret else StorageProvider.OTHER
        )
        state = normalize_storage_endpoint_state(
            StorageEndpointCreate(
                name=self._env_endpoint_name(),
                endpoint_url=endpoint_url,
                region=settings.seed_s3_region,
                force_path_style=False,
                verify_tls=True,
                provider=provider,
                admin_access_key=admin_access,
                admin_secret_key=admin_secret,
                service_identity_mode=settings.seed_service_identity_mode,
                runtime_access_key=settings.seed_runtime_access_key,
                runtime_secret_key=settings.seed_runtime_secret_key,
                supervision_access_key=supervision_access,
                supervision_secret_key=supervision_secret,
                features=(
                    normalize_seed_features_config(
                        provider,
                        settings.seed_s3_endpoint_features,
                        settings.seed_s3_region,
                    )
                    if settings.seed_s3_endpoint_features
                    else None
                ),
            )
        )
        identity_namespace = uuid4().hex

        def create_default_once(write_db: Session) -> int | None:
            if lock_deployment_configuration(write_db).storage_endpoints_managed:
                return None
            if write_db.scalar(select(func.count()).select_from(StorageEndpoint)) > 0:
                return None
            entry = StorageEndpoint(
                name=state.name,
                endpoint_url=state.endpoint_url,
                identity_namespace=identity_namespace,
                is_default=True,
                is_editable=True,
            )
            apply_storage_endpoint_state(entry, state)
            write_db.add(entry)
            write_db.flush()
            return int(entry.id)

        entry_id = run_replayable_db_unit(self.db, create_default_once)
        if entry_id is None:
            return None
        entry = self.db.get(StorageEndpoint, entry_id, populate_existing=True)
        if entry is None:  # pragma: no cover - defensive consistency check
            raise StorageEndpointNotFoundError("Endpoint not found.")
        from app.core.runtime_surfaces import endpoint_identity_management_enabled
        if endpoint_identity_management_enabled(settings) and entry.admin_access_key and entry.admin_secret_key:
            self.reconcile_identities(entry.id)
        return self.query.serialize_endpoint(entry)
