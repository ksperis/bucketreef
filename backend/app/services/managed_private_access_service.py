# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from time import monotonic, sleep

from sqlalchemy.orm import Session

from app.db import ManagedPrivateAccess, S3Account, S3Connection, S3User, User
from app.models.managed_private_access import (
    ManagedInlinePolicy,
    ManagedIAMPrivateAccessRequest,
    ManagedRGWUserPrivateAccessRequest,
)
from app.services.effective_access_service import EffectiveAccessService
from app.services.managed_private_access_audit_service import (
    ManagedPrivateAccessAuditService,
)
from app.services.managed_private_access_cleanup_service import (
    ManagedPrivateAccessCleanupService,
)
from app.services.managed_private_access_compensation_service import (
    ManagedPrivateAccessCompensationService,
)
from app.services.managed_private_access_connection_service import (
    ManagedPrivateAccessConnectionService,
)
from app.services.managed_private_access_credential_service import (
    ManagedPrivateAccessCredentialService,
)
from app.services.managed_private_access_destination_service import (
    ManagedPrivateAccessDestinationService,
)
from app.services.managed_private_access_errors import (
    ManagedPrivateAccessClaimConflict,
    ManagedPrivateAccessConflict,
    ManagedPrivateAccessError,
    ManagedPrivateAccessForbidden,
)
from app.services.managed_private_access_iam_service import (
    ManagedPrivateAccessIAMService,
)
from app.services.managed_private_access_iam_source_service import (
    ManagedPrivateAccessIAMSourceService,
)
from app.services.managed_private_access_lifecycle_service import (
    ManagedPrivateAccessLifecycleService,
)
from app.services.managed_private_access_remote_cleanup_service import (
    ManagedPrivateAccessRemoteCleanupService,
)
from app.services.managed_private_access_rgw_user_source_service import (
    ManagedPrivateAccessRGWUserSourceService,
)
from app.services.managed_private_access_state_service import (
    ManagedPrivateAccessStateService,
)
from app.services.managed_private_access_sources import ManagedPrivateAccessSource
from app.services.personal_key_service import PersonalKeyService
from app.services.s3_execution_context import S3ExecutionContext
from app.utils.time import utcnow


BROWSER_PROVISIONING_WAIT_SECONDS = 5.0
BROWSER_PROVISIONING_POLL_SECONDS = 0.1


