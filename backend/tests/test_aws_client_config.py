# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import pytest

from app.services.aws_client_config import build_aws_config
from app.services import aws_client_config, rgw_iam, s3_client, sns_client, sts_service


def _assert_interactive_config(config):
    assert config.connect_timeout == 2.0
    assert config.read_timeout == 5.0
    assert config.retries["total_max_attempts"] == 2


def test_interactive_aws_config_has_bounded_timeouts_and_attempts():
    config = build_aws_config(request_profile="interactive")

    assert config.connect_timeout == 2.0
    assert config.read_timeout == 5.0
    assert config.retries["mode"] == "standard"
    assert config.retries["total_max_attempts"] == 2


def test_interactive_aws_config_preserves_service_options():
    config = build_aws_config(
        request_profile="interactive",
        s3={"addressing_style": "path"},
        user_agent_extra="bucketreef-test",
    )

    assert config.s3["addressing_style"] == "path"
    assert config.user_agent_extra == "bucketreef-test"


@pytest.mark.parametrize(
    ("supported_options", "expected_checksum_options"),
    [
        (set(), {}),
        (
            {
                "request_checksum_calculation",
                "response_checksum_validation",
            },
            {
                "request_checksum_calculation": "when_required",
                "response_checksum_validation": "when_required",
            },
        ),
    ],
)
def test_interactive_aws_config_matches_botocore_checksum_capabilities(
    monkeypatch,
    supported_options,
    expected_checksum_options,
):
    class FakeConfig:
        OPTION_DEFAULTS = {option: None for option in supported_options}

        def __init__(self, **kwargs):
            self.kwargs = kwargs

    monkeypatch.setattr(aws_client_config, "Config", FakeConfig)

    config = aws_client_config.build_aws_config(request_profile="interactive")

    actual_checksum_options = {
        name: value
        for name, value in config.kwargs.items()
        if name.endswith("checksum_calculation")
        or name.endswith("checksum_validation")
    }
    assert actual_checksum_options == expected_checksum_options
    assert config.kwargs["signature_version"] == "s3v4"


def test_s3_iam_sns_and_sts_clients_share_interactive_profile(monkeypatch):
    captured: dict[str, object] = {}

    def fake_client(service_name, **kwargs):
        captured[service_name] = kwargs["config"]
        return object()

    for module in (s3_client, rgw_iam, sns_client, sts_service):
        monkeypatch.setattr(module.boto3, "client", fake_client)

    s3_client.get_s3_client("AK", "SK", endpoint="https://s3.example.test")
    rgw_iam.get_iam_client("AK", "SK", endpoint="https://iam.example.test")
    sns_client.get_sns_client("AK", "SK", endpoint="https://sns.example.test")
    sts_service.get_sts_client("AK", "SK", endpoint="https://sts.example.test")

    assert set(captured) == {"s3", "iam", "sns", "sts"}
    for config in captured.values():
        _assert_interactive_config(config)


def test_iam_sns_and_sts_clients_explicitly_request_interactive_profile(monkeypatch):
    requests: list[dict[str, object]] = []

    def fake_build_aws_config(**kwargs):
        requests.append(kwargs)
        return object()

    def fake_client(_service_name, **_kwargs):
        return object()

    for module in (rgw_iam, sns_client, sts_service):
        monkeypatch.setattr(module, "build_aws_config", fake_build_aws_config)
        monkeypatch.setattr(module.boto3, "client", fake_client)

    rgw_iam.get_iam_client("AK", "SK", endpoint="https://iam.example.test")
    sns_client.get_sns_client("AK", "SK", endpoint="https://sns.example.test")
    sts_service.get_sts_client("AK", "SK", endpoint="https://sts.example.test")

    assert requests == [{"request_profile": "interactive"}] * 3


def test_s3_client_selects_long_running_profile(monkeypatch):
    captured = {}

    def fake_client(_service_name, **kwargs):
        captured["config"] = kwargs["config"]
        return object()

    monkeypatch.setattr(s3_client.boto3, "client", fake_client)

    s3_client.get_s3_client(
        "AK",
        "SK",
        endpoint="https://s3.example.test",
        request_profile="long_running",
    )

    assert captured["config"].read_timeout == 60.0
