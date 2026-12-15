# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import pytest

from app.db import ManagedPrivateAccess, User
from app.core.domain_enums import UserRole
from app.models.iam import AccessKey
from app.models.s3_user import S3UserAccessKey
from app.services.managed_private_access_query_service import (
    ManagedPrivateAccessQueryService,
)


def _user(db_session, email: str) -> User:
    user = User(
        email=email,
        hashed_password="x",
        role=UserRole.UI_SUPERADMIN.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    return user


def _provisioning(
    *,
    owner: User,
    source_kind: str = "account",
    source_id: int = 41,
    state: str = "active",
    username: str = "managed-user",
    access_key_id: str = "AK-MANAGED",
) -> ManagedPrivateAccess:
    return ManagedPrivateAccess(
        owner_user_id=owner.id,
        source_context_type=source_kind,
        source_context_id=source_id,
        remote_principal_type="iam_user",
        remote_principal_identifier=username,
        iam_username=username,
        access_key_id=access_key_id,
        state=state,
    )


@pytest.mark.parametrize(
    "state",
    ["provisioning", "active", "deleting", "cleanup_pending"],
)
def test_queries_include_all_active_lifecycle_states(db_session, state):
    owner = _user(db_session, f"{state}@example.test")
    provisioning = _provisioning(owner=owner, state=state)
    db_session.add(provisioning)
    db_session.commit()

    queries = ManagedPrivateAccessQueryService(db_session)

    assert queries.managed_iam_users("account", 41, {"managed-user", "unknown"}) == {"managed-user": provisioning}
    assert queries.managed_key("account", 41, "AK-MANAGED") == provisioning
    key = AccessKey(access_key_id="AK-MANAGED")
    queries.annotate_managed_keys([key], "account", 41, iam_username="managed-user")
    assert key.is_private_access_managed
    assert key.management_source == "private_access"
    assert key.management_owner == owner.email
    assert queries.has_active_source("account", 41) is True
    assert queries.active_for_source(owner.id, "account", 41) == provisioning


def test_queries_exclude_failed_provisioning(db_session):
    owner = _user(db_session, "failed@example.test")
    failed = _provisioning(owner=owner, state="failed")
    db_session.add(failed)
    db_session.commit()

    queries = ManagedPrivateAccessQueryService(db_session)

    assert queries.managed_iam_users("account", 41, {"managed-user"}) == {}
    assert queries.managed_key("account", 41, "AK-MANAGED") is None
    key = AccessKey(access_key_id="AK-MANAGED")
    queries.annotate_managed_keys([key], "account", 41, iam_username="managed-user")
    assert not key.is_private_access_managed
    assert key.management_source is None
    assert queries.has_active_source("account", 41) is False
    assert queries.active_for_source(owner.id, "account", 41) is None


def test_queries_scope_results_to_source_and_owner(db_session):
    owner = _user(db_session, "owner@example.test")
    other_owner = _user(db_session, "other@example.test")
    target = _provisioning(owner=owner, source_kind="s3_user", source_id=7)
    other = _provisioning(
        owner=other_owner,
        source_kind="s3_user",
        source_id=7,
        username="other-user",
        access_key_id="AK-OTHER",
    )
    db_session.add_all([target, other])
    db_session.commit()

    queries = ManagedPrivateAccessQueryService(db_session)

    assert queries.managed_iam_users("s3_user", 7, {"managed-user", "other-user"}) == {
        "managed-user": target, "other-user": other,
    }
    assert queries.managed_iam_users("account", 7, {"managed-user", "other-user"}) == {}
    assert queries.managed_iam_users("s3_user", 7, set()) == {}
    assert queries.managed_key("s3_user", 7, "AK-MANAGED") == target
    keys = [S3UserAccessKey(access_key_id=key_id) for key_id in ("AK-MANAGED", "AK-OTHER", "AK-UNMANAGED")]
    queries.annotate_managed_keys(keys, "s3_user", 7)
    assert [key.is_private_access_managed for key in keys] == [True, True, False]
    assert [key.management_source for key in keys] == ["private_access", "private_access", None]
    assert [key.management_owner for key in keys] == [owner.email, other_owner.email, None]
    assert queries.has_active_source("s3_user", 7) is True
    assert queries.active_for_source(owner.id, "s3_user", 7) == target
    assert queries.active_for_source(other_owner.id, "s3_user", 7) == other
    assert queries.managed_key("account", 7, "AK-MANAGED") is None
    assert queries.has_active_source("account", 7) is False


@pytest.mark.parametrize("source_kind,management_source", [("account", "private_access"), ("connection", "private_connection")])
def test_iam_key_annotations_respect_principal_and_source(db_session, source_kind, management_source):
    owner = _user(db_session, "owner@example.test")
    other_owner = _user(db_session, "other@example.test")
    owner.full_name = "Managed owner"
    target = _provisioning(owner=owner, source_kind=source_kind)
    other = _provisioning(
        owner=other_owner, source_kind=source_kind,
        username="other-user", access_key_id="AK-OTHER",
    )
    foreign = _provisioning(owner=owner, source_kind=source_kind, source_id=42, access_key_id="AK-FOREIGN")
    db_session.add_all([target, other, foreign])
    db_session.commit()

    keys = [AccessKey(access_key_id=key_id) for key_id in ("AK-MANAGED", "AK-OTHER", "AK-FOREIGN", "AK-UNKNOWN")]
    ManagedPrivateAccessQueryService(db_session).annotate_managed_keys(
        keys, source_kind, 41, iam_username="managed-user",
    )

    assert [key.is_private_access_managed for key in keys] == [True, False, False, False]
    assert [key.management_source for key in keys] == [management_source, None, None, None]
    assert [key.management_owner for key in keys] == ["Managed owner", None, None, None]
