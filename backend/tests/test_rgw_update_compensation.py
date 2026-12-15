# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest

from app.core.domain_errors import CompensationFailureError
from app.services.rgw_update_compensation import compensate_failed_rgw_update


@pytest.mark.parametrize("subject", ["account", "user"])
def test_failed_rgw_update_rolls_back_locally_and_restores_attempted_mutations(
    db_session, monkeypatch, subject,
):
    events = []
    original = RuntimeError("local persistence failed")
    monkeypatch.setattr(db_session, "rollback", lambda: events.append("local"))

    with pytest.raises(RuntimeError) as error:
        with compensate_failed_rgw_update(db_session, subject=subject, resource_id=1) as register:
            register("limits", lambda: events.append("limits"))
            register("quota", lambda: events.append("quota"))
            raise original

    assert error.value is original
    assert events == ["local", "quota", "limits"]


@pytest.mark.parametrize(("local_failure", "remote_failure"), [(False, True), (True, False), (True, True)])
def test_failed_restore_does_not_skip_other_compensation(
    db_session, monkeypatch, local_failure, remote_failure,
):
    events = []
    original = RuntimeError("remote response lost")

    def rollback():
        events.append("local")
        if local_failure:
            raise RuntimeError("local rollback failed")

    def restore_quota():
        events.append("quota")
        if remote_failure:
            raise RuntimeError("restore failed")

    monkeypatch.setattr(db_session, "rollback", rollback)

    with pytest.raises(CompensationFailureError) as error:
        with compensate_failed_rgw_update(db_session, subject="account", resource_id=1) as register:
            register("limits", lambda: events.append("limits"))
            register("quota", restore_quota)
            raise original

    assert error.value.__cause__ is original
    assert events == ["local", "quota", "limits"]


def test_success_does_not_restore_remote_state(db_session, monkeypatch):
    monkeypatch.setattr(db_session, "rollback", lambda: pytest.fail("unexpected rollback"))
    with compensate_failed_rgw_update(db_session, subject="user", resource_id=1) as register:
        register("quota", lambda: pytest.fail("unexpected remote restoration"))
