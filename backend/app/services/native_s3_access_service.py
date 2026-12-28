# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Read access to managed native S3 identities."""

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db import ManagedPrivateAccess, S3Account, S3User, User
from app.models.managed_private_access import NativeS3Access
from app.services.effective_access_contracts import NATIVE_PERSONAL_BROWSER_MODES, has_native_personal_browser_grant
from app.services.effective_access_service import EffectiveAccessService
from app.services.organization_scope import native_resource_in_scope


class NativeS3AccessService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _owned(self, owner_id: int):
        return select(ManagedPrivateAccess).where(
            ManagedPrivateAccess.owner_user_id == owner_id,
            ManagedPrivateAccess.source_context_type.in_(tuple(NATIVE_PERSONAL_BROWSER_MODES)),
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
            if has_native_personal_browser_grant(resource[0], decision.grants)
        }
        results = []
        for kind, resource_id in sorted(set(records) | assigned):
            resource_model = S3Account if kind == "account" else S3User
            resource = self.db.scalar(select(resource_model).where(
                resource_model.id == resource_id,
                native_resource_in_scope(resource_model, user.organization_id, active_only=False),
            ))
            if resource is None:
                continue
            row = records.get((kind, resource_id))
            connection = row.connection if row else None
            state = row.state if row else "pending"
            if row and row.key_state == "revoking":
                state = "unavailable"
            elif row and row.state == "active" and (kind, resource_id) not in assigned:
                state = "retained"
            elif row and connection and connection.remediation_required:
                state = "unavailable"
            elif row and row.key_state in {"revoked", "issuing"}:
                state = "pending"
            elif row and row.state == "active" and (not connection or not connection.is_active or connection.remediation_required):
                state = "unavailable"
            results.append(NativeS3Access(
                id=row.id if row else None, resource_kind=kind, resource_id=resource_id, resource_name=resource.name,
                mode=NATIVE_PERSONAL_BROWSER_MODES[kind], state=state,
                browser_available=effective.browser_mode(kind, resource_id) == NATIVE_PERSONAL_BROWSER_MODES[kind],
            ))
        return results
