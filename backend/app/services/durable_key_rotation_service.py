# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Persist rotation intent before RGW writes and retire only validated keys."""
from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.domain_enums import (
    MANAGED_SERVICE_IDENTITY_KINDS,
    SERVICE_IDENTITY_ROTATION_KEY_TYPES,
)
from app.core.db_transactions import run_replayable_db_unit
from app.db import (
    EndpointServiceIdentity,
    KeyRotationIntent,
    ManagedPrivateAccess,
    S3Account,
    S3User,
    StorageEndpoint,
    User,
)
from app.services.audit_service import AuditService
from app.services.endpoint_service_identity_validation import ManagedIdentityKeyDriftError
from app.services.key_rotation_intent_queries import pending_rotation
from app.services.rgw_admin import RGWAdminClient, RGWAdminError, get_rgw_admin_client
from app.utils.rgw_payloads import extract_rgw_user_caps, require_rgw_user_identity
from app.services.rgw_admin_identity import classify_rgw_credential_failure
from app.services.rgw_user_key_parser import RgwUserKeyParser
from app.utils.storage_endpoint_features import resolve_rgw_admin_api_endpoint, resolve_feature_flags
from app.utils.time import utcnow

if TYPE_CHECKING:
    from app.services.endpoint_service_identities import EndpointServiceIdentityService

IDENTITY_TYPES = {
    key_type: kind
    for kind, key_type in SERVICE_IDENTITY_ROTATION_KEY_TYPES.items()
}
SERVICE_TYPES = {
    key_type: kind
    for key_type, kind in IDENTITY_TYPES.items()
    if kind in MANAGED_SERVICE_IDENTITY_KINDS
}
ROTATION_TYPES = (*IDENTITY_TYPES, "endpoint_admin", "account", "s3_user", "managed_private_access")
RotationTarget = EndpointServiceIdentity | S3Account | S3User | StorageEndpoint | ManagedPrivateAccess


class ReplacementValidationError(ValueError):
    pass


