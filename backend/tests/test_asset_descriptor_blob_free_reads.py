# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Descriptor listings project asset metadata without transferring image bytes."""

from __future__ import annotations

from sqlalchemy import event

from app.db import UiAsset, UiGroup, User
from app.services.asset_service import AssetService
from app.utils.time import utcnow
from uuid import uuid4


_AVATAR_PNG = b"\x89PNG\r\n\x1a\nlisting-bytes"
_ASSET_UPDATED_AT = utcnow()


def _seed_user_with_avatar(db_session) -> User:
    user = User(
        email=f"listing-{uuid4().hex[:8]}@example.com",
        full_name="Listing User",
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        UiAsset(
            owner_user_id=user.id,
            asset_kind="avatar",
            source="uploaded",
            content=_AVATAR_PNG,
            content_type="image/png",
            updated_at=_ASSET_UPDATED_AT,
        )
    )
    return user


def _capture_selects(db_session):
    queries: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture)
    return queries, capture


def _assert_blob_free(query: str) -> None:
    # The usable-image presence is computed in SQL; the bytes themselves are
    # never part of the projection column list.
    assert "length(" in query
    assert "ui_assets.content," not in query


def test_user_descriptor_listing_selects_no_blob(db_session):
    users = [_seed_user_with_avatar(db_session) for _ in range(3)]
    db_session.commit()

    queries, capture = _capture_selects(db_session)
    try:
        descriptors = AssetService(db_session).user_avatar_descriptors(users)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture)

    asset_queries = [query for query in queries if "ui_assets" in query]
    # One batched read for the whole listing.
    assert len(asset_queries) == 1
    _assert_blob_free(asset_queries[0])

    for user in users:
        descriptor = descriptors[int(user.id)]
        assert descriptor.source == "uploaded"
        assert descriptor.url == f"/users/{user.id}/avatar?v={int(_ASSET_UPDATED_AT.timestamp())}"


def test_single_descriptor_reads_and_image_route_keep_their_contracts(db_session):
    user = _seed_user_with_avatar(db_session)
    db_session.commit()

    queries, capture = _capture_selects(db_session)
    try:
        descriptor = AssetService(db_session).user_avatar_descriptor(user)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture)

    asset_queries = [query for query in queries if "ui_assets" in query]
    assert len(asset_queries) == 1
    _assert_blob_free(asset_queries[0])
    assert descriptor.source == "uploaded"

    # The image route still serves the stored bytes with the versioned URL.
    content, content_type, version = AssetService(db_session).user_avatar_image_for_viewer(
        user, int(user.id)
    )
    assert content == _AVATAR_PNG
    assert content_type == "image/png"
    assert version == str(int(_ASSET_UPDATED_AT.timestamp()))


def test_group_descriptor_listing_selects_no_blob(db_session):
    group = UiGroup(name=f"listing-group-{uuid4().hex[:8]}")
    db_session.add(group)
    db_session.flush()
    db_session.add(
        UiAsset(
            owner_ui_group_id=group.id,
            asset_kind="avatar",
            source="uploaded",
            content=_AVATAR_PNG,
            content_type="image/png",
            updated_at=_ASSET_UPDATED_AT,
        )
    )
    db_session.commit()

    queries, capture = _capture_selects(db_session)
    try:
        descriptors = AssetService(db_session).group_avatar_descriptors([group])
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture)

    asset_queries = [query for query in queries if "ui_assets" in query]
    assert len(asset_queries) == 1
    _assert_blob_free(asset_queries[0])

    descriptor = descriptors[int(group.id)]
    assert descriptor.source == "uploaded"
    assert descriptor.url == f"/admin/groups/{group.id}/avatar?v={int(_ASSET_UPDATED_AT.timestamp())}"