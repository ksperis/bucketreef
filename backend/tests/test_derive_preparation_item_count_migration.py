# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from pathlib import Path

from alembic import command
from alembic.config import Config
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.services.bucket_migration_service import BucketMigrationService
from app.services.mappers.bucket_migration import bucket_migration_to_list_item

_BACKEND = Path(__file__).resolve().parents[1]
_PREVIOUS = "0287_derive_migration_item_counts"
_REVISION = "0288_derive_preparation_item_count"


def test_preparation_progress_is_reconstructed_from_reports(tmp_path):
    _check_preparation_item_count_roundtrip(f"sqlite:///{tmp_path / 'preparation-counts.sqlite'}")


def _check_preparation_item_count_roundtrip(database_url: str) -> None:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.attributes.update(database_url_override=database_url, configure_logger=False)
    command.upgrade(config, _PREVIOUS)
    engine = sa.create_engine(database_url)
    try:
        migrations = sa.Table("bucket_migrations", sa.MetaData(), autoload_with=engine)
        reports = {
            1: None,
            2: {"items": [], "errors": 1},
            3: {"items": [{"item_id": 8}, {"item_id": 9}], "errors": 0},
            4: {"items": [{"source_bucket": "history"}], "status": "passed"},
            5: {"checks": [{"code": "start_precondition_changed"}], "errors": 1},
        }
        expected_reports = reports | {5: {**reports[5], "items": []}}
        counts = {1: 0, 2: 0, 3: 2, 4: 1, 5: 0}
        with engine.begin() as connection:
            connection.execute(
                migrations.insert().values(
                    source_context_id="1",
                    target_context_id="2",
                    created_at=sa.func.current_timestamp(),
                    updated_at=sa.func.current_timestamp(),
                    preparation_completed_items=99,
                ),
                [
                    {
                        "id": migration_id,
                        "precheck_report": report,
                        "workflow_version": 1 if migration_id == 4 else 2,
                        "status": "completed" if migration_id == 4 else "draft",
                    }
                    for migration_id, report in reports.items()
                ],
            )

        command.upgrade(config, _REVISION)
        assert "preparation_completed_items" not in {
            column["name"] for column in sa.inspect(engine).get_columns("bucket_migrations")
        }

        command.downgrade(config, _PREVIOUS)
        restored = sa.Table("bucket_migrations", sa.MetaData(), autoload_with=engine)
        with engine.connect() as connection:
            rows = connection.execute(sa.select(restored)).mappings().all()
        assert {row["id"]: row["preparation_completed_items"] for row in rows} == counts
        assert {row["id"]: row["precheck_report"] for row in rows} == expected_reports
        # The current ORM model carries columns this historical revision lacks,
        # so the service-level read runs once the chain reaches head; later
        # migrations reshape the saved reports, so only the item-count
        # derivation contract is rechecked there.
        command.upgrade(config, "head")
        with Session(engine) as db:
            listed = BucketMigrationService(db).list_migrations()
            assert {
                migration.id: bucket_migration_to_list_item(migration, item_counts).preparation_completed_items
                for migration, item_counts in listed
            } == counts
    finally:
        engine.dispose()