class DurableKeyRotationService:
    def __init__(
        self,
        db: Session,
        *,
        actor: User | None = None,
        identity_service: EndpointServiceIdentityService | None = None,
    ) -> None:
        from app.services.endpoint_service_identities import EndpointServiceIdentityService

        self.db, self.actor = db, actor
        self.identities = identity_service or EndpointServiceIdentityService(db, actor=actor)
        self.identity_validation = self.identities.validation

    def _audit_checkpoint(
        self,
        *,
        endpoint_id: int,
        key_type: str,
        target_id: int,
        actor_email: str,
        phase: str,
        action: str,
    ) -> None:
        AuditService(self.db).record_action(
            user=self.actor,
            user_email=actor_email if self.actor is None else None,
            scope="admin",
            action=f"key_rotation.{action}",
            entity_type="storage_endpoint",
            entity_id=str(endpoint_id),
            metadata={
                "endpoint_id": endpoint_id,
                "key_type": key_type,
                "target_id": target_id,
                "account_id": target_id if key_type == "account" else None,
                "executor": "admin_ops",
                "workflow": "key-rotation",
                "phase": phase,
            },
        )

    @staticmethod
    def _target_model(key_type: str):
        if key_type in IDENTITY_TYPES:
            return EndpointServiceIdentity
        if key_type == "account":
            return S3Account
        if key_type == "s3_user":
            return S3User
        if key_type == "managed_private_access":
            return ManagedPrivateAccess
        return StorageEndpoint

    @classmethod
    def _target_from_db(
        cls,
        db: Session,
        endpoint_id: int,
        key_type: str,
        target_id: int,
        *,
        populate_existing: bool = False,
    ) -> RotationTarget:
        model = cls._target_model(key_type)
        target = db.get(model, target_id, populate_existing=populate_existing)
        if isinstance(target, ManagedPrivateAccess):
            connection = target.connection
            sources = {"account": S3Account, "s3_user": S3User}
            source_model = sources.get(target.source_context_type)
            source = db.get(source_model, target.source_context_id) if source_model else None
            if (
                target.state != "active" or target.key_state is not None
                or connection is None or connection.remediation_required or not connection.server_managed
                or connection.is_shared or connection.created_by_user_id != target.owner_user_id
                or connection.storage_endpoint_id != endpoint_id or source is None
                or source.storage_endpoint_id != endpoint_id or target.access_key_id != connection.access_key_id
            ):
                raise ValueError("Managed access credentials no longer match their persisted native source.")
            return target
        owner_endpoint_id = (
            target.id
            if isinstance(target, StorageEndpoint)
            else target.endpoint_id
            if isinstance(target, EndpointServiceIdentity)
            else target.storage_endpoint_id
            if target is not None
            else None
        )
        if target is None or owner_endpoint_id != endpoint_id:
            raise ValueError("Rotation target no longer belongs to this endpoint.")
        if key_type in SERVICE_TYPES and (
            target.kind != SERVICE_TYPES[key_type] or target.mode != "managed"
        ):
            raise ValueError("Only managed service identities can be rotated.")
        if key_type == "ceph_admin" and (
            target.kind != "ceph_admin" or target.mode != "external"
        ):
            raise ValueError("Ceph Admin rotation requires the configured external identity.")
        return target

    def _target(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target_id: int,
    ) -> RotationTarget:
        return self._target_from_db(
            self.db,
            endpoint.id,
            key_type,
            target_id,
            populate_existing=True,
        )

    @staticmethod
    def _credentials(target: RotationTarget) -> tuple[str | None, str | None]:
        if isinstance(target, ManagedPrivateAccess):
            return target.connection.access_key_id, target.connection.secret_access_key
        if isinstance(target, EndpointServiceIdentity):
            return target.access_key, target.secret_key
        if isinstance(target, StorageEndpoint):
            return target.admin_access_key, target.admin_secret_key
        return target.rgw_access_key, target.rgw_secret_key

    @staticmethod
    def _replace_credentials(target: RotationTarget, access_key: str, secret_key: str) -> None:
        if isinstance(target, ManagedPrivateAccess):
            target.connection.access_key_id = access_key
            target.connection.secret_access_key = secret_key
            target.access_key_id = access_key
        elif isinstance(target, EndpointServiceIdentity):
            target.access_key = access_key
            target.secret_key = secret_key
        elif isinstance(target, StorageEndpoint):
            target.admin_access_key = access_key
            target.admin_secret_key = secret_key
        else:
            target.rgw_access_key = access_key
            target.rgw_secret_key = secret_key

    @staticmethod
    def _principal_hint(target: RotationTarget) -> tuple[str | None, str | None]:
        if isinstance(target, EndpointServiceIdentity):
            return target.rgw_uid, None
        if isinstance(target, S3Account):
            return target.rgw_user_uid, target.rgw_tenant
        if isinstance(target, S3User):
            return target.rgw_user_uid, target.rgw_tenant
        return None, None

    @staticmethod
    def _require_confirmed_replacement_key(
        admin: RGWAdminClient,
        payload: object,
        access: str,
        secret: str,
    ) -> None:
        raw_keys = admin.extract_keys(payload)
        entries = RgwUserKeyParser.to_access_keys(
            raw_keys,
            ui_managed_access_key=None,
        )
        key = next((key for key in entries if key.access_key_id == access), None)
        pair = next((item for item in raw_keys if item.get("access_key") == access), None)
        if key is None or not key.is_active or pair is None or pair.get("secret_key") != secret:
            raise ReplacementValidationError(
                "RGW did not confirm an active replacement key for the expected principal."
            )

    def _validate_identity_replacement(
        self,
        endpoint: StorageEndpoint,
        target: EndpointServiceIdentity,
        payload: object,
        access: str,
        secret: str,
        *,
        validate_managed_keys: bool,
        denied_message: str,
    ) -> None:
        try:
            self.identity_validation.validate_payload(target.kind, payload)
            if validate_managed_keys:
                self.identity_validation.validate_managed_keys(target, payload)
            self.identity_validation.functional_check(
                endpoint,
                kind=target.kind,
                rgw_uid=target.rgw_uid,
                access_key=access,
                secret_key=secret,
            )
        except ValueError as exc:
            raise ReplacementValidationError(str(exc)) from exc
        except RGWAdminError as exc:
            if classify_rgw_credential_failure(exc) == "denied":
                raise ReplacementValidationError(denied_message) from exc
            raise

    @staticmethod
    def _validate_endpoint_admin_replacement(
        endpoint: StorageEndpoint,
        access: str,
        secret: str,
    ) -> None:
        from app.services.storage_endpoint_admin_permissions import admin_ops_permissions_from_caps

        client = get_rgw_admin_client(
            access_key=access,
            secret_key=secret,
            endpoint=resolve_rgw_admin_api_endpoint(endpoint),
            region=endpoint.region,
            verify_tls=endpoint.verify_tls,
        )
        checked = client.get_user_by_access_key(access, allow_not_found=True)
        permissions = admin_ops_permissions_from_caps(extract_rgw_user_caps(checked))
        if not (
            permissions.users_read
            and permissions.accounts_read
            and permissions.users_write
        ):
            raise ValueError("Replacement Admin Ops key lacks required rotation permissions.")

    def _validate(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target: RotationTarget,
        admin: RGWAdminClient,
        payload: object,
        access: str,
        secret: str,
    ) -> None:
        if isinstance(target, (S3Account, S3User)):
            require_rgw_user_identity(payload, target.rgw_user_uid, target.rgw_tenant)
        self._require_confirmed_replacement_key(admin, payload, access, secret)
        if key_type in SERVICE_TYPES:
            self._validate_identity_replacement(
                endpoint,
                target,
                payload,
                access,
                secret,
                validate_managed_keys=True,
                denied_message="Replacement service key was rejected by RGW.",
            )
        elif key_type == "ceph_admin":
            self._validate_identity_replacement(
                endpoint,
                target,
                payload,
                access,
                secret,
                validate_managed_keys=False,
                denied_message="Replacement Ceph Admin key was rejected by RGW.",
            )
        elif key_type == "endpoint_admin":
            self._validate_endpoint_admin_replacement(endpoint, access, secret)

    def _resolve_rotation_principal(
        self,
        admin: RGWAdminClient,
        key_type: str,
        target: RotationTarget,
        old_access: str,
    ) -> tuple[str, str | None]:
        from app.services.key_rotation_rgw import RgwAccessKeyRotator

        if isinstance(target, ManagedPrivateAccess) and target.source_context_type == "s3_user":
            source = self.db.get(S3User, target.source_context_id)
            if source is None:
                raise ValueError("Managed RGW User no longer exists.")
            return source.rgw_user_uid, source.rgw_tenant or None
        uid, preferred_tenant = self._principal_hint(target)
        if uid is None:
            return RgwAccessKeyRotator().resolve_identity_from_access_key(
                admin,
                old_access,
            )
        if isinstance(target, (S3Account, S3User)):
            return uid, preferred_tenant or None
        if key_type in SERVICE_TYPES:
            return uid, None

        tenant = RgwAccessKeyRotator().detect_user_tenant(
            admin,
            uid=uid,
            preferred_tenant=preferred_tenant,
        )
        return uid, tenant

    @staticmethod
    def _load_rotation_principal(
        admin: RGWAdminClient,
        target: RotationTarget,
        uid: str,
        tenant: str | None,
        *,
        allow_not_found: bool = False,
    ) -> tuple[dict[str, str | None], object]:
        kwargs = {"tenant": tenant} if tenant else {}
        payload = admin.get_user(uid, allow_not_found=allow_not_found, **kwargs)
        if isinstance(target, (S3Account, S3User, ManagedPrivateAccess)):
            require_rgw_user_identity(payload, uid, tenant or "")
        return kwargs, payload

    def _validate_owned_managed_identity(
        self,
        target: RotationTarget,
        payload: object,
    ) -> None:
        if not self.identity_validation.owns(target, payload):
            raise ReplacementValidationError(
                "Cannot rotate an identity without ownership proof."
            )
        self.identity_validation.validate_managed_keys(target, payload)

    def _validate_service_rotation_ownership(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target: RotationTarget,
        payload: object,
    ) -> None:
        if key_type not in SERVICE_TYPES:
            return
        provenance = (
            f"{self.identities.installation_id()}:{endpoint.identity_namespace}"
        )
        if target.provenance != provenance:
            raise ReplacementValidationError(
                "Cannot rotate an identity without ownership proof."
            )
        self._validate_owned_managed_identity(target, payload)

    @staticmethod
    def _require_current_access_key(
        admin: RGWAdminClient,
        payload: object,
        old_access: str,
    ) -> None:
        if any(
            item.get("access_key") == old_access
            for item in admin.extract_keys(payload)
        ):
            return
        raise ValueError("Current key does not belong to the expected principal.")

    def _prepare_intent(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target: RotationTarget,
        admin: RGWAdminClient,
        *,
        deactivate_only: bool,
    ) -> KeyRotationIntent:
        old_access, old_secret = self._credentials(target)
        if not old_access or not old_secret:
            raise ValueError("Rotation credentials are not configured.")

        uid, tenant = self._resolve_rotation_principal(
            admin,
            key_type,
            target,
            old_access,
        )
        _, payload = self._load_rotation_principal(
            admin,
            target,
            uid,
            tenant,
            allow_not_found=True,
        )
        self._validate_service_rotation_ownership(
            endpoint,
            key_type,
            target,
            payload,
        )
        self._require_current_access_key(admin, payload, old_access)

        endpoint_id = endpoint.id
        target_id = target.id
        actor_email = self.actor.email if self.actor else "system"
        prepared_at = utcnow()
        intent_values = {
            "endpoint_id": endpoint_id,
            "key_type": key_type,
            "target_id": target_id,
            "rgw_uid": uid,
            "tenant": tenant,
            "rgw_endpoint": resolve_rgw_admin_api_endpoint(endpoint),
            "old_access_key": old_access,
            "new_access_key": secrets.token_hex(10).upper(),
            "new_secret_key": secrets.token_urlsafe(32),
            "deactivate_only": deactivate_only,
            "phase": "prepared",
            "actor_email": actor_email,
            "created_at": prepared_at,
            "updated_at": prepared_at,
        }

        def persist_prepared(write_db: Session) -> int:
            if key_type == "managed_private_access":
                current = write_db.get(
                    ManagedPrivateAccess, target_id, with_for_update=True, populate_existing=True,
                )
                if (current is None or current.state != "active" or current.key_state is not None
                        or current.access_key_id != old_access):
                    raise ValueError("Managed access changed before rotation could start.")
            persisted = KeyRotationIntent(**intent_values)
            write_db.add(persisted)
            write_db.flush()
            return int(persisted.id)

        intent_id = run_replayable_db_unit(self.db, persist_prepared)
        self._audit_checkpoint(
            endpoint_id=endpoint_id,
            key_type=key_type,
            target_id=target_id,
            actor_email=actor_email,
            phase="prepared",
            action="prepared",
        )
        intent = self.db.get(KeyRotationIntent, intent_id, populate_existing=True)
        if intent is None:  # pragma: no cover - defensive consistency check
            raise RuntimeError("Rotation intent could not be reloaded after preparation.")
        return intent

    def _validate_pending_intent(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target: RotationTarget,
        intent: KeyRotationIntent,
        admin: RGWAdminClient,
        *,
        deactivate_only: bool,
    ) -> tuple[dict[str, str], object]:
        self._validate_pending_rotation_target(
            endpoint,
            key_type,
            target,
            intent,
            deactivate_only=deactivate_only,
        )
        kwargs, payload = self._load_rotation_principal(
            admin,
            target,
            intent.rgw_uid,
            intent.tenant,
        )
        if key_type in SERVICE_TYPES:
            self._validate_owned_managed_identity(target, payload)
        return kwargs, payload

    def _validate_pending_rotation_target(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target: RotationTarget,
        intent: KeyRotationIntent,
        *,
        deactivate_only: bool,
    ) -> None:
        if (
            intent.rgw_endpoint != resolve_rgw_admin_api_endpoint(endpoint)
            or intent.deactivate_only != deactivate_only
        ):
            raise ValueError(
                "Resume rotation using its original RGW target and retirement mode."
            )
        expected = (
            intent.new_access_key if intent.phase == "activated" else intent.old_access_key
        )
        if (
            isinstance(target, (S3Account, S3User))
            and target.rgw_user_uid != intent.rgw_uid
        ):
            raise ValueError(
                "Rotation principal changed; restore the original target before retrying."
            )
        if (
            isinstance(target, (S3Account, S3User))
            and target.rgw_tenant != (intent.tenant or "")
        ):
            raise ValueError(
                "Rotation tenant changed; restore the original target before retrying."
            )
        current_access, _ = self._credentials(target)
        if current_access != expected:
            raise ValueError(
                "Rotation target credentials changed; resolve the pending rotation before retrying."
            )
        if key_type in SERVICE_TYPES:
            provenance = (
                f"{self.identities.installation_id()}:{endpoint.identity_namespace}"
            )
            if target.provenance != provenance or target.rgw_uid != intent.rgw_uid:
                raise ReplacementValidationError(
                    "Cannot rotate an identity without ownership proof."
                )

    def _activate_replacement(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target: RotationTarget,
        intent: KeyRotationIntent,
        admin: RGWAdminClient,
        kwargs: dict[str, str | None],
        payload: object,
    ) -> tuple[RGWAdminClient, RotationTarget, KeyRotationIntent]:
        if intent.phase != "prepared":
            return admin, target, intent

        if not any(
            item.get("access_key") == intent.new_access_key
            for item in admin.extract_keys(payload)
        ):
            admin.create_access_key(
                intent.rgw_uid,
                **kwargs,
                access_key=intent.new_access_key,
                secret_key=intent.new_secret_key,
            )
            payload = admin.get_user(intent.rgw_uid, **kwargs)
        self._validate(
            endpoint,
            key_type,
            target,
            admin,
            payload,
            intent.new_access_key,
            intent.new_secret_key,
        )
        endpoint_id = endpoint.id
        target_id = target.id
        intent_id = intent.id
        actor_email = intent.actor_email
        new_access_key = intent.new_access_key
        new_secret_key = intent.new_secret_key

        def persist_activated(write_db: Session) -> None:
            persisted_intent = write_db.get(KeyRotationIntent, intent_id)
            if persisted_intent is None:
                raise ValueError("Pending rotation no longer exists.")
            if (
                persisted_intent.new_access_key != new_access_key
                or persisted_intent.new_secret_key != new_secret_key
            ):
                raise ValueError("Pending rotation candidate changed unexpectedly.")
            persisted_target = self._target_from_db(
                write_db,
                endpoint_id,
                key_type,
                target_id,
            )
            self._replace_credentials(
                persisted_target,
                new_access_key,
                new_secret_key,
            )
            persisted_intent.phase = "activated"
            persisted_intent.last_error = None
            write_db.flush()

        run_replayable_db_unit(self.db, persist_activated)
        self._audit_checkpoint(
            endpoint_id=endpoint_id,
            key_type=key_type,
            target_id=target_id,
            actor_email=actor_email,
            phase="activated",
            action="activated",
        )
        target = self._target_from_db(
            self.db,
            endpoint_id,
            key_type,
            target_id,
            populate_existing=True,
        )
        intent = self.db.get(KeyRotationIntent, intent_id, populate_existing=True)
        if intent is None:  # pragma: no cover - defensive consistency check
            raise RuntimeError("Rotation intent could not be reloaded after activation.")
        if isinstance(target, StorageEndpoint):
            admin = self.identities.client_factory(target)
        return admin, target, intent

    def _retire_previous_key(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target: RotationTarget,
        intent: KeyRotationIntent,
        admin: RGWAdminClient,
        kwargs: dict[str, str | None],
    ) -> tuple[str, str, str]:
        # Every retry must prove the replacement still works before retirement.
        payload = admin.get_user(intent.rgw_uid, **kwargs)
        self._validate(
            endpoint,
            key_type,
            target,
            admin,
            payload,
            intent.new_access_key,
            intent.new_secret_key,
        )
        if any(
            item.get("access_key") == intent.old_access_key
            for item in admin.extract_keys(payload)
        ):
            if intent.deactivate_only:
                admin.set_access_key_status(
                    intent.rgw_uid,
                    intent.old_access_key,
                    enabled=False,
                    **kwargs,
                )
            else:
                admin.delete_access_key(
                    intent.rgw_uid,
                    intent.old_access_key,
                    **kwargs,
                )

        payload = admin.get_user(intent.rgw_uid, **kwargs)
        self._validate(
            endpoint,
            key_type,
            target,
            admin,
            payload,
            intent.new_access_key,
            intent.new_secret_key,
        )
        old = next(
            (
                key
                for key in RgwUserKeyParser.to_access_keys(
                    admin.extract_keys(payload),
                    ui_managed_access_key=None,
                )
                if key.access_key_id == intent.old_access_key
            ),
            None,
        )
        if old is not None and (not intent.deactivate_only or old.is_active):
            raise ValueError("RGW did not confirm retirement of the previous key.")
        return (
            intent.old_access_key,
            intent.new_access_key,
            "disabled" if intent.deactivate_only else "deleted",
        )

    def _record_rotation_failure(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target_id: int,
        exc: BaseException,
    ) -> None:
        self.db.rollback()
        endpoint_id = endpoint.id
        pending_error = (
            "Rotation pending; check credentials, permissions and RGW connectivity, "
            "then retry rotation."
        )
        validation_error = (
            "Service rotation validation failed; check credentials and permissions, "
            "then retry."
        )

        def persist_failure(write_db: Session) -> bool:
            persisted = pending_rotation(write_db, endpoint_id, key_type, target_id)
            if persisted is not None:
                persisted.last_error = pending_error
            if key_type in SERVICE_TYPES and isinstance(exc, ReplacementValidationError):
                persisted_target = write_db.get(EndpointServiceIdentity, target_id)
                if persisted_target is not None:
                    persisted_target.last_error = validation_error
                    persisted_target.status = "error"
            if persisted is not None or (
                key_type in SERVICE_TYPES and isinstance(exc, ReplacementValidationError)
            ):
                write_db.flush()
            return persisted is not None

        run_replayable_db_unit(self.db, persist_failure)
        if key_type not in SERVICE_TYPES:
            return
        target = self.db.get(EndpointServiceIdentity, target_id, populate_existing=True)
        if target is None:
            return
        if isinstance(exc, ManagedIdentityKeyDriftError):
            self.identities.record_key_drift(endpoint, target, exc)
            return

    @staticmethod
    def _validate_rotation_request(key_type: str, *, deactivate_only: bool) -> None:
        if deactivate_only and key_type in SERVICE_TYPES:
            raise ValueError(
                "Managed service identities require deleting previous keys; select delete mode."
            )
        if key_type not in ROTATION_TYPES:
            raise ValueError("Unsupported rotation category.")

    def _load_rotation_context(
        self,
        endpoint_id: int,
        key_type: str,
        target_id: int,
    ) -> tuple[StorageEndpoint, RotationTarget, KeyRotationIntent | None, RGWAdminClient]:
        endpoint = self.db.scalar(
            select(StorageEndpoint)
            .where(StorageEndpoint.id == endpoint_id)
            .execution_options(populate_existing=True)
        )
        if endpoint is None or endpoint.provider != "ceph":
            raise ValueError(
                "Key rotation is only supported for an available Ceph endpoint."
            )

        target = self._target(endpoint, key_type, target_id)
        intent = pending_rotation(self.db, endpoint.id, key_type, target.id)
        if (
            key_type not in IDENTITY_TYPES
            and intent is None
            and not resolve_feature_flags(endpoint).admin_enabled
        ):
            raise ValueError("Admin feature is disabled for this category.")
        if key_type in IDENTITY_TYPES and target.status != "ready" and intent is None:
            raise ValueError("Only ready service identities can be rotated.")

        admin, permissions = self.identities.admin_permissions(endpoint)
        if not permissions.users_write:
            raise ValueError("Key rotation requires Admin Ops users=write.")
        return endpoint, target, intent, admin

    def _complete_rotation(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target: RotationTarget,
        intent: KeyRotationIntent,
    ) -> None:
        endpoint_id = endpoint.id
        target_id = target.id
        intent_id = intent.id
        actor_email = intent.actor_email
        phase = intent.phase
        reconciled_at = utcnow()

        def persist_completed(write_db: Session) -> None:
            persisted_intent = write_db.get(KeyRotationIntent, intent_id)
            if persisted_intent is None:
                raise ValueError("Pending rotation no longer exists.")
            if key_type in IDENTITY_TYPES:
                persisted_target = self._target_from_db(
                    write_db,
                    endpoint_id,
                    key_type,
                    target_id,
                )
                persisted_target.last_error = None
                persisted_target.status = "ready"
                persisted_target.last_reconciled_at = reconciled_at
            write_db.delete(persisted_intent)
            write_db.flush()

        run_replayable_db_unit(self.db, persist_completed)
        self._audit_checkpoint(
            endpoint_id=endpoint_id,
            key_type=key_type,
            target_id=target_id,
            actor_email=actor_email,
            phase=phase,
            action="completed",
        )
        if key_type in IDENTITY_TYPES:
            self._target_from_db(
                self.db,
                endpoint_id,
                key_type,
                target_id,
                populate_existing=True,
            )

    def rotate(
        self,
        endpoint: StorageEndpoint,
        key_type: str,
        target_id: int,
        *,
        deactivate_only: bool = False,
    ) -> tuple[str, str, str]:
        self._validate_rotation_request(key_type, deactivate_only=deactivate_only)
        lease, handle = self.identities.lease(endpoint)
        try:
            endpoint, target, intent, admin = self._load_rotation_context(
                endpoint.id,
                key_type,
                target_id,
            )
            if intent is None:
                intent = self._prepare_intent(
                    endpoint,
                    key_type,
                    target,
                    admin,
                    deactivate_only=deactivate_only,
                )
            kwargs, payload = self._validate_pending_intent(
                endpoint,
                key_type,
                target,
                intent,
                admin,
                deactivate_only=deactivate_only,
            )
            admin, target, intent = self._activate_replacement(
                endpoint,
                key_type,
                target,
                intent,
                admin,
                kwargs,
                payload,
            )
            if isinstance(target, StorageEndpoint):
                endpoint = target
            result = self._retire_previous_key(
                endpoint,
                key_type,
                target,
                intent,
                admin,
                kwargs,
            )
            self._complete_rotation(endpoint, key_type, target, intent)
            return result
        except (ValueError, RGWAdminError, SQLAlchemyError) as exc:
            try:
                self._record_rotation_failure(endpoint, key_type, target_id, exc)
            except SQLAlchemyError:
                raise ValueError("Rotation persistence failed; retry the pending rotation.") from None
            if isinstance(exc, SQLAlchemyError):
                raise ValueError("Rotation persistence failed; retry the pending rotation.") from None
            raise
        except BaseException:
            self.db.rollback()
            raise
        finally:
            lease.release(handle)