class ManagedPrivateAccessService:
    """Orchestrate remote credentials and a private connection as a durable saga."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.access = EffectiveAccessService(db)
        self.iam_sources = ManagedPrivateAccessIAMSourceService()
        self.rgw_user_sources = ManagedPrivateAccessRGWUserSourceService()
        self.destinations = ManagedPrivateAccessDestinationService(db)
        self.audit = ManagedPrivateAccessAuditService(db)
        state = ManagedPrivateAccessStateService(db)
        self.iam = ManagedPrivateAccessIAMService(db, access=self.access)
        self.personal_keys = PersonalKeyService(db, self.iam)
        self.credentials = ManagedPrivateAccessCredentialService(db, state=state)
        self.connection = ManagedPrivateAccessConnectionService(
            db,
            audit=self.audit,
        )
        remote_cleanup = ManagedPrivateAccessRemoteCleanupService(
            db,
            iam=self.iam,
            state=state,
        )
        self.lifecycle = ManagedPrivateAccessLifecycleService(
            db,
            audit=self.audit,
            state=state,
        )
        self.cleanup = ManagedPrivateAccessCleanupService(
            db,
            iam=self.iam,
            audit=self.audit,
            state=state,
            remote=remote_cleanup,
        )
        self.compensation = ManagedPrivateAccessCompensationService(
            db,
            audit=self.audit,
            state=state,
            remote=remote_cleanup,
        )

    def _provision_iam(self, user, source, iam, payload):
        destination = self.destinations.resolve(source)
        provisioning = self.lifecycle.start(user, source)
        try:
            access_key_id, secret_access_key = self.credentials.provision_iam(
                provisioning,
                iam,
                payload,
                username=source.iam_username or "",
            )
            return self.connection.activate(
                user=user,
                provisioning=provisioning,
                destination=destination,
                payload=payload,
                access_key_id=access_key_id,
                secret_access_key=secret_access_key,
            )
        except ManagedPrivateAccessConflict:
            self.audit.record(
                user,
                provisioning,
                "managed_private_access.provision.failure",
                status="failure",
                message="Deterministic IAM principal conflict",
            )
            raise
        except Exception as exc:
            self.compensation.handle_iam_provisioning_failure(
                user=user,
                provisioning_id=provisioning.id,
                iam=iam,
                exc=exc,
            )
            raise ManagedPrivateAccessError("Unable to create managed private access") from exc

    def _provision_rgw_user(self, user, source, payload):
        destination = self.destinations.resolve(source)
        provisioning = self.lifecycle.start(user, source)
        try:
            access_key_id, secret_access_key = self.credentials.provision_rgw_user(
                provisioning,
                source_id=source.identifier,
            )
            return self.connection.activate(
                user=user,
                provisioning=provisioning,
                destination=destination,
                payload=payload,
                access_key_id=access_key_id,
                secret_access_key=secret_access_key,
            )
        except Exception as exc:
            self.compensation.handle_rgw_user_provisioning_failure(
                user=user,
                provisioning_id=provisioning.id,
                exc=exc,
            )
            raise ManagedPrivateAccessError("Unable to create managed private access") from exc

    def browser_credentials(
        self, user: User, resource: S3Account | S3User,
    ) -> tuple[str, str]:
        kind = "account" if isinstance(resource, S3Account) else "s3_user"
        mode = "personal_iam" if kind == "account" else "personal_key"
        resource_id = int(resource.id)
        if self.access.resolve_user(user).browser_mode(kind, resource_id) != mode:
            raise ManagedPrivateAccessForbidden("Personal Browser access is no longer authorized")
        existing = self.lifecycle.queries.active_for_source(user.id, kind, resource_id)
        if existing and existing.state == "cleanup_pending" and existing.s3_connection_id is None:
            self.cleanup.retry_provisioning_cleanup(user=user, provisioning_id=existing.id, use_persisted_source=True)
            existing = None
        if existing is None:
            try:
                self._provision_for_browser(user, resource)
            except ManagedPrivateAccessClaimConflict:
                # The claim rolled back. Only recover if this exact slot has a winner.
                existing = self.lifecycle.queries.active_for_source(user.id, kind, resource_id)
                if existing is None:
                    raise
            else:
                self.db.expire_all()
                existing = self.lifecycle.queries.active_for_source(user.id, kind, resource_id)
        if existing and existing.state == "provisioning":
            existing = self._wait_for_browser_provisioning(existing.id)
        if existing and existing.state == "active" and existing.key_state is not None:
            self.personal_keys.reissue(existing)
        connection = existing.connection if existing and existing.state == "active" else None
        if not self._usable_browser_credentials(connection, user, resource):
            raise ManagedPrivateAccessConflict("Managed Browser credentials are unavailable")
        if self.access.resolve_user(user).browser_mode(kind, resource_id) != mode:
            raise ManagedPrivateAccessForbidden("Personal Browser access is no longer authorized")
        return connection.access_key_id, connection.secret_access_key

    def _wait_for_browser_provisioning(self, provisioning_id: int) -> ManagedPrivateAccess | None:
        deadline = monotonic() + BROWSER_PROVISIONING_WAIT_SECONDS
        while True:
            # Release the read snapshot before sleeping and reload the same attempt.
            self.db.rollback()
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ManagedPrivateAccessConflict("Managed Browser provisioning is still in progress")
            sleep(min(remaining, BROWSER_PROVISIONING_POLL_SECONDS))
            provisioning = self.db.get(ManagedPrivateAccess, provisioning_id)
            if provisioning is None or provisioning.state != "provisioning":
                return provisioning

    @staticmethod
    def _usable_browser_credentials(connection: S3Connection | None, user: User, resource: S3Account | S3User) -> bool:
        return bool(
            connection and connection.is_active and not connection.is_shared and connection.server_managed
            and connection.created_by_user_id == user.id
            and connection.storage_endpoint_id == resource.storage_endpoint_id
            and not connection.remediation_required
            and (connection.expires_at is None or connection.expires_at > utcnow())
            and connection.access_key_id and connection.secret_access_key
        )

    def _provision_for_browser(self, user: User, resource: S3Account | S3User) -> None:
        kind = "account" if isinstance(resource, S3Account) else "user"
        connection_name = f"Browser · {resource.name[:210]} ({kind} {resource.id})"
        if isinstance(resource, S3Account):
            source: ManagedPrivateAccessSource = self.iam_sources.account_source(user.id, resource)
            iam = self.iam.for_context(S3ExecutionContext.from_account_root_credentials(resource))
            bucket_arn = f"arn:aws:s3::{resource.rgw_tenant or ''}:*"
            payload = ManagedIAMPrivateAccessRequest(
                connection_name=connection_name,
                inline_policies=[ManagedInlinePolicy(
                    name="BucketReefPersonalBrowserAccess",
                    document={
                        "Version": "2012-10-17",
                        "Statement": [
                            {"Effect": "Allow", "Action": "s3:ListAllMyBuckets", "Resource": "*"},
                            {
                                "Effect": "Allow",
                                "Action": [
                                    "s3:GetBucketLocation", "s3:GetBucketCORS", "s3:GetBucketVersioning",
                                    "s3:ListBucket", "s3:ListBucketVersions", "s3:ListBucketMultipartUploads",
                                    "s3:GetObject", "s3:GetObjectVersion", "s3:GetObjectTagging",
                                    "s3:GetObjectVersionTagging", "s3:PutObject", "s3:DeleteObject",
                                    "s3:DeleteObjectVersion", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts",
                                    "s3:PutObjectTagging", "s3:DeleteObjectTagging",
                                    "s3:PutObjectVersionTagging", "s3:DeleteObjectVersionTagging",
                                ],
                                "Resource": [bucket_arn, f"{bucket_arn}/*"],
                            },
                        ],
                    },
                )],
            )
            self._provision_iam(user, source, iam, payload)
        else:
            source = self.rgw_user_sources.native_source(resource)
            self._provision_rgw_user(
                user, source, ManagedRGWUserPrivateAccessRequest(connection_name=connection_name),
            )
