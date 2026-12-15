# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.services.bucket_configuration_service import BucketConfigurationService
from app.services.buckets_service import BucketsService
from app.utils.normalize import normalize_optional_string
from .bucket_migration.execution import BucketMigrationExecutionMixin
from .bucket_migration.persistence import BucketMigrationPersistenceMixin
from .bucket_migration.planning import BucketMigrationPlanningMixin
from .bucket_migration.queries import BucketMigrationQueryMixin
from .bucket_migration.precheck import BucketMigrationPrecheckPlanner
from .bucket_migration.precheck_inspection import BucketMigrationInspector
from .bucket_migration.maintenance import BucketMigrationMaintenanceMixin
from .bucket_migration.preparation import BucketMigrationPreparationMixin
from .bucket_migration.progress import BucketMigrationProgressMixin
from .bucket_migration.retry import BucketMigrationRetryMixin
from .bucket_migration.scheduling import BucketMigrationSchedulingMixin


class BucketMigrationService(
    BucketMigrationPersistenceMixin,
    BucketMigrationQueryMixin,
    BucketMigrationPlanningMixin,
    BucketMigrationSchedulingMixin,
    BucketMigrationPreparationMixin,
    BucketMigrationMaintenanceMixin,
    BucketMigrationExecutionMixin,
    BucketMigrationRetryMixin,
    BucketMigrationProgressMixin,
):
    def __init__(
        self,
        db: Session,
        *,
        authorized_context_ids: Optional[set[str]] = None,
        admin_account_context_ids: Optional[set[str]] = None,
        execution_auth_session_id: Optional[str] = None,
    ) -> None:
        self.db = db
        self._request_auth_session_id = execution_auth_session_id
        self._execution_auth_session_id = execution_auth_session_id
        self._buckets = BucketsService()
        self._configuration = BucketConfigurationService()
        self._inspector = BucketMigrationInspector(self)
        self._precheck_planner = BucketMigrationPrecheckPlanner(self, self._inspector)
        self._preparation_active_checks = False
        self._preparation_revision: int | None = None
        self._preparation_item = None
        self._execution_item = None
        self._workflow_migration_id = None
        self._workflow_worker_id = None
        self._authorized_context_ids: Optional[set[str]]
        self._admin_account_context_ids: Optional[set[str]]
        if authorized_context_ids is None:
            self._authorized_context_ids = None
        else:
            self._authorized_context_ids = {
                normalized
                for value in authorized_context_ids
                if (normalized := normalize_optional_string(value))
            }
        if admin_account_context_ids is None:
            self._admin_account_context_ids = None
        else:
            self._admin_account_context_ids = {
                normalized
                for value in admin_account_context_ids
                if (normalized := normalize_optional_string(value))
            }
