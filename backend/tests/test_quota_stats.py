# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest

from app.utils.quota_stats import (
    extract_quota_limits,
    extract_rgw_account_bucket_quota_config,
    extract_rgw_account_limit,
    extract_rgw_account_positive_limit,
    extract_rgw_account_quota_config,
    extract_rgw_account_quota_limits,
    extract_rgw_account_quota_state,
    extract_rgw_user_positive_limit,
    extract_rgw_user_quota_config,
    extract_rgw_user_quota_limits,
    extract_rgw_user_quota_state,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (12, 12),
        (12.9, 12),
        (" 12 ", 12),
        ("12.9", 12),
        (None, None),
        (True, None),
        (0, None),
        (-1, None),
        ("", None),
        ("invalid", None),
        ({"value": 12}, None),
    ],
)
def test_extract_rgw_account_positive_limit_normalizes_supported_values(value, expected):
    assert extract_rgw_account_positive_limit({"max_buckets": value}, "max_buckets") == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"max_buckets": 12}, 12),
        ({"limits": {"max_buckets": " 8 "}}, 8),
        ({"max_buckets": 0, "limits": {"max_buckets": 6}}, 6),
        ({"limits": "invalid"}, None),
        (None, None),
    ],
)
def test_extract_rgw_account_positive_limit_reads_direct_and_nested_limits(payload, expected):
    assert extract_rgw_account_positive_limit(payload, "max_buckets") == expected


def test_extract_quota_limits_prefers_bytes_and_ignores_disabled_or_unlimited_values():
    assert extract_quota_limits(
        {
            "bucket_quota": {
                "enabled": True,
                "max_size": 4096,
                "max_size_kb": 8,
                "max_objects": 10,
            }
        },
        keys=("bucket_quota",),
    ) == (4096, 10)
    assert extract_quota_limits(
        {
            "bucket_quota": {
                "enabled": False,
                "max_size": 4096,
                "max_objects": 10,
            }
        },
        keys=("bucket_quota",),
    ) == (None, None)
    assert extract_quota_limits(
        {
            "bucket_quota": {
                "enabled": True,
                "max_size": 0,
                "max_size_kb": 0,
                "max_objects": -1,
            }
        },
        keys=("bucket_quota",),
    ) == (None, None)


def test_extract_rgw_account_quota_config_preserves_enabled_state_with_normalized_limits():
    assert extract_rgw_account_quota_config(
        {"quota": {"enabled": False, "max_size": 4096, "max_objects": 10}}
    ) == (False, None, None)
    assert extract_rgw_account_quota_config(
        {"quota": {"enabled": True, "max_size": "4096", "max_objects": "10"}}
    ) == (True, 4096, 10)
    assert extract_rgw_account_quota_config({}) == (None, None, None)


@pytest.mark.parametrize(("payload", "expected"), [
    ({"quota": {"enabled": False, "max_size": 4096, "max_objects": -1}}, (False, 4096, -1)),
    ({"account": {"account_quota": {"enabled": True, "max_size_bytes": 0, "max_objects": 0}}}, (True, 0, 0)),
    ({"quota": {"enabled": True, "max_size_kb": 12, "max_objects": 1}}, (True, 12288, 1)),
    ({"quota": {"enabled": True, "max_size_kb": -1, "max_objects": -1}}, (True, -1, -1)),
    ({"quota": {"enabled": False, "max_objects": 1}}, (False, None, 1)),
    ({}, (None, None, None)),
])
def test_extract_rgw_account_quota_state_preserves_rollback_values(payload, expected):
    assert extract_rgw_account_quota_state(payload) == expected


def test_extract_quota_limits_uses_strict_rgw_integer_parsing():
    assert extract_quota_limits(
        {
            "quota": {
                "enabled": "enabled",
                "max_size": "4096",
                "max_objects": "10",
            }
        }
    ) == (4096, 10)
    assert extract_quota_limits(
        {
            "quota": {
                "enabled": True,
                "max_size": "4096.5",
                "max_objects": "10.5",
            }
        }
    ) == (None, None)


def test_extract_rgw_account_limits_prefer_nested_account_payload():
    payload = {
        "quota": {"enabled": True, "max_size": 1, "max_objects": 2},
        "limits": {"max_buckets": 3},
        "account": {
            "quota": {"enabled": True, "max_size": 4096, "max_objects": 10},
            "limits": {"max_buckets": 8},
        },
    }

    assert extract_rgw_account_quota_limits(payload) == (4096, 10)
    assert extract_rgw_account_quota_config(payload) == (True, 4096, 10)
    assert extract_rgw_account_bucket_quota_config(
        {"account": {"bucket_quota": {"enabled": False, "max_objects": 9}}}
    ) == (False, None, None)
    assert extract_rgw_account_positive_limit(payload, "max_buckets") == 8


def test_extract_rgw_account_limit_preserves_direct_zero_and_nested_envelope():
    payload = {
        "max_users": 99,
        "account": {
            "max_users": 0,
            "limits": {"max_users": 8, "max_buckets": "20"},
        },
    }

    assert extract_rgw_account_limit(payload, "max_users") == 0
    assert extract_rgw_account_limit(payload, "max_buckets") == 20


def test_extract_rgw_user_limits_prefer_nested_user_and_support_split_payloads():
    nested_payload = {
        "user_quota": {"enabled": False, "max_size": 1, "max_objects": 2},
        "max_buckets": 3,
        "user": {
            "user_quota": {"enabled": True, "max_size": 4096, "max_objects": 10},
            "max_buckets": 8,
        },
    }
    split_payload = {
        "user": {"uid": "alice", "max_buckets": 7},
        "user_quota": {"enabled": True, "max_size": 8192, "max_objects": 20},
    }

    assert extract_rgw_user_quota_limits(nested_payload) == (4096, 10)
    assert extract_rgw_user_quota_config(nested_payload) == (True, 4096, 10)
    assert extract_rgw_user_positive_limit(nested_payload, "max_buckets") == 8
    assert extract_rgw_user_quota_limits(split_payload) == (8192, 20)
    assert extract_rgw_user_quota_config(split_payload) == (True, 8192, 20)
    assert extract_rgw_user_positive_limit(split_payload, "max_buckets") == 7


@pytest.mark.parametrize(("payload", "expected"), [
    ({"user_quota": {"enabled": False, "max_size": 4096, "max_objects": -1}}, (False, 4096, -1)),
    ({"user": {"quota": {"enabled": True, "max_size_bytes": 0, "max_objects": 0}}}, (True, 0, 0)),
    ({"user": {}, "user_quota": {"enabled": True, "max_size_kb": 12, "max_objects": 1}}, (True, 12288, 1)),
    ({"user_quota": {"enabled": True, "max_size_kb": -1, "max_objects": -1}}, (True, -1, -1)),
    ({"user_quota": {"enabled": False, "max_objects": 1}}, (False, None, 1)),
    ({}, (None, None, None)),
])
def test_extract_rgw_user_quota_state_preserves_rollback_values(payload, expected):
    assert extract_rgw_user_quota_state(payload) == expected
