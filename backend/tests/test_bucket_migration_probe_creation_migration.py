# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
import sqlalchemy as sa

_BACKEND = Path(__file__).resolve().parents[1]
_PREVIOUS = "0289_derive_precheck_diagnostic_counts"
_REVISION = "0290_confirm_migration_probe_creation"


def test_legacy_probe_journals_require_verified_recovery(tmp_path):
    _check_probe_creation_migration(f"sqlite:///{tmp_path / 'probe-creation.sqlite'}")


def _check_probe_creation_migration(database_url: str) -> None:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.attributes.update(database_url_override=database_url, configure_logger=False)
    command.upgrade(config, _PREVIOUS)
    engine = sa.create_engine(database_url)
    try:
        metadata = sa.MetaData()
        migrations = sa.Table("bucket_migrations", metadata, autoload_with=engine)
        items = sa.Table("bucket_migration_items", metadata, autoload_with=engine)
        probe = {"context_id": "2", "bucket": "temporary-probe", "policy_tested": True}
        source_policy = {"context_id": "1", "bucket": "source", "policy": {"Statement": []}}
        confirmed = {**probe, "bucket": "confirmed-probe", "creation_confirmed": True}
        with engine.begin() as connection:
            connection.execute(migrations.insert().values(
                id=1, source_context_id="1", target_context_id="2",
                created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
            ))
            connection.execute(
                items.insert().values(
                    migration_id=1, created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
                ),
                [
                    {"id": 1, "source_bucket": "source", "target_bucket": "dest",
                     "preparation_effects": {"source_policy": source_policy, "probe_bucket": probe}},
                    {"id": 2, "source_bucket": "source-2", "target_bucket": "dest-2",
                     "preparation_effects": {"probe_bucket": confirmed}},
                ],
            )

        def read_effects():
            with engine.connect() as connection:
                return dict(connection.execute(sa.select(items.c.id, items.c.preparation_effects)).all())

        command.upgrade(config, _REVISION)
        assert read_effects() == {
            1: {"source_policy": source_policy, "probe_bucket": {**probe, "creation_confirmed": False}},
            2: {"probe_bucket": confirmed},
        }
        with pytest.raises(RuntimeError, match="Resolve unconfirmed migration probe buckets"):
            command.downgrade(config, _PREVIOUS)

        with engine.begin() as connection:
            connection.execute(items.update().where(items.c.id == 1).values(
                preparation_effects={"source_policy": source_policy},
            ))
        command.downgrade(config, _PREVIOUS)
        command.upgrade(config, _REVISION)
        assert read_effects() == {1: {"source_policy": source_policy}, 2: {"probe_bucket": confirmed}}
    finally:
        engine.dispose()
