# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests_ceph_functional.conftest import (
    _grant_account_access_to_user,
    _provision_account,
    _select_storage_endpoint,
    _writable_account_links,
    _writable_s3_user_links,
)
from tests_ceph_functional.test_browser_clipboard_flow import _grant_account_root_access


@pytest.mark.parametrize("portal_role", [None, "portal_manager"])
def test_account_fixture_grants_portal_only_when_requested_before_login(portal_role) -> None:
    admin = Mock()
    admin.post.side_effect = [{"id": 12, "rgw_account_id": "RGW-test"}, {"id": 7}]
    admin.get.return_value = {"items": [{"id": 3, "email": "ci@example.test", "account_links": []}]}
    authenticator = Mock()

    def login(email, password):
        links = admin.patch.call_args.kwargs["json"]["account_links"]
        assert admin.patch.call_args.args == ("/admin/users/7",)
        assert links == [{"account_id": 12, "manager_role": "account_administrator",
                          "portal_role": portal_role, "allow_manager_browser_data_access": True}]
        return "authenticated-session"

    authenticator.login.side_effect = login
    context = _provision_account(
        admin, authenticator,
        SimpleNamespace(test_prefix="ci", super_admin_email="ci@example.test"), Mock(), 1,
        **({"portal_role": portal_role} if portal_role else {}),
    )
    assert context.manager_session == "authenticated-session"
    assert admin.patch.call_args_list[0].kwargs["json"]["account_links"][0]["portal_role"] is None


def test_select_storage_endpoint_prefers_configured_name() -> None:
    endpoints = [
        {"id": 1, "name": "default", "is_default": True},
        {"id": 2, "name": "Lab Ceph", "is_default": False},
    ]

    selected = _select_storage_endpoint(endpoints, preferred_name=" lab ceph ")

    assert selected == endpoints[1]


def test_select_storage_endpoint_falls_back_to_default() -> None:
    endpoints = [
        {"id": 1, "name": "secondary", "is_default": False},
        {"id": 2, "name": "default", "is_default": True},
    ]

    selected = _select_storage_endpoint(endpoints, preferred_name=None)

    assert selected == endpoints[1]


def test_grant_account_root_access_preserves_existing_account_links() -> None:
    class StubAdminSession:
        def __init__(self) -> None:
            self.updated: tuple[str, dict, int] | None = None

        def get(self, path: str, *, params: dict) -> dict:
            assert path == "/admin/users"
            assert params == {"page": 1, "page_size": 200}
            return {
                "items": [
                    {
                        "id": 7,
                        "account_links": [
                            {
                                "account_id": 11,
                                "manager_role": "account_administrator",
                                "portal_role": "portal_user",
                                "allow_manager_browser_data_access": True,
                            }
                        ],
                    }
                ]
            }

        def patch(self, path: str, *, json: dict, expected_status: int) -> None:
            self.updated = (path, json, expected_status)

    session = StubAdminSession()

    _grant_account_root_access(session, user_id=7, account_id=12)  # type: ignore[arg-type]

    assert session.updated == (
        "/admin/users/7",
        {
            "account_links": [
                {
                    "account_id": 11,
                    "manager_role": "account_administrator",
                    "portal_role": "portal_user",
                    "allow_manager_browser_data_access": True,
                },
                {
                    "account_id": 12,
                    "manager_role": "account_administrator",
                    "portal_role": None,
                    "allow_manager_browser_data_access": True,
                },
            ]
        },
        200,
    )


def test_grant_account_access_to_user_preserves_existing_account_links() -> None:
    class StubAdminSession:
        def __init__(self) -> None:
            self.updated: tuple[str, dict, int] | None = None

        def get(self, path: str, *, params: dict) -> dict:
            assert path == "/admin/users"
            assert params == {"page": 1, "page_size": 200}
            return {
                "items": [
                    {
                        "id": 3,
                        "account_links": [
                            {
                                "account_id": 21,
                                "manager_role": "account_administrator",
                                "portal_role": "portal_manager",
                                "allow_manager_browser_data_access": False,
                            }
                        ],
                    }
                ]
            }

        def patch(self, path: str, *, json: dict, expected_status: int) -> None:
            self.updated = (path, json, expected_status)

    session = StubAdminSession()

    _grant_account_access_to_user(  # type: ignore[arg-type]
        session,
        user_id=3,
        account_id=22,
    )

    assert session.updated == (
        "/admin/users/3",
        {
            "account_links": [
                {
                    "account_id": 21,
                    "manager_role": "account_administrator",
                    "portal_role": "portal_manager",
                    "allow_manager_browser_data_access": False,
                },
                {
                    "account_id": 22,
                    "manager_role": "account_administrator",
                    "portal_role": None,
                    "allow_manager_browser_data_access": True,
                },
            ]
        },
        200,
    )


def test_writable_link_projection_drops_server_managed_display_fields() -> None:
    account_links = _writable_account_links(
        [
            {
                "account_id": 11,
                "manager_role": "account_administrator",
                "portal_role": "portal_user",
                "allow_manager_browser_data_access": True,
                "browser_mode": "portal",
                "name": "Example account",
                "rgw_account_id": "RGW-test",
            }
        ]
    )
    assert account_links == [
        {
            "account_id": 11,
            "manager_role": "account_administrator",
            "portal_role": "portal_user",
            "allow_manager_browser_data_access": True,
            "browser_mode": "portal",
        }
    ]

    s3_user_links = _writable_s3_user_links(
        [
            {
                "s3_user_id": 5,
                "manager_access": True,
                "allow_manager_browser_data_access": False,
                "browser_mode": "personal_key",
                "name": "svc-account",
            }
        ]
    )
    assert s3_user_links == [
        {
            "s3_user_id": 5,
            "manager_access": True,
            "allow_manager_browser_data_access": False,
            "browser_mode": "personal_key",
        }
    ]
