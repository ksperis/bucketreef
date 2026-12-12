# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from sqlalchemy import and_, or_
from sqlalchemy.sql import ColumnElement

from app.db import (
    S3Account,
    S3Connection,
    S3User,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
)


def principal_storage_search_filters(
    principal: type[User] | type[UiGroup],
    pattern: str,
) -> tuple[ColumnElement[bool], ...]:
    """Match direct storage associations without multiplying principal rows."""
    if principal is User:
        account_link = UserS3Account
        s3_user_link = UserS3User
        connection_link = UserS3Connection
    else:
        account_link = UiGroupS3Account
        s3_user_link = UiGroupS3User
        connection_link = UiGroupS3Connection

    return (
        principal.account_links.any(
            account_link.account.has(
                or_(S3Account.name.ilike(pattern), S3Account.rgw_account_id.ilike(pattern))
            )
        ),
        principal.s3_user_links.any(
            s3_user_link.s3_user.has(
                or_(S3User.name.ilike(pattern), S3User.rgw_user_uid.ilike(pattern))
            )
        ),
        principal.s3_connection_links.any(
            connection_link.connection.has(
                and_(S3Connection.is_shared.is_(True), S3Connection.name.ilike(pattern))
            )
        ),
    )
