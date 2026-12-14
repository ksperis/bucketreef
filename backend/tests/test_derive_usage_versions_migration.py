# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from pathlib import Path

from alembic import command
from alembic.config import Config
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.services.bucket_usage_stats_service import BucketUsageStatsService


_BACKEND = Path(__file__).resolve().parents[1]
_PREVIOUS_REVISION = "0283_portal_iam_bucket_policy_sync"
_DISTRIBUTION_REVISION = "0284_derive_usage_versions"
_SCAN_MODE_REVISION = "0285_usage_scan_mode"
_TABLE = "bucket_usage_stats_snapshots"
_COLUMN = "current_noncurrent_distribution"


def test_bucket_version_statistics_survive_upgrade_and_downgrade(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'bucket-usage-versions.sqlite'}"
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.attributes.update(database_url_override=database_url, configure_logger=False)

    versioned_distribution = [
        {
            "key": "current", "label": "Current versions", "count": 3, "bytes": 60,
            "ratio_count": 0.75, "ratio_bytes": 0.6,
        },
        {
            "key": "noncurrent", "label": "Non-current versions", "count": 1, "bytes": 40,
            "ratio_count": 0.25, "ratio_bytes": 0.4,
        },
    ]
    empty_distribution = [
        {**entry, "count": 0, "bytes": 0, "ratio_count": 0, "ratio_bytes": 0}
        for entry in versioned_distribution
    ]
    historical_snapshots = [
        {
            "bucket_name": "versioned",
            "scan_mode": "versions",
            "version_listing_available": True,
            "object_version_count": 4,
            "current_version_count": 3,
            "noncurrent_version_count": 1,
            "delete_marker_count": 2,
            "total_bytes": 100,
            "current_bytes": 60,
            "noncurrent_bytes": 40,
            _COLUMN: versioned_distribution,
        },
        {
            "bucket_name": "current-only",
            "scan_mode": "current_only",
            "version_listing_available": False,
            "object_version_count": 1,
            "current_version_count": 1,
            "noncurrent_version_count": 0,
            "delete_marker_count": 0,
            "total_bytes": 16,
            "current_bytes": 16,
            "noncurrent_bytes": 0,
            _COLUMN: [],
        },
        {
            "bucket_name": "empty",
            "scan_mode": "versions",
            "version_listing_available": False,
            "object_version_count": 0,
            "current_version_count": 0,
            "noncurrent_version_count": 0,
            "delete_marker_count": 1,
            "total_bytes": 0,
            "current_bytes": 0,
            "noncurrent_bytes": 0,
            _COLUMN: empty_distribution,
        },
    ]
    command.upgrade(config, _PREVIOUS_REVISION)
    engine = sa.create_engine(database_url)
    try:
        legacy = sa.Table(_TABLE, sa.MetaData(), autoload_with=engine)
        with engine.begin() as connection:
            connection.execute(
                legacy.insert().values(
                    scope_kind="manager",
                    scope_id="1",
                    data_type_distribution=[],
                    storage_class_distribution=[],
                    size_distribution=[],
                    age_distribution=[],
                    calculated_at=sa.func.current_timestamp(),
                    created_at=sa.func.current_timestamp(),
                    updated_at=sa.func.current_timestamp(),
                ),
                historical_snapshots,
            )

        command.upgrade(config, _DISTRIBUTION_REVISION)
        assert _COLUMN not in {column["name"] for column in sa.inspect(engine).get_columns(_TABLE)}
        command.upgrade(config, _SCAN_MODE_REVISION)
        assert "version_listing_available" not in {
            column["name"] for column in sa.inspect(engine).get_columns(_TABLE)
        }
        with Session(engine) as db:
            service = BucketUsageStatsService()
            for historical in historical_snapshots:
                snapshot = service.get_latest(
                    db,
                    scope_kind="manager",
                    scope_id="1",
                    bucket_name=historical["bucket_name"],
                )
                assert snapshot is not None
                assert snapshot.scan_mode == historical["scan_mode"]
                assert snapshot.delete_marker_count == historical["delete_marker_count"]
                assert snapshot.total_bytes == historical["total_bytes"]
                assert [entry.model_dump() for entry in snapshot.current_vs_noncurrent] == historical[_COLUMN]

        command.downgrade(config, _DISTRIBUTION_REVISION)
        restored_modes = sa.Table(_TABLE, sa.MetaData(), autoload_with=engine)
        assert not restored_modes.c.version_listing_available.nullable
        with engine.connect() as connection:
            restored_availability = dict(connection.execute(sa.select(
                restored_modes.c.bucket_name,
                restored_modes.c.version_listing_available,
            )).all())
        assert restored_availability == {
            historical["bucket_name"]: historical["scan_mode"] == "versions"
            for historical in historical_snapshots
        }

        command.downgrade(config, _PREVIOUS_REVISION)
        restored = sa.Table(_TABLE, sa.MetaData(), autoload_with=engine)
        assert not restored.c[_COLUMN].nullable
        with engine.connect() as connection:
            restored_distributions = dict(
                connection.execute(sa.select(restored.c.bucket_name, restored.c[_COLUMN])).all()
            )
        assert restored_distributions == {
            historical["bucket_name"]: historical[_COLUMN] for historical in historical_snapshots
        }
    finally:
        engine.dispose()
