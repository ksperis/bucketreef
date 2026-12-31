# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""The frontend bucket filter registry must mirror the backend listing contracts."""
import re
from pathlib import Path
from typing import get_args

import pytest

from app.models.bucket_filter import (
    BUCKET_BOOLEAN_FILTER_FIELDS,
    BUCKET_TEXT_FILTER_FIELDS,
    BucketFeatureKey,
    BucketFilterField,
)
from app.models.filter_contract import NUMERIC_FILTER_OPS
from app.services.bucket_listing_enrichment import COLUMN_DETAIL_KEYS
from app.services.bucket_listing_shared import BUCKET_STATS_REQUIRED_FILTER_FIELDS


def _registry_source() -> str:
    path = (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "src"
        / "features"
        / "shared"
        / "bucketOpsFilterRegistry.ts"
    )
    return path.read_text(encoding="utf-8")


_SECTION_PATTERN = re.compile(
    r'id: "(?P<section>\w+)",\s*'
    r'title: "[^"]*",\s*'
    r'scope: "(?P<scope>\w+)",\s*'
    r'requiresStats: (?P<requires_stats>true|false),\s*'
    r'rows: \[(?P<rows>.*?)\],\s*'
    r'\}',
    re.DOTALL,
)
_ROW_PATTERN = re.compile(
    r'minField: "(?P<min>\w+)", '
    r'maxField: "(?P<max>\w+)", '
    r'apiField: "(?P<api>\w+)"'
)
_DETAIL_PATTERN = re.compile(
    r'\{ id: "(?P<id>\w+)", label: "[^"]+", '
    r'feature: "(?P<feature>\w+)", include: "(?P<include>\w+)" \}'
)


def _metric_sections(source: str) -> list[dict]:
    sections = []
    for match in _SECTION_PATTERN.finditer(source):
        sections.append(
            {
                "section": match.group("section"),
                "scope": match.group("scope"),
                "requires_stats": match.group("requires_stats") == "true",
                "rows": [
                    {
                        "min": row.group("min"),
                        "max": row.group("max"),
                        "api": row.group("api"),
                    }
                    for row in _ROW_PATTERN.finditer(match.group("rows"))
                ],
            }
        )
    assert sections, "no metric sections found in the frontend registry"
    return sections


def _numeric_filter_fields() -> set[str]:
    return (
        set(get_args(BucketFilterField))
        - BUCKET_TEXT_FILTER_FIELDS
        - BUCKET_BOOLEAN_FILTER_FIELDS
        - {"tag"}
    )


def test_frontend_metric_dimensions_use_valid_backend_fields_and_ops():
    """Every declared metric dimension maps to a backend numeric field the
    gte/lte operators the frontend derives accept."""
    source = _registry_source()
    sections = _metric_sections(source)
    numeric_fields = _numeric_filter_fields()
    assert {"gte", "lte"} <= set(NUMERIC_FILTER_OPS)

    state_fields: list[str] = []
    api_fields: list[str] = []
    for section in sections:
        assert section["rows"], f"section '{section['section']}' declares no rows"
        for row in section["rows"]:
            assert row["api"] in numeric_fields, (
                f"metric row {row['min']}/{row['max']} uses unknown field '{row['api']}'"
            )
            state_fields.extend([row["min"], row["max"]])
            api_fields.append(row["api"])

    assert len(state_fields) == len(set(state_fields)), "state fields declared twice"
    assert len(api_fields) == len(set(api_fields)), "API field reused by several dimensions"


def test_frontend_stats_required_fields_match_backend_evaluation_set():
    """Sections flagged requiresStats must evaluate exactly the fields the
    backend computes against usage stats before pagination."""
    source = _registry_source()
    stats_fields = {
        row["api"]
        for section in _metric_sections(source)
        if section["requires_stats"]
        for row in section["rows"]
    }
    assert stats_fields == set(BUCKET_STATS_REQUIRED_FILTER_FIELDS)


def test_frontend_feature_labels_match_backend_feature_keys():
    source = _registry_source()
    match = re.search(
        r"export const BUCKET_FEATURE_LABELS = \{(.*?)\} as const", source, re.DOTALL
    )
    assert match is not None, "BUCKET_FEATURE_LABELS not found in the frontend registry"
    label_keys = set(re.findall(r'^\s*(\w+): "', match.group(1), re.MULTILINE))
    assert label_keys == set(get_args(BucketFeatureKey))


def test_frontend_feature_detail_columns_match_backend_include_tokens():
    """Detail columns declare the exact include tokens and capability gates
    the listing enrichment serves."""
    source = _registry_source()
    columns = [
        {
            "id": match.group("id"),
            "feature": match.group("feature"),
            "include": match.group("include"),
        }
        for match in _DETAIL_PATTERN.finditer(source)
    ]
    assert columns, "no feature detail columns found in the frontend registry"

    assert len({column["id"] for column in columns}) == len(columns)
    includes = {column["include"] for column in columns}
    assert includes == set(COLUMN_DETAIL_KEYS)

    feature_keys = set(get_args(BucketFeatureKey))
    for column in columns:
        assert column["feature"] in feature_keys, (
            f"detail column '{column['id']}' gated by unknown feature '{column['feature']}'"
        )


@pytest.mark.parametrize(
    ("scope", "expected_sections"),
    [
        ("bucket", {"usage", "quota", "quota_usage"}),
        ("owner_usage", {"owner_usage", "owner_usage_percent"}),
        ("owner_quota", {"owner_quota"}),
    ],
)
def test_frontend_metric_scopes_partition_the_sections(scope: str, expected_sections: set[str]):
    sections = {
        section["section"]
        for section in _metric_sections(_registry_source())
        if section["scope"] == scope
    }
    assert sections == expected_sections