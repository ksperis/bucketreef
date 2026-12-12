# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from collections.abc import Set
from typing import Literal, Optional

from pydantic import Field, model_validator

from app.models.base import ApiModel
from app.models.filter_contract import (
    BOOLEAN_FILTER_OPS,
    NUMERIC_FILTER_OPS,
    TEXT_FILTER_OPS,
    FilterMatch,
    FilterOp,
    FilterValue,
    validate_filter_value,
)


UserFilterField = Literal[
    "uid",
    "tenant",
    "account_id",
    "account_name",
    "full_name",
    "email",
    "suspended",
    "max_buckets",
    "quota_max_size_bytes",
    "quota_max_objects",
    "quota_usage_size_percent",
    "quota_usage_object_percent",
]
AccountFilterField = Literal[
    "account_id",
    "account_name",
    "email",
    "max_users",
    "max_buckets",
    "quota_max_size_bytes",
    "quota_max_objects",
    "quota_usage_size_percent",
    "quota_usage_object_percent",
    "bucket_count",
    "user_count",
]
USER_TEXT_FILTER_FIELDS: frozenset[UserFilterField] = frozenset(
    {"uid", "tenant", "account_id", "account_name", "full_name", "email"}
)
USER_BOOLEAN_FILTER_FIELDS: frozenset[UserFilterField] = frozenset({"suspended"})
USER_NUMERIC_FILTER_FIELDS: frozenset[UserFilterField] = frozenset(
    {
        "max_buckets",
        "quota_max_size_bytes",
        "quota_max_objects",
        "quota_usage_size_percent",
        "quota_usage_object_percent",
    }
)
ACCOUNT_TEXT_FILTER_FIELDS: frozenset[AccountFilterField] = frozenset(
    {"account_id", "account_name", "email"}
)
ACCOUNT_NUMERIC_FILTER_FIELDS: frozenset[AccountFilterField] = frozenset(
    {
        "max_users",
        "max_buckets",
        "quota_max_size_bytes",
        "quota_max_objects",
        "quota_usage_size_percent",
        "quota_usage_object_percent",
        "bucket_count",
        "user_count",
    }
)


def _validate_filter_rule(
    field: str,
    op: FilterOp,
    value: Optional[FilterValue],
    *,
    subject: str,
    text_fields: Set[str],
    numeric_fields: Set[str],
    boolean_fields: Set[str] = frozenset(),
) -> None:
    if field in text_fields:
        allowed_ops = TEXT_FILTER_OPS
    elif field in boolean_fields:
        allowed_ops = BOOLEAN_FILTER_OPS
    elif field in numeric_fields:
        allowed_ops = NUMERIC_FILTER_OPS
    else:
        raise ValueError(f"{subject} field '{field}' has no filter contract.")
    if op not in allowed_ops:
        raise ValueError(f"{subject} field '{field}' does not support op '{op}'.")
    validate_filter_value(op, value, subject=subject)


class CephAdminUserFilterRule(ApiModel):
    field: UserFilterField
    op: FilterOp
    value: Optional[FilterValue] = None

    @model_validator(mode="after")
    def validate_rule(self):
        _validate_filter_rule(
            self.field,
            self.op,
            self.value,
            subject="User",
            text_fields=USER_TEXT_FILTER_FIELDS,
            numeric_fields=USER_NUMERIC_FILTER_FIELDS,
            boolean_fields=USER_BOOLEAN_FILTER_FIELDS,
        )
        return self


class CephAdminUserFilterQuery(ApiModel):
    match: FilterMatch = "all"
    rules: list[CephAdminUserFilterRule] = Field(default_factory=list)


class CephAdminAccountFilterRule(ApiModel):
    field: AccountFilterField
    op: FilterOp
    value: Optional[FilterValue] = None

    @model_validator(mode="after")
    def validate_rule(self):
        _validate_filter_rule(
            self.field,
            self.op,
            self.value,
            subject="Account",
            text_fields=ACCOUNT_TEXT_FILTER_FIELDS,
            numeric_fields=ACCOUNT_NUMERIC_FILTER_FIELDS,
        )
        return self


class CephAdminAccountFilterQuery(ApiModel):
    match: FilterMatch = "all"
    rules: list[CephAdminAccountFilterRule] = Field(default_factory=list)
