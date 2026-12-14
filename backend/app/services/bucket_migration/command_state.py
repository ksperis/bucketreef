# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Update, update

from app.db import BucketMigration


@dataclass(frozen=True)
class MigrationCommandState:
    migration_id: int
    status: str
    configuration_revision: int
    preparation_status: str
    maintenance_status: str
    precheck_checked_at: datetime | None
    updated_at: datetime
    uses_openstack: bool

    @classmethod
    def capture(cls, migration: BucketMigration) -> MigrationCommandState:
        return cls(
            migration_id=migration.id,
            status=migration.status,
            configuration_revision=migration.configuration_revision,
            preparation_status=migration.preparation_status,
            maintenance_status=migration.maintenance_status,
            precheck_checked_at=migration.precheck_checked_at,
            updated_at=migration.updated_at,
            uses_openstack=migration.uses_openstack,
        )

    def update(self, *, live_statuses: Collection[str] = ()) -> Update:
        statement = update(BucketMigration).where(
            BucketMigration.id == self.migration_id,
            BucketMigration.configuration_revision == self.configuration_revision,
            BucketMigration.preparation_status == self.preparation_status,
            BucketMigration.maintenance_status == self.maintenance_status,
            BucketMigration.precheck_checked_at == self.precheck_checked_at,
        )
        if live_statuses:
            # Pause and stop may act while the worker is saving progress.
            statement = statement.where(BucketMigration.status.in_(live_statuses))
        else:
            statement = statement.where(
                BucketMigration.status == self.status,
                BucketMigration.updated_at == self.updated_at,
            )
        return statement.execution_options(synchronize_session=False)
