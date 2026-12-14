# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from pathlib import Path

from alembic import command
from alembic.config import Config
import sqlalchemy as sa

from app.services.bucket_migration.precheck_reporting import build_diagnostic
from app.services.mappers.bucket_migration import migration_precheck_report_to_view

_BACKEND = Path(__file__).resolve().parents[1]
_PREVIOUS = "0288_derive_preparation_item_count"
_REVISION = "0289_derive_precheck_diagnostic_counts"


def test_preparation_diagnostics_are_preserved_while_counts_are_rebuilt(tmp_path):
    _check_diagnostic_count_roundtrip(f"sqlite:///{tmp_path / 'diagnostic-counts.sqlite'}")


def _check_diagnostic_count_roundtrip(database_url: str) -> None:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.attributes.update(database_url_override=database_url, configure_logger=False)
    command.upgrade(config, _PREVIOUS)
    engine = sa.create_engine(database_url)
    try:
        migrations = sa.Table("bucket_migrations", sa.MetaData(), autoload_with=engine)
        warning = build_diagnostic(
            code="count_failed", severity="warning", blocking=False,
            scope="source_bucket", message="Count unavailable",
        )
        pending = build_diagnostic(
            code="active_checks_required", severity="info", blocking=True,
            scope="migration", message="Active checks have not run",
        )
        item = {
            "item_id": 9,
            "source_bucket": "source-bucket",
            "strategy": "version_aware",
            "state": "unverified",
            "settings_copied": ["versioning"],
            "settings_omitted": [],
            "source_profile": {"versioning": {"status": "Enabled"}},
            "checks": [warning, pending],
        }
        legacy_warning = {key: value for key, value in warning.items() if key != "blocking"}
        saved_item = {
            **item,
            "checks": [legacy_warning, pending],
            "errors": 99,
            "warnings": 99,
            "blocking": False,
        }
        reports = {
            1: None,
            2: {"items": [saved_item],
                "status": "pending", "errors": 99, "warnings": 99, "summary": {"errors": 99}},
            3: {"status": "failed", "contexts_error": "Original failure detail", "items": [], "errors": 1},
        }
        with engine.begin() as connection:
            connection.execute(
                migrations.insert().values(
                    source_context_id="1", target_context_id="2",
                    created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
                ),
                [{"id": row_id, "precheck_report": report} for row_id, report in reports.items()],
            )

        def read_reports():
            with engine.connect() as connection:
                return dict(connection.execute(sa.select(migrations.c.id, migrations.c.precheck_report)).all())

        command.upgrade(config, _REVISION)
        cleaned = read_reports()
        assert cleaned[1] is None
        assert cleaned[2] == {"status": "pending", "items": [item], "checks": []}
        detail = migration_precheck_report_to_view(cleaned[2])
        assert detail.errors == 0
        assert detail.warnings == 1
        assert detail.items[0].blocking is True
        assert cleaned[3]["contexts_error"] == "Original failure detail"
        failure = migration_precheck_report_to_view(cleaned[3])
        assert failure.errors == 1
        assert [check.code for check in failure.checks] == ["context_resolution_failed"]

        command.downgrade(config, _PREVIOUS)
        restored = read_reports()
        assert restored[2]["errors"] == 0
        assert restored[2]["warnings"] == 1
        assert restored[2]["items"][0]["blocking"] is True
        assert restored[2]["summary"]["strategies"] == {"current_only": 0, "version_aware": 1}
        assert restored[3]["errors"] == 1
        command.upgrade(config, _REVISION)
        assert read_reports() == cleaned
    finally:
        engine.dispose()
