# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from importlib import util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa

from app.db.openstack import OpenStackProjectContext


def test_catalog_constraint_preserves_valid_contexts_and_credentials(monkeypatch):
    path = Path(__file__).parents[1] / "alembic/versions/0279_openstack_catalog_checks.py"
    spec = util.spec_from_file_location("migration_0279", path)
    migration = util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = sa.create_engine("sqlite:///:memory:")
    metadata = sa.MetaData()
    contexts = sa.Table(
        "openstack_project_contexts", metadata,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("target_id", sa.String(), nullable=False),
        sa.Column("region_id", sa.String(), nullable=False),
        sa.Column("endpoint_url", sa.String(), nullable=False),
        sa.Column("endpoint_interface", sa.String(), nullable=False),
    )
    credentials = sa.Table(
        "openstack_project_credentials", metadata,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("context_id", sa.String(), sa.ForeignKey("openstack_project_contexts.id", ondelete="CASCADE"), nullable=False),
    )
    valid = dict(target_id="target", region_id="RegionOne", endpoint_url="https://s3.example.test", endpoint_interface="public")
    invalid = {
        "missing-target": {"target_id": ""},
        "missing-region": {"region_id": ""},
        "missing-endpoint": {"endpoint_url": ""},
        "legacy-interface": {"endpoint_interface": "legacy"},
        "admin-interface": {"endpoint_interface": "admin"},
    }
    valid_rows = [dict(valid, id="public"), dict(valid, id="internal", endpoint_interface="internal")]
    invalid_rows = [dict(valid, id=key, **values) for key, values in invalid.items()]

    with engine.begin() as connection:
        metadata.create_all(connection)
        connection.execute(contexts.insert(), valid_rows + invalid_rows)
        connection.execute(credentials.insert(), [
            dict(id=f"key-{row['id']}", context_id=row["id"]) for row in valid_rows + invalid_rows
        ])
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()

        assert connection.execute(sa.select(contexts).order_by(contexts.c.id)).mappings().all() == list(reversed(valid_rows))
        assert connection.scalars(sa.select(credentials.c.id).order_by(credentials.c.id)).all() == ["key-internal", "key-public"]
        expected = next(
            constraint for constraint in OpenStackProjectContext.__table__.constraints
            if constraint.name == "ck_openstack_project_catalog_target"
        )
        actual = sa.inspect(connection).get_check_constraints(contexts.name)
        assert actual == [{"name": expected.name, "sqltext": str(expected.sqltext)}]
        for row in invalid_rows:
            with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
                connection.execute(contexts.insert(), row)

        migration.downgrade()
        assert not sa.inspect(connection).get_check_constraints(contexts.name)
        connection.execute(contexts.insert(), invalid_rows)
        assert connection.scalar(sa.select(sa.func.count()).select_from(credentials)) == 2
    engine.dispose()
