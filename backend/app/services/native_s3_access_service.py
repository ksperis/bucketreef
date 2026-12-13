# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Read and withdraw self-service access to managed native S3 identities."""

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import is_admin_ui_role
from app.db import ManagedPrivateAccess, S3Account, S3User, User
from app.models.managed_private_access import NativeS3Access
from app.services.effective_access_service import EffectiveAccessService
from app.services.managed_private_access_audit_service import ManagedPrivateAccessAuditService
from app.services.personal_key_service import NATIVE_MODE, PersonalKeyService, stage_personal_key_revocations


class NativeS3AccessService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _owned(self, owner_id: int):
        return select(ManagedPrivateAccess).where(
            ManagedPrivateAccess.owner_user_id == owner_id,
            ManagedPrivateAccess.source_context_type.in_(tuple(NATIVE_MODE)),
        )

    def list(self, user: User) -> list[NativeS3Access]:
        effective = EffectiveAccessService(self.db).resolve_user(user)
        records: dict[tuple[str, int], ManagedPrivateAccess] = {}
        for row in self.db.scalars(self._owned(user.id).options(joinedload(ManagedPrivateAccess.connection))
                                   .order_by(ManagedPrivateAccess.id.asc())):
            pair = (row.source_context_type, row.source_context_id)
            if row.state != "failed" or pair not in records:
                records[pair] = row
        assigned = {
            resource for resource, decision in effective.browser_access.items()
            if resource[0] in NATIVE_MODE and any(g.mode == NATIVE_MODE[resource[0]] for g in decision.grants)
        }
        results = []
        for kind, resource_id in sorted(set(records) | assigned):
            resource = self.db.get(S3Account if kind == "account" else S3User, resource_id)
            if resource is None:
                continue
            row = records.get((kind, resource_id))
            connection = row.connection if row else None
            own_link = bool(row and (row.browser_self_service or (connection and connection.access_manager)))
            state = row.state if row else "pending"
            if row and row.key_state == "revoking":
                state = "unavailable"
            elif row and row.state == "active" and not own_link and (kind, resource_id) not in assigned:
                state = "retained"
            elif row and row.key_state in {"revoked", "issuing"}:
                state = "pending"
            elif row and row.state == "active" and (not connection or not connection.is_active or connection.remediation_required):
                state = "unavailable"
            results.append(NativeS3Access(
                id=row.id if row else None, resource_kind=kind, resource_id=resource_id, resource_name=resource.name,
                mode=NATIVE_MODE[kind], state=state, self_service=own_link,
                browser_available=effective.browser_mode(kind, resource_id) == NATIVE_MODE[kind],
            ))
        return results

    def remove_self_service(
        self, actor: User, owner_id: int, *, provisioning_id: int | None = None,
        connection_id: int | None = None, resource: tuple[str, int] | None = None,
    ) -> bool:
        """Withdraw a caller's link, or only its Browser axis when called by Admin."""
        if resource is not None and not is_admin_ui_role(actor.role):
            return False
        actor_id = int(actor.id)

        def persist_once(db: Session) -> tuple[int, list[int]] | None:
            stmt = self._owned(owner_id)
            if resource is not None:
                kind, resource_id = resource
                stmt = stmt.where(
                    ManagedPrivateAccess.source_context_type == kind,
                    ManagedPrivateAccess.source_context_id == resource_id,
                    ManagedPrivateAccess.browser_self_service.is_(True),
                )
            elif actor_id != owner_id:
                return None
            elif provisioning_id is not None:
                stmt = stmt.where(ManagedPrivateAccess.id == provisioning_id)
            elif connection_id is not None:
                stmt = stmt.where(ManagedPrivateAccess.s3_connection_id == connection_id)
            else:
                return None
            record = db.scalar(stmt.with_for_update().execution_options(populate_existing=True))
            if record is None:
                return None
            changed = record.browser_self_service
            record.browser_self_service = False
            if resource is None and record.connection is not None:
                changed = changed or record.connection.access_manager or record.connection.access_browser
                record.connection.access_manager = False
                record.connection.access_browser = False
            if not changed:
                return None
            return int(record.id), stage_personal_key_revocations(db, {record.id})

        changed = run_replayable_db_unit(self.db, persist_once)
        if changed is None:
            return False
        changed_id, retire = changed
        PersonalKeyService(self.db).finish(retire)
        record = self.db.get(ManagedPrivateAccess, changed_id)
        if record is not None:
            ManagedPrivateAccessAuditService(self.db).record(actor, record, "managed_private_access.self_service.revoke")
        return True
