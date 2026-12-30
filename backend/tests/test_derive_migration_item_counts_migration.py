# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from pathlib import Path

from alembic import command
from alembic.config import Config
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.services.bucket_migration_service import BucketMigrationService

_BACKEND = Path(__file__).resolve().parents[1]
_PREVIOUS = "0286_remove_manager_private_provisioning"
_REVISION = "0287_derive_migration_item_counts"
_TABLE = "bucket_migrations"
_COUNTS = {
    "total_items": 5,
    "completed_items": 1,
    "failed_items": 1,
    "canceled_items": 1,
    "awaiting_items": 1,
}


def test_migration_item_counts_are_reconstructed_from_items(tmp_path):
    _check_migration_item_counts_roundtrip(f"sqlite:///{tmp_path / 'migration-counts.sqlite'}")


def _check_migration_item_counts_roundtrip(database_url: str) -> None:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.attributes.update(database_url_override=database_url, configure_logger=False)
    command.upgrade(config, _PREVIOUS)
    engine = sa.create_engine(database_url)
    try:
        metadata = sa.MetaData()
        migrations = sa.Table(_TABLE, metadata, autoload_with=engine)
        items = sa.Table("bucket_migration_items", metadata, autoload_with=engine)
        with engine.begin() as connection:
            connection.execute(
                migrations.insert().values(
                    source_context_id="1",
                    target_context_id="2",
                    created_at=sa.func.current_timestamp(),
                    updated_at=sa.func.current_timestamp(),
                    **{column: 99 for column in _COUNTS},
                ),
                [{"id": 1}, {"id": 2}],
            )
            connection.execute(
                items.insert().values(
                    migration_id=1,
                    created_at=sa.func.current_timestamp(),
                    updated_at=sa.func.current_timestamp(),
                ),
                [
                    {"source_bucket": f"src-{status}", "target_bucket": f"dst-{status}", "status": status}
                    for status in ("completed", "failed", "canceled", "awaiting_cutover", "pending")
                ],
            )

        command.upgrade(config, _REVISION)
        assert _COUNTS.keys().isdisjoint(column["name"] for column in sa.inspect(engine).get_columns(_TABLE))
        empty_counts = dict.fromkeys(_COUNTS, 0)

        command.downgrade(config, _PREVIOUS)
        restored = sa.Table(_TABLE, sa.MetaData(), autoload_with=engine)
        with engine.connect() as connection:
            restored_counts = {
                row.id: {field: row[field] for field in _COUNTS}
                for row in connection.execute(sa.select(restored)).mappings()
            }
        assert restored_counts == {1: _COUNTS, 2: empty_counts}
        # The current ORM model carries columns this historical revision lacks,
        # so the service-level read runs once the chain reaches head.
        command.upgrade(config, "head")
        with Session(engine) as db:
            assert {
                migration.id: counts for migration, counts in BucketMigrationService(db).list_migrations()
            } == {1: _COUNTS, 2: empty_counts}
    finally:
        engine.dispose()
