# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Notify explicitly scoped recipients through the existing notification feed."""
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import ALLOCATION_PENDING_STATES, is_admin_ui_role
from app.db import (
    StorageAllocation, StorageAllocationOperation, UiGroupOrganizationAdminGrant, User,
    UserOrganizationAdminGrant, UserUiGroup,
)
from app.services.app_settings_service import load_app_settings_for_db
from app.services.effective_access_service import EffectiveAccessService
from app.services.storage_allocation_ledger import allocation_budget
from app.services.user_notifications_service import UserNotificationsService
from app.utils.time import utcnow


_PENDING_ALERT_AFTER = timedelta(minutes=15)


class OrganizationAllocationAlertService:
    def __init__(self, db: Session) -> None:
        self.db = db

    @staticmethod
    def _recipients(db: Session) -> tuple[set[int], dict[int, set[int]]]:
        direct = select(UserOrganizationAdminGrant.user_id)
        inherited = select(UserUiGroup.user_id).join(
            UiGroupOrganizationAdminGrant, UiGroupOrganizationAdminGrant.group_id == UserUiGroup.group_id,
        )
        candidates = db.scalars(select(User).where(
            User.is_active.is_(True), User.quota_alerts_enabled.is_(True),
            or_(User.quota_alerts_global_watch.is_(True), User.id.in_(direct.union(inherited))),
        ))
        provider_ids = set()
        delegate_ids: dict[int, set[int]] = {}
        access = EffectiveAccessService(db)
        for user in candidates:
            if user.organization_id is None and user.quota_alerts_global_watch and is_admin_ui_role(user.role):
                provider_ids.add(user.id)
            for org_id in access.organization_admin_ids(user):
                delegate_ids.setdefault(org_id, set()).add(user.id)
        return provider_ids, delegate_ids

    def run(self) -> int:
        def persist(db: Session) -> int:
            settings = load_app_settings_for_db(db)
            if not settings.general.quota_alerts_enabled:
                return 0
            now = utcnow()
            threshold = settings.quota_notifications.threshold_percent
            provider_ids, delegate_ids = self._recipients(db)
            notifications = UserNotificationsService(db)
            count = 0
            for allocation in db.scalars(select(StorageAllocation).order_by(StorageAllocation.id)):
                recipients = provider_ids | delegate_ids.get(allocation.organization_id, set())
                if not recipients:
                    continue
                budget = allocation_budget(db, allocation)
                events = []
                period = now.date().isoformat()
                if 100 * (budget.assigned_bytes + budget.reserved_bytes) >= threshold * budget.capacity_bytes:
                    events.append((
                        f"capacity:{period}", "Allocation nearing its commitment limit", "capacity", {},
                    ))
                if allocation.reconciliation_required:
                    events.append((f"drift:{period}", "Allocation needs reconciliation", "drift", {}))
                operations = db.scalars(select(StorageAllocationOperation).where(
                    StorageAllocationOperation.allocation_id == allocation.id,
                    or_(
                        StorageAllocationOperation.state == "uncertain",
                        (StorageAllocationOperation.state.in_(ALLOCATION_PENDING_STATES)
                         & (StorageAllocationOperation.updated_at <= now - _PENDING_ALERT_AFTER)),
                        (StorageAllocationOperation.state == "failed") & (StorageAllocationOperation.action == "provision")
                        & (StorageAllocationOperation.updated_at >= now - timedelta(days=1)),
                    ),
                ))
                for operation in operations:
                    title = "Storage provisioning failed" if operation.state == "failed" else "Storage operation needs review"
                    events.append((
                        f"{operation.id}:{operation.state}", title, operation.state, {"operation_id": operation.id},
                    ))
                for key, title, outcome, metadata in events:
                    count += notifications.create_notifications(
                        user_ids=recipients, notification_type="organization_allocation", subject_type="organization",
                        event_key=f"organization-allocation:{allocation.id}:{allocation.created_at.isoformat()}:{key}",
                        title=title, message=allocation.organization.name, severity="warning", created_at=now,
                        organization_id=allocation.organization_id,
                        payload={"organization_id": allocation.organization_id, "allocation_id": allocation.id,
                                 "outcome": outcome, **metadata},
                    )
            return count

        return run_replayable_db_unit(self.db, persist)
