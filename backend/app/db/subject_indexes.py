# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Shared builders for the polymorphic-subject telemetry pattern.

The cost and quota collection tables measure one storage endpoint, per time
bucket, for exactly one subject: either an S3 account or an S3 user. The
five tables using this pattern repeat the same subject-kind CHECK
constraint, the same pair of partial unique indexes and the same pair of
query indexes. This module is the single source of truth for that pattern
so telemetry tables reuse it instead of copying DDL declarations.

Every builder returns the same SQLAlchemy objects the inline declarations
used, so the generated DDL stays strictly identical.
"""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, text


_SUBJECT_KIND_CHECK = (
    "(s3_account_id IS NOT NULL AND s3_user_id IS NULL) OR "
    "(s3_account_id IS NULL AND s3_user_id IS NOT NULL)"
)
_ACCOUNT_SUBJECT_WHERE = "s3_account_id IS NOT NULL AND s3_user_id IS NULL"
_USER_SUBJECT_WHERE = "s3_user_id IS NOT NULL AND s3_account_id IS NULL"


def subject_kind_check(table_name: str) -> CheckConstraint:
    """CHECK enforcing that exactly one of s3_account_id / s3_user_id is set."""
    return CheckConstraint(_SUBJECT_KIND_CHECK, name=f"ck_{table_name}_subject_kind")


def subject_unique_indexes(
    table_name: str,
    *,
    time_column: str | None = None,
    extra_columns: tuple[str, ...] = (),
) -> tuple[Index, Index]:
    """Unique partial indexes enforcing one row per endpoint and time bucket.

    ``time_column`` leads both indexes when the table buckets rows in time
    (``day`` or ``hour_ts``); ``extra_columns`` trailing columns (such as
    ``source``) extend both indexes identically.
    """
    time_columns = (time_column,) if time_column is not None else ()

    def build(subject: str, subject_column: str, where: str) -> Index:
        return Index(
            f"uq_{table_name}_{subject}",
            *time_columns,
            "storage_endpoint_id",
            subject_column,
            *extra_columns,
            unique=True,
            postgresql_where=text(where),
            sqlite_where=text(where),
        )

    return (
        build("account", "s3_account_id", _ACCOUNT_SUBJECT_WHERE),
        build("user", "s3_user_id", _USER_SUBJECT_WHERE),
    )


def subject_query_indexes(
    table_name: str,
    *,
    time_column: str | None = None,
    time_name: str | None = None,
) -> tuple[Index, Index]:
    """Query indexes for (storage_endpoint_id, time bucket, subject) lookups.

    ``time_name`` overrides the index-name time segment when it differs from
    the column name (the ``hour_ts`` columns index as ``hour``).
    """
    time_columns = (time_column,) if time_column is not None else ()
    name_segment = time_name if time_name is not None else time_column
    name_time = f"_{name_segment}" if name_segment else ""

    def build(subject: str, subject_column: str) -> Index:
        return Index(
            f"ix_{table_name}_endpoint{name_time}_{subject}",
            "storage_endpoint_id",
            *time_columns,
            subject_column,
        )

    return (
        build("account", "s3_account_id"),
        build("user", "s3_user_id"),
    )