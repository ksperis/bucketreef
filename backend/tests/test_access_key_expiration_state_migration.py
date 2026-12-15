# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
import sqlalchemy as sa


_BACKEND = Path(__file__).resolve().parents[1]
_PREVIOUS = "0291_remove_precheck_report_state"
_REVISION = "0292_access_key_expiration_state"
_TABLE = "manager_access_key_metadata"
_CONSTRAINT = "ck_manager_access_key_metadata_expiration_state"


def test_expiration_state_migration_normalizes_legacy_metadata(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'access-key-expiration.sqlite'}"
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "alembic"))
    config.attributes.update(database_url_override=database_url, configure_logger=False)
    command.upgrade(config, _PREVIOUS)
    engine = sa.create_engine(database_url)
    try:
        schema = sa.MetaData()
        endpoints = sa.Table("storage_endpoints", schema, autoload_with=engine)
        accounts = sa.Table("s3_accounts", schema, autoload_with=engine)
        users = sa.Table("s3_users", schema, autoload_with=engine)
        metadata = sa.Table(_TABLE, schema, autoload_with=engine)
        now = datetime(2026, 12, 15, 12)
        past = now - timedelta(days=1)
        future = now + timedelta(days=1)
        cases = [
            (past, None, None, None, None),
            (future, None, None, None, None),
            (None, None, None, None, None),
            (None, "blocked", None, now, "obsolete error"),
            (future, "scheduled", None, None, None),
            (past, "retrying", None, now, "temporary error"),
            (past, "enforced", now, now, None),
            (past, "blocked", None, now, "persistent error"),
        ]
        with engine.begin() as connection:
            connection.execute(endpoints.insert().values(
                id=1, name="Ceph", endpoint_url="https://rgw.example.test",
                provider="ceph", identity_namespace="a" * 32, features={},
                created_at=now, updated_at=now,
            ))
            connection.execute(accounts.insert().values(
                id=1, name="Account", rgw_account_id="RGW123", rgw_user_uid="root",
                storage_endpoint_id=1, created_at=now, updated_at=now,
            ))
            connection.execute(users.insert().values(
                id=1, name="User", rgw_user_uid="user", rgw_access_key="root-key",
                rgw_secret_key="encrypted-test-secret", storage_endpoint_id=1,
                created_at=now, updated_at=now,
            ))
            connection.execute(metadata.insert(), [
                {
                    "id": index, "account_id": 1 if index % 2 else None,
                    "s3_user_id": None if index % 2 else 1,
                    "principal_name": "iam-user" if index % 2 else None,
                    "access_key_id": f"key-{index}", "name": f"name-{index}",
                    "notes": "keep notes", "created_at": now, "updated_at": now,
                    "expires_at": expires_at, "expiration_state": state,
                    "expiration_enforced_at": enforced_at,
                    "expiration_last_attempt_at": attempt_at, "expiration_last_error": error,
                }
                for index, (expires_at, state, enforced_at, attempt_at, error)
                in enumerate(cases, start=1)
            ])

        def read_rows():
            with engine.connect() as connection:
                return connection.execute(sa.select(metadata).order_by(metadata.c.id)).mappings().all()

        original = [dict(row) for row in read_rows()]
        expected = [dict(row) for row in original]
        expected[0]["expiration_state"] = "scheduled"
        expected[1]["expiration_state"] = "scheduled"
        expected[3].update(expiration_state=None, expiration_last_attempt_at=None, expiration_last_error=None)

        command.upgrade(config, _REVISION)
        assert read_rows() == expected
        assert _CONSTRAINT in {item["name"] for item in sa.inspect(engine).get_check_constraints(_TABLE)}

        for invalid in (
            {"expires_at": past, "expiration_state": None},
            {"expires_at": None, "expiration_state": "scheduled"},
            {"expires_at": past, "expiration_state": "unknown"},
        ):
            with pytest.raises(sa.exc.IntegrityError, match=_CONSTRAINT), engine.begin() as connection:
                connection.execute(metadata.update().where(metadata.c.id == 1).values(**invalid))

        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []

        command.downgrade(config, _PREVIOUS)
        assert _CONSTRAINT not in {item["name"] for item in sa.inspect(engine).get_check_constraints(_TABLE)}
        assert read_rows() == expected
        command.upgrade(config, _REVISION)
        assert read_rows() == expected
    finally:
        engine.dispose()
