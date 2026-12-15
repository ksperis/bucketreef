# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
import sqlalchemy as sa


_BACKEND = Path(__file__).resolve().parents[1]
_PREVIOUS = "0290_confirm_migration_probe_creation"
_REVISION = "0291_remove_precheck_report_state"


def test_report_state_migration_preserves_inspection_and_legacy_history(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'report-state.sqlite'}"
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.attributes.update(database_url_override=database_url, configure_logger=False)
    command.upgrade(config, _PREVIOUS)
    engine = sa.create_engine(database_url)
    try:
        migrations = sa.Table("bucket_migrations", sa.MetaData(), autoload_with=engine)
        timestamp = datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)
        inspection = {
            "checked_at": timestamp.isoformat(),
            "checks": [],
            "items": [{"item_id": 7, "source_profile": {"versioning": {"status": "Enabled"}}}],
        }
        active = {**inspection, "status": "passed", "configuration_revision": 3, "active_checks": True}
        read_only = {**inspection, "status": "pending", "configuration_revision": 3, "active_checks": False}
        interrupted = {**inspection, "status": "failed", "configuration_revision": 3}
        blocked = {**inspection, "status": "failed", "configuration_revision": 3, "active_checks": True}
        checking = {**inspection, "status": "pending"}
        stale = {**blocked, "checks": [{"code": "start_precondition_changed"}]}
        legacy = {**inspection, "status": "passed", "historical": True}
        cases = [
            ("ready", True, timestamp, 2, active),
            ("unverified", False, timestamp, 2, read_only),
            ("blocked", True, None, 2, interrupted),
            ("blocked", True, timestamp, 2, blocked),
            ("checking", True, None, 2, checking),
            ("stale", True, timestamp, 2, stale),
            ("unverified", False, None, 1, legacy),
            ("stale", False, None, 2, None),
        ]
        with engine.begin() as connection:
            connection.execute(
                migrations.insert().values(
                    source_context_id="1", target_context_id="2",
                    created_at=timestamp, updated_at=timestamp, configuration_revision=3,
                ),
                [
                    {
                        "id": index, "preparation_status": status,
                        "preparation_active_checks": active_checks, "precheck_checked_at": checked_at,
                        "workflow_version": workflow_version, "precheck_report": report,
                    }
                    for index, (status, active_checks, checked_at, workflow_version, report)
                    in enumerate(cases, start=1)
                ],
            )

        def read_rows():
            with engine.connect() as connection:
                return connection.execute(sa.select(migrations).order_by(migrations.c.id)).mappings().all()

        original = read_rows()
        command.upgrade(config, _REVISION)
        cleaned = read_rows()
        assert [row["precheck_report"] for row in cleaned] == [
            inspection, inspection, inspection, inspection, inspection,
            {**inspection, "checks": stale["checks"]}, legacy, None,
        ]
        for before, after in zip(original, cleaned):
            assert {key: value for key, value in before.items() if key != "precheck_report"} == {
                key: value for key, value in after.items() if key != "precheck_report"
            }
        command.downgrade(config, _PREVIOUS)
        assert read_rows() == original
        command.upgrade(config, _REVISION)
        assert read_rows() == cleaned
    finally:
        engine.dispose()
