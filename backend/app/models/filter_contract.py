# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from typing import Literal, get_args


FilterMatch = Literal["all", "any"]
TextFilterOp = Literal[
    "eq",
    "neq",
    "contains",
    "starts_with",
    "ends_with",
    "in",
    "not_in",
    "is_null",
    "not_null",
]
FilterOp = Literal[TextFilterOp, "gt", "gte", "lt", "lte"]
FilterValue = str | int | float | bool | list[str] | list[int] | list[float] | list[bool]

TEXT_FILTER_OPS = frozenset(get_args(TextFilterOp))
BOOLEAN_FILTER_OPS = frozenset({"eq", "neq", "in", "not_in", "is_null", "not_null"})
NUMERIC_FILTER_OPS = BOOLEAN_FILTER_OPS | {"gt", "gte", "lt", "lte"}


def validate_filter_value(op: str, value: FilterValue | None, *, subject: str) -> None:
    if op in {"is_null", "not_null"}:
        if value is not None:
            raise ValueError(f"{subject} null-check filter rule does not accept value.")
        return
    if value is None:
        raise ValueError(f"{subject} filter rule requires value.")
    if op in {"in", "not_in"}:
        if not isinstance(value, list):
            raise ValueError(f"{subject} in/not_in filter rule requires a list value.")
    elif isinstance(value, list):
        raise ValueError(f"{subject} scalar filter rule does not accept a list value.")
