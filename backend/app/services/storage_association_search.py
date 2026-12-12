# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from sqlalchemy import exists, or_
from sqlalchemy.sql import ColumnElement

from app.db import (
    S3Account,
    S3AccountTag,
    S3Connection,
    S3ConnectionTag,
    S3User,
    S3UserTag,
    TagDefinition,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
)
from app.utils.sql_search import text_search_predicate


def storage_association_search_filters(
    resource: type[S3Account] | type[S3User] | type[S3Connection],
    value: str,
    *,
    exact: bool,
) -> tuple[ColumnElement[bool], ...]:
    """Match direct UI principals and tags without multiplying resource rows."""
    if resource is S3Account:
        user_link, group_link, tag_link = UserS3Account, UiGroupS3Account, S3AccountTag
        user_fk, group_fk, tag_fk = user_link.account_id, group_link.account_id, tag_link.account_id
    elif resource is S3User:
        user_link, group_link, tag_link = UserS3User, UiGroupS3User, S3UserTag
        user_fk, group_fk, tag_fk = user_link.s3_user_id, group_link.s3_user_id, tag_link.s3_user_id
    else:
        user_link, group_link, tag_link = UserS3Connection, UiGroupS3Connection, S3ConnectionTag
        user_fk = user_link.s3_connection_id
        group_fk = group_link.s3_connection_id
        tag_fk = tag_link.s3_connection_id

    return (
        exists().where(
            user_fk == resource.id,
            user_link.user_id == User.id,
            or_(
                text_search_predicate(User.email, value, exact=exact),
                text_search_predicate(User.full_name, value, exact=exact),
            ),
        ).correlate(resource),
        exists().where(
            group_fk == resource.id,
            group_link.group_id == UiGroup.id,
            text_search_predicate(UiGroup.name, value, exact=exact),
        ).correlate(resource),
        exists().where(
            tag_fk == resource.id,
            tag_link.tag_definition_id == TagDefinition.id,
            text_search_predicate(TagDefinition.label, value, exact=exact),
        ).correlate(resource),
    )
