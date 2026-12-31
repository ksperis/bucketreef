# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
import sqlalchemy as sa

from tests.recent_data_migrations import (
    ASSETS_REVISION,
    SEED_REVISION,
    assert_ui_assets_backfilled,
    assert_ui_assets_restored,
    seed_ui_asset_sources,
)


def _alembic_config(database_url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    config.attributes["database_url_override"] = database_url
    return config


def test_migration_backfills_assets_and_drops_legacy_columns(tmp_path):
    # The seeded rows, transformations and outcomes live in the shared module
    # so the PostgreSQL qualification asserts the exact same business result.
    database_url = f"sqlite:///{tmp_path / 'unify-ui-assets.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, SEED_REVISION)
    engine = sa.create_engine(database_url)
    try:
        with engine.begin() as connection:
            seed_ui_asset_sources(connection)

        command.upgrade(config, ASSETS_REVISION)
        with engine.connect() as connection:
            assert_ui_assets_backfilled(connection)

        command.downgrade(config, SEED_REVISION)
        with engine.connect() as connection:
            assert_ui_assets_restored(connection)

        command.upgrade(config, ASSETS_REVISION)
        with engine.connect() as connection:
            assert_ui_assets_backfilled(connection)
    finally:
        engine.dispose()