# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import datetime

import pytest
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError, ReadTimeoutError

from app.core.domain_errors import CompensationFailureError
from app.services import rgw_iam


def _client_error(code: str, operation: str = "IAMOp", *, status_code: int = 400) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": code},
            "ResponseMetadata": {"HTTPStatusCode": status_code},
        },
        operation,
    )


class _FakeIAMClient:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.raise_on: dict[str, Exception | list[Exception]] = {}

    def _maybe_raise(self, name: str):
        err = self.raise_on.get(name)
        if err is None:
            return
        if isinstance(err, list):
            if not err:
                return
            current = err.pop(0)
            raise current
        raise err

    def list_users(self):
        self.calls.append(("list_users", {}))
        self._maybe_raise("list_users")
        return {
            "Users": [
                {"UserName": "alice", "UserId": "uid-alice", "Arn": "arn:alice"},
                {"Arn": "arn:missing-name"},
            ]
        }

    def create_user(self, **kwargs):
        self.calls.append(("create_user", kwargs))
        self._maybe_raise("create_user")
        name = kwargs["UserName"]
        return {"User": {"UserName": name, "UserId": f"uid-{name}", "Arn": f"arn:{name}"}}

    def get_user(self, **kwargs):
        self.calls.append(("get_user", kwargs))
        self._maybe_raise("get_user")
        name = kwargs["UserName"]
        return {"User": {"UserName": name, "UserId": f"uid-{name}", "Arn": f"arn:{name}", "Path": "/service/"}}

    def update_user(self, **kwargs):
        self.calls.append(("update_user", kwargs))
        self._maybe_raise("update_user")
        return {}

    def delete_user(self, **kwargs):
        self.calls.append(("delete_user", kwargs))
        self._maybe_raise("delete_user")
        return {}

    def list_access_keys(self, **kwargs):
        self.calls.append(("list_access_keys", kwargs))
        self._maybe_raise("list_access_keys")
        return {"AccessKeyMetadata": [{"AccessKeyId": "AKIA1", "Status": "Active", "CreateDate": datetime(2026, 1, 1)}]}

    def create_access_key(self, **kwargs):
        self.calls.append(("create_access_key", kwargs))
        self._maybe_raise("create_access_key")
        return {"AccessKey": {"AccessKeyId": "AKIA2", "SecretAccessKey": "SECRET2", "Status": "Active"}}

    def delete_access_key(self, **kwargs):
        self.calls.append(("delete_access_key", kwargs))
        self._maybe_raise("delete_access_key")
        return {}

    def update_access_key(self, **kwargs):
        self.calls.append(("update_access_key", kwargs))
        self._maybe_raise("update_access_key")
        return {}

    def list_groups_for_user(self, **kwargs):
        self.calls.append(("list_groups_for_user", kwargs))
        self._maybe_raise("list_groups_for_user")
        return {"Groups": [{"GroupName": "grp-user", "Arn": "arn:grp-user"}]}

    def list_attached_user_policies(self, **kwargs):
        self.calls.append(("list_attached_user_policies", kwargs))
        self._maybe_raise("list_attached_user_policies")
        return {"AttachedPolicies": [{"PolicyArn": "arn:policy:user", "PolicyName": "UserPolicy"}]}

    def list_user_policies(self, **kwargs):
        self.calls.append(("list_user_policies", kwargs))
        self._maybe_raise("list_user_policies")
        return {"PolicyNames": ["inline-user-policy"]}

    def get_user_policy(self, **kwargs):
        self.calls.append(("get_user_policy", kwargs))
        self._maybe_raise("get_user_policy")
        return {"PolicyDocument": '{"Version":"2012-10-17"}'}

    def put_user_policy(self, **kwargs):
        self.calls.append(("put_user_policy", kwargs))
        self._maybe_raise("put_user_policy")
        return {}

    def delete_user_policy(self, **kwargs):
        self.calls.append(("delete_user_policy", kwargs))
        self._maybe_raise("delete_user_policy")
        return {}

    def attach_user_policy(self, **kwargs):
        self.calls.append(("attach_user_policy", kwargs))
        self._maybe_raise("attach_user_policy")
        return {}

    def detach_user_policy(self, **kwargs):
        self.calls.append(("detach_user_policy", kwargs))
        self._maybe_raise("detach_user_policy")
        return {}

    def list_groups(self):
        self.calls.append(("list_groups", {}))
        self._maybe_raise("list_groups")
        return {"Groups": [{"GroupName": "grp-a", "Arn": "arn:grp-a"}]}

    def create_group(self, **kwargs):
        self.calls.append(("create_group", kwargs))
        self._maybe_raise("create_group")
        group_name = kwargs["GroupName"]
        return {"Group": {"GroupName": group_name, "Arn": f"arn:{group_name}"}}

    def get_group(self, **kwargs):
        self.calls.append(("get_group", kwargs))
        self._maybe_raise("get_group")
        group_name = kwargs["GroupName"]
        return {
            "Group": {"GroupName": group_name, "Arn": f"arn:{group_name}", "Path": "/teams/"},
            "Users": [{"UserName": "member-a", "UserId": "uid-a", "Arn": "arn:member-a"}],
        }

    def update_group(self, **kwargs):
        self.calls.append(("update_group", kwargs))
        self._maybe_raise("update_group")
        return {}

    def delete_group(self, **kwargs):
        self.calls.append(("delete_group", kwargs))
        self._maybe_raise("delete_group")
        return {}

    def add_user_to_group(self, **kwargs):
        self.calls.append(("add_user_to_group", kwargs))
        self._maybe_raise("add_user_to_group")
        return {}

    def remove_user_from_group(self, **kwargs):
        self.calls.append(("remove_user_from_group", kwargs))
        self._maybe_raise("remove_user_from_group")
        return {}

    def list_attached_group_policies(self, **kwargs):
        self.calls.append(("list_attached_group_policies", kwargs))
        self._maybe_raise("list_attached_group_policies")
        return {"AttachedPolicies": [{"PolicyArn": "arn:policy:group", "PolicyName": "GroupPolicy"}]}

    def list_group_policies(self, **kwargs):
        self.calls.append(("list_group_policies", kwargs))
        self._maybe_raise("list_group_policies")
        return {"PolicyNames": ["inline-group-policy"]}

    def get_group_policy(self, **kwargs):
        self.calls.append(("get_group_policy", kwargs))
        self._maybe_raise("get_group_policy")
        return {"PolicyDocument": {"Version": "2012-10-17"}}

    def put_group_policy(self, **kwargs):
        self.calls.append(("put_group_policy", kwargs))
        self._maybe_raise("put_group_policy")
        return {}

    def delete_group_policy(self, **kwargs):
        self.calls.append(("delete_group_policy", kwargs))
        self._maybe_raise("delete_group_policy")
        return {}

    def attach_group_policy(self, **kwargs):
        self.calls.append(("attach_group_policy", kwargs))
        self._maybe_raise("attach_group_policy")
        return {}

    def detach_group_policy(self, **kwargs):
        self.calls.append(("detach_group_policy", kwargs))
        self._maybe_raise("detach_group_policy")
        return {}

    def list_roles(self):
        self.calls.append(("list_roles", {}))
        self._maybe_raise("list_roles")
        return {"Roles": [{"RoleName": "role-a", "Arn": "arn:role-a", "Path": "/", "MaxSessionDuration": 3600}]}

    def create_role(self, **kwargs):
        self.calls.append(("create_role", kwargs))
        self._maybe_raise("create_role")
        role_name = kwargs["RoleName"]
        return {"Role": {"RoleName": role_name, "Arn": f"arn:{role_name}", "Path": kwargs.get("Path", "/"), "MaxSessionDuration": kwargs.get("MaxSessionDuration", 3600)}}

    def get_role(self, **kwargs):
        self.calls.append(("get_role", kwargs))
        self._maybe_raise("get_role")
        role_name = kwargs["RoleName"]
        return {
            "Role": {
                "RoleName": role_name,
                "Arn": f"arn:{role_name}",
                "Path": "/",
                "MaxSessionDuration": 7200,
                "AssumeRolePolicyDocument": '{"Version":"2012-10-17"}',
            }
        }

    def delete_role(self, **kwargs):
        self.calls.append(("delete_role", kwargs))
        self._maybe_raise("delete_role")
        return {}

    def update_assume_role_policy(self, **kwargs):
        self.calls.append(("update_assume_role_policy", kwargs))
        self._maybe_raise("update_assume_role_policy")
        return {}

    def update_role(self, **kwargs):
        self.calls.append(("update_role", kwargs))
        self._maybe_raise("update_role")
        return {}

    def list_role_tags(self, **kwargs):
        self.calls.append(("list_role_tags", kwargs))
        self._maybe_raise("list_role_tags")
        return {"Tags": [{"Key": "environment", "Value": "test"}, {"Key": "environment", "Value": "qa"}]}

    def tag_role(self, **kwargs):
        self.calls.append(("tag_role", kwargs))
        self._maybe_raise("tag_role")
        return {}

    def untag_role(self, **kwargs):
        self.calls.append(("untag_role", kwargs))
        self._maybe_raise("untag_role")
        return {}

    def list_policies(self, **kwargs):
        self.calls.append(("list_policies", kwargs))
        self._maybe_raise("list_policies")
        return {"Policies": [{"PolicyName": "custom-policy", "Arn": "arn:custom", "DefaultVersionId": "v1"}]}

    def get_policy(self, **kwargs):
        self.calls.append(("get_policy", kwargs))
        self._maybe_raise("get_policy")
        return {"Policy": {"PolicyName": "custom-policy", "Arn": kwargs["PolicyArn"], "DefaultVersionId": "v1"}}

    def get_policy_version(self, **kwargs):
        self.calls.append(("get_policy_version", kwargs))
        self._maybe_raise("get_policy_version")
        return {"PolicyVersion": {"Document": {"Version": "2012-10-17"}}}

    def create_policy(self, **kwargs):
        self.calls.append(("create_policy", kwargs))
        self._maybe_raise("create_policy")
        return {"Policy": {"PolicyName": kwargs["PolicyName"], "Arn": f"arn:{kwargs['PolicyName']}"}}

    def delete_policy(self, **kwargs):
        self.calls.append(("delete_policy", kwargs))
        self._maybe_raise("delete_policy")
        return {}

    def list_attached_role_policies(self, **kwargs):
        self.calls.append(("list_attached_role_policies", kwargs))
        self._maybe_raise("list_attached_role_policies")
        return {"AttachedPolicies": [{"PolicyArn": "arn:policy:role", "PolicyName": "RolePolicy"}]}

    def list_role_policies(self, **kwargs):
        self.calls.append(("list_role_policies", kwargs))
        self._maybe_raise("list_role_policies")
        return {"PolicyNames": ["inline-role-policy"]}

    def get_role_policy(self, **kwargs):
        self.calls.append(("get_role_policy", kwargs))
        self._maybe_raise("get_role_policy")
        return {"PolicyDocument": {"Statement": []}}

    def put_role_policy(self, **kwargs):
        self.calls.append(("put_role_policy", kwargs))
        self._maybe_raise("put_role_policy")
        return {}

    def delete_role_policy(self, **kwargs):
        self.calls.append(("delete_role_policy", kwargs))
        self._maybe_raise("delete_role_policy")
        return {}

    def attach_role_policy(self, **kwargs):
        self.calls.append(("attach_role_policy", kwargs))
        self._maybe_raise("attach_role_policy")
        return {}

    def detach_role_policy(self, **kwargs):
        self.calls.append(("detach_role_policy", kwargs))
        self._maybe_raise("detach_role_policy")
        return {}


def _service(monkeypatch, client: _FakeIAMClient | None = None) -> tuple[rgw_iam.RGWIAMService, _FakeIAMClient]:
    fake = client or _FakeIAMClient()
    monkeypatch.setattr(rgw_iam, "get_iam_client", lambda *args, **kwargs: fake)
    return rgw_iam.RGWIAMService("AK", "SK", endpoint="https://iam.example.test"), fake


def test_get_iam_client_requires_endpoint_and_passes_verify(monkeypatch):
    with pytest.raises(rgw_iam.RGWIAMError, match="IAM endpoint is not configured"):
        rgw_iam.get_iam_client("AK", "SK", endpoint=None)

    captured: dict[str, object] = {}

    def fake_boto3_client(name, **kwargs):
        captured["name"] = name
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(rgw_iam.boto3, "client", fake_boto3_client)
    rgw_iam.get_iam_client("AK", "SK", endpoint="https://iam.example.test", region="eu-west-1", verify_tls=False)
    assert captured["name"] == "iam"
    assert captured["verify"] is False
    assert captured["region_name"] == "eu-west-1"


def test_list_users_enriches_user_data_and_skips_malformed_entries(monkeypatch):
    service, _ = _service(monkeypatch)
    users = service.list_users()
    assert len(users) == 1
    user = users[0]
    assert user.name == "alice"
    assert user.groups == ["grp-user"]
    assert user.policies == ["arn:policy:user"]
    assert user.inline_policies == ["inline-user-policy"]
    assert user.has_keys is True


def test_tenanted_rgw_role_names_are_normalized_from_arn(monkeypatch):
    fake = _FakeIAMClient()
    role_payload = {
        "RoleName": "user_tenant1$test",
        "Arn": "arn:aws:iam::RGW80381948115268648:role/test",
        "Path": "/",
        "MaxSessionDuration": 3600,
    }

    def list_roles(**kwargs):
        fake.calls.append(("list_roles", kwargs))
        return {"Roles": [role_payload]}

    def create_role(**kwargs):
        fake.calls.append(("create_role", kwargs))
        return {"Role": role_payload}

    def get_role(**kwargs):
        fake.calls.append(("get_role", kwargs))
        return {"Role": role_payload}

    fake.list_roles = list_roles
    fake.create_role = create_role
    fake.get_role = get_role
    service, _ = _service(monkeypatch, fake)

    assert service.list_roles()[0].name == "test"
    roles, next_marker = service.list_roles_page(max_items=25)
    assert [role.name for role in roles] == ["test"]
    assert next_marker is None
    assert service.create_role("test", {"Statement": []}).name == "test"
    fetched = service.get_role("test")
    assert fetched and fetched.name == "test"

    attached_calls = [
        kwargs
        for operation, kwargs in fake.calls
        if operation == "list_attached_role_policies"
    ]
    assert attached_calls
    assert all(call["RoleName"] == "test" for call in attached_calls)


def test_iam_list_operations_follow_markers_until_complete(monkeypatch):
    fake = _FakeIAMClient()

    def paged(result_key, first_page, second_page):
        calls: list[dict] = []

        def call(**kwargs):
            calls.append(dict(kwargs))
            marker = kwargs.get("Marker")
            if marker is None:
                return {
                    result_key: first_page,
                    "IsTruncated": True,
                    "Marker": "next-page",
                }
            assert marker == "next-page"
            return {result_key: second_page, "IsTruncated": False}

        return call, calls

    fake.list_users, user_calls = paged(
        "Users",
        [{"UserName": "alice", "UserId": "uid-alice", "Arn": "arn:alice"}],
        [{"UserName": "bob", "UserId": "uid-bob", "Arn": "arn:bob"}],
    )
    fake.list_groups_for_user, group_for_user_calls = paged(
        "Groups",
        [{"GroupName": "grp-a", "Arn": "arn:grp-a"}],
        [{"GroupName": "grp-b", "Arn": "arn:grp-b"}],
    )
    fake.list_attached_user_policies, attached_user_policy_calls = paged(
        "AttachedPolicies",
        [{"PolicyName": "user-a", "PolicyArn": "arn:user-a"}],
        [{"PolicyName": "user-b", "PolicyArn": "arn:user-b"}],
    )
    fake.list_user_policies, _ = paged("PolicyNames", ["inline-user-a"], ["inline-user-b"])
    fake.list_access_keys, _ = paged(
        "AccessKeyMetadata",
        [{"AccessKeyId": "AKIA-A", "Status": "Active"}],
        [{"AccessKeyId": "AKIA-B", "Status": "Inactive"}],
    )
    fake.list_groups, group_calls = paged(
        "Groups",
        [{"GroupName": "grp-a", "Arn": "arn:grp-a"}],
        [{"GroupName": "grp-b", "Arn": "arn:grp-b"}],
    )
    fake.list_attached_group_policies, _ = paged(
        "AttachedPolicies",
        [{"PolicyName": "group-a", "PolicyArn": "arn:group-a"}],
        [{"PolicyName": "group-b", "PolicyArn": "arn:group-b"}],
    )
    fake.list_group_policies, _ = paged("PolicyNames", ["inline-group-a"], ["inline-group-b"])
    fake.list_roles, role_calls = paged(
        "Roles",
        [{"RoleName": "role-a", "Arn": "arn:role-a"}],
        [{"RoleName": "role-b", "Arn": "arn:role-b"}],
    )
    fake.list_attached_role_policies, _ = paged(
        "AttachedPolicies",
        [{"PolicyName": "role-policy-a", "PolicyArn": "arn:role-policy-a"}],
        [{"PolicyName": "role-policy-b", "PolicyArn": "arn:role-policy-b"}],
    )
    fake.list_role_policies, _ = paged("PolicyNames", ["inline-role-a"], ["inline-role-b"])
    fake.list_role_tags, _ = paged(
        "Tags",
        [{"Key": "environment", "Value": "test"}],
        [{"Key": "team", "Value": "storage"}],
    )
    fake.list_policies, policy_calls = paged(
        "Policies",
        [{"PolicyName": "policy-a", "Arn": "arn:policy-a"}],
        [{"PolicyName": "policy-b", "Arn": "arn:policy-b"}],
    )

    service, _ = _service(monkeypatch, fake)

    users = service.list_users()
    assert [user.name for user in users] == ["alice", "bob"]
    assert users[0].groups == ["grp-a", "grp-b"]
    assert users[0].policies == ["arn:user-a", "arn:user-b"]
    assert users[0].inline_policies == ["inline-user-a", "inline-user-b"]
    assert users[0].has_keys is True
    assert [key.access_key_id for key in service.list_access_keys("alice")] == ["AKIA-A", "AKIA-B"]
    assert [policy.arn for policy in service.list_user_policies("alice")] == ["arn:user-a", "arn:user-b"]
    assert service.list_user_inline_policies("alice") == ["inline-user-a", "inline-user-b"]
    assert [group.name for group in service.list_groups_for_user("alice")] == ["grp-a", "grp-b"]
    assert [group.name for group in service.list_groups()] == ["grp-a", "grp-b"]
    assert [policy.arn for policy in service.list_group_policies("grp-a")] == ["arn:group-a", "arn:group-b"]
    assert service.list_group_inline_policies("grp-a") == ["inline-group-a", "inline-group-b"]
    assert [role.name for role in service.list_roles()] == ["role-a", "role-b"]
    assert [tag.key for tag in service.list_role_tags("role-a")] == ["environment", "team"]
    assert [policy.arn for policy in service.list_policies()] == ["arn:policy-a", "arn:policy-b"]
    assert [policy.arn for policy in service.list_role_policies("role-a")] == [
        "arn:role-policy-a",
        "arn:role-policy-b",
    ]
    assert service.list_role_inline_policies("role-a") == ["inline-role-a", "inline-role-b"]

    assert user_calls[:2] == [{}, {"Marker": "next-page"}]
    assert group_calls[:2] == [{}, {"Marker": "next-page"}]
    assert role_calls[:2] == [{}, {"Marker": "next-page"}]
    assert policy_calls[:2] == [{"Scope": "Local"}, {"Scope": "Local", "Marker": "next-page"}]
    assert group_for_user_calls[:2] == [
        {"UserName": "alice"},
        {"UserName": "alice", "Marker": "next-page"},
    ]
    assert attached_user_policy_calls[:2] == [
        {"UserName": "alice"},
        {"UserName": "alice", "Marker": "next-page"},
    ]


def test_iam_user_page_search_advances_native_cursor_without_skipping_matches(monkeypatch):
    fake = _FakeIAMClient()
    calls: list[dict] = []

    def list_users(**kwargs):
        calls.append(dict(kwargs))
        marker = kwargs.get("Marker")
        if marker is None:
            return {
                "Users": [{"UserName": "alice", "UserId": "uid-alice", "Arn": "arn:alice"}],
                "IsTruncated": True,
                "Marker": "page-2",
            }
        if marker == "page-2":
            return {
                "Users": [{"UserName": "bob-prod", "UserId": "uid-bob", "Arn": "arn:bob"}],
                "IsTruncated": True,
                "Marker": "page-3",
            }
        assert marker == "page-3"
        return {
            "Users": [{"UserName": "carol-prod", "UserId": "uid-carol", "Arn": "arn:carol"}],
            "IsTruncated": False,
        }

    fake.list_users = list_users
    service, _ = _service(monkeypatch, fake)

    users, next_marker = service.list_users_page(max_items=1, search="prod")

    assert [user.name for user in users] == ["bob-prod"]
    assert next_marker == "page-3"
    assert calls == [
        {"MaxItems": 1},
        {"MaxItems": 1, "Marker": "page-2"},
    ]


def test_iam_pagination_rejects_truncated_page_without_next_marker(monkeypatch):
    service, fake = _service(monkeypatch)
    monkeypatch.setattr(
        fake,
        "list_access_keys",
        lambda **kwargs: {"AccessKeyMetadata": [], "IsTruncated": True},
    )

    with pytest.raises(rgw_iam.RGWIAMError, match="without a usable Marker"):
        service.list_access_keys("alice")


def test_unexpected_runtime_error_from_iam_client_propagates_unchanged(monkeypatch):
    service, fake = _service(monkeypatch)
    regression = RuntimeError("unexpected IAM client regression")
    fake.raise_on["list_access_keys"] = regression

    with pytest.raises(RuntimeError) as exc_info:
        service.list_access_keys("alice")

    assert exc_info.value is regression
    assert not isinstance(exc_info.value, rgw_iam.RGWIAMError)


def test_create_get_delete_user_error_paths(monkeypatch):
    service, fake = _service(monkeypatch)

    fake.raise_on["create_user"] = _client_error("EntityAlreadyExists", "CreateUser")
    existing_user = service.create_user("alice", allow_existing=True)[0]
    assert existing_user.name == "alice"

    fake.raise_on["get_user"] = _client_error("NoSuchEntity", "GetUser")
    assert service.get_user("missing") is None

    fake.raise_on["delete_user"] = _client_error("NoSuchEntity", "DeleteUser")
    service.delete_user("missing")


def test_access_key_methods_and_no_such_entity_handling(monkeypatch):
    service, fake = _service(monkeypatch)

    keys = service.list_access_keys("alice")
    assert keys and keys[0].access_key_id == "AKIA1"
    assert keys[0].created_at and keys[0].created_at.startswith("2026-01-01")

    created = service.create_access_key("alice")
    assert created.access_key_id == "AKIA2"
    assert created.secret_access_key == "SECRET2"

    fake.raise_on["delete_access_key"] = _client_error("NoSuchEntity", "DeleteAccessKey")
    service.delete_access_key("alice", "AKIA2")

    fake.raise_on["update_access_key"] = _client_error("NoSuchEntity", "UpdateAccessKey")
    with pytest.raises(rgw_iam.RGWIAMError, match="Access key not found"):
        service.update_access_key_status("alice", "AKIA2", "Inactive")


def test_user_group_role_policy_crud_smoke(monkeypatch):
    service, fake = _service(monkeypatch)

    assert service.list_user_policies("alice")[0].arn == "arn:policy:user"
    assert service.list_user_inline_policies("alice") == ["inline-user-policy"]
    assert service.get_user_inline_policy("alice", "inline-user-policy") == {"Version": "2012-10-17"}
    service.put_user_inline_policy("alice", "inline-user-policy", {"Statement": []})
    service.delete_user_inline_policy("alice", "inline-user-policy")
    service.attach_user_policy("alice", "arn:policy:user")
    service.detach_user_policy("alice", "arn:policy:user")
    user = service.get_user("alice")
    assert user and user.path == "/service/"
    service.update_user("alice", new_name="alice-2", new_path="/users/")
    assert ("update_user", {"UserName": "alice", "NewUserName": "alice-2", "NewPath": "/users/"}) in fake.calls

    groups = service.list_groups()
    assert groups and groups[0].name == "grp-a"
    created_group = service.create_group("grp-b")
    assert created_group.name == "grp-b"
    fetched_group = service.get_group("grp-a")
    assert fetched_group and fetched_group.path == "/teams/"
    assert ("get_group", {"GroupName": "grp-a"}) in fake.calls
    service.update_group("grp-a", new_name="grp-b", new_path="/groups/")
    assert ("update_group", {"GroupName": "grp-a", "NewGroupName": "grp-b", "NewPath": "/groups/"}) in fake.calls
    members = service.list_group_users("grp-a")
    assert members and members[0].name == "member-a"
    service.add_user_to_group("grp-a", "alice")
    service.remove_user_from_group("grp-a", "alice")
    assert service.list_group_policies("grp-a")[0].arn == "arn:policy:group"
    assert service.list_group_inline_policies("grp-a") == ["inline-group-policy"]
    assert service.get_group_inline_policy("grp-a", "inline-group-policy") == {"Version": "2012-10-17"}
    service.put_group_inline_policy("grp-a", "inline-group-policy", {"Statement": []})
    service.delete_group_inline_policy("grp-a", "inline-group-policy")
    service.attach_group_policy("grp-a", "arn:policy:group")
    service.detach_group_policy("grp-a", "arn:policy:group")

    roles = service.list_roles()
    assert roles and roles[0].name == "role-a"
    created_role = service.create_role(
        "role-b",
        {"Statement": []},
        path="/service/",
        max_session_duration=7200,
        tags=[rgw_iam.IAMTag(key="team", value="storage")],
    )
    assert created_role.name == "role-b"
    fetched_role = service.get_role("role-a")
    assert fetched_role and fetched_role.assume_role_policy_document == {"Version": "2012-10-17"}
    assert fetched_role.max_session_duration == 7200
    assert fetched_role.tags and [(tag.key, tag.value) for tag in fetched_role.tags] == [
        ("environment", "test"),
        ("environment", "qa"),
    ]
    service.update_role_assume_policy("role-a", {"Statement": []})
    service.update_role_max_session_duration("role-a", 14400)
    service.tag_role("role-a", [rgw_iam.IAMTag(key="owner", value="ops")])
    service.untag_role("role-a", ["owner"])
    assert ("update_role", {"RoleName": "role-a", "MaxSessionDuration": 14400}) in fake.calls
    assert ("tag_role", {"RoleName": "role-a", "Tags": [{"Key": "owner", "Value": "ops"}]}) in fake.calls
    assert ("untag_role", {"RoleName": "role-a", "TagKeys": ["owner"]}) in fake.calls
    assert service.list_role_policies("role-a")[0].arn == "arn:policy:role"
    assert service.list_role_inline_policies("role-a") == ["inline-role-policy"]
    assert service.get_role_inline_policy("role-a", "inline-role-policy") == {"Statement": []}
    service.put_role_inline_policy("role-a", "inline-role-policy", {"Statement": []})
    service.delete_role_inline_policy("role-a", "inline-role-policy")
    service.attach_role_policy("role-a", "arn:policy:role")
    service.detach_role_policy("role-a", "arn:policy:role")

    # NoSuchEntity tolerant branches
    fake.raise_on["remove_user_from_group"] = _client_error("NoSuchEntity", "RemoveUserFromGroup")
    service.remove_user_from_group("grp-a", "alice")
    fake.raise_on["detach_group_policy"] = _client_error("NoSuchEntity", "DetachGroupPolicy")
    service.detach_group_policy("grp-a", "arn:policy:group")
    fake.raise_on["delete_group"] = _client_error("NoSuchEntity", "DeleteGroup")
    service.delete_group("missing")
    fake.raise_on["delete_role"] = _client_error("NoSuchEntity", "DeleteRole")
    service.delete_role("missing")


def test_user_and_group_updates_share_noop_and_error_behavior(monkeypatch):
    service, fake = _service(monkeypatch)

    service.update_user("alice")
    service.update_group("grp-a")
    assert not [call for call in fake.calls if call[0] in {"update_user", "update_group"}]

    fake.raise_on["update_user"] = _client_error("ValidationError", "UpdateUser")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to update IAM user"):
        service.update_user("alice", new_path="/users/")

    fake.raise_on["update_group"] = _client_error("ValidationError", "UpdateGroup")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to update IAM group"):
        service.update_group("grp-a", new_path="/groups/")


@pytest.mark.parametrize(
    ("method_name", "identity_name", "operation", "identity_param"),
    [
        ("put_user_inline_policy", "alice", "put_user_policy", "UserName"),
        ("put_group_inline_policy", "grp-a", "put_group_policy", "GroupName"),
        ("put_role_inline_policy", "role-a", "put_role_policy", "RoleName"),
    ],
)
def test_inline_policy_writes_preserve_target_identity_parameter(
    monkeypatch,
    method_name,
    identity_name,
    operation,
    identity_param,
):
    service, fake = _service(monkeypatch)

    getattr(service, method_name)(identity_name, "inline-policy", {"Statement": []})

    assert fake.calls[-1] == (
        operation,
        {
            identity_param: identity_name,
            "PolicyName": "inline-policy",
            "PolicyDocument": '{"Statement": []}',
        },
    )


def test_create_group_exposes_structured_existing_group_conflict(monkeypatch):
    service, fake = _service(monkeypatch)
    fake.raise_on["create_group"] = _client_error("EntityAlreadyExists", "CreateGroup")

    with pytest.raises(rgw_iam.RGWIAMGroupAlreadyExistsError) as exc_info:
        service.create_group("grp-b")

    assert isinstance(exc_info.value.__cause__, ClientError)
    assert exc_info.value.__cause__.response["Error"]["Code"] == "EntityAlreadyExists"


def test_policy_fallbacks_and_create_policy_not_supported(monkeypatch):
    service, fake = _service(monkeypatch)

    fake.raise_on["list_policies"] = _client_error("MethodNotAllowed", "ListPolicies")
    fallback = service.list_policies()
    assert {policy.name for policy in fallback} == {
        "AmazonS3FullAccess",
        "AmazonS3ReadOnlyAccess",
        "AmazonSNSFullAccess",
        "AmazonSNSReadOnlyAccess",
        "IAMFullAccess",
        "IAMReadOnlyAccess",
    }

    fake.raise_on.pop("list_policies", None)
    detailed = service.get_policy("arn:custom", include_document=True)
    assert detailed and detailed.document == {"Version": "2012-10-17"}

    fake.raise_on["get_policy"] = _client_error("NoSuchEntity", "GetPolicy", status_code=404)
    default_policy = service.get_policy("arn:aws:iam::aws:policy/AmazonS3ReadOnlyAccess")
    assert default_policy and default_policy.name == "AmazonS3ReadOnlyAccess"

    fake.raise_on["get_policy"] = _client_error("MethodNotAllowed", "GetPolicy", status_code=405)
    default_policy_405 = service.get_policy("arn:aws:iam::aws:policy/IAMReadOnlyAccess")
    assert default_policy_405 and default_policy_405.name == "IAMReadOnlyAccess"

    fake.raise_on["create_policy"] = _client_error("NotImplemented", "CreatePolicy", status_code=405)
    with pytest.raises(ValueError, match="not supported"):
        service.create_policy("new-policy", {"Statement": []})

    fake.raise_on["delete_policy"] = _client_error("NoSuchEntity", "DeletePolicy")
    service.delete_policy("arn:missing")


@pytest.mark.parametrize("error", [
    _client_error("AccessDenied", "ListPolicies", status_code=403),
    _client_error("AccessDenied", "ListPolicies", status_code=405),
    _client_error("InternalFailure", "ListPolicies", status_code=500),
    _client_error("InternalFailure", "ListPolicies", status_code=501),
    _client_error("NotImplemented", "ListPolicies", status_code=403),
    EndpointConnectionError(endpoint_url="https://storage.example.test"),
    ReadTimeoutError(endpoint_url="https://storage.example.test"),
])
def test_policy_listing_does_not_hide_provider_failures(monkeypatch, error):
    service, fake = _service(monkeypatch)
    fake.raise_on["list_policies"] = error

    for read in (service.list_policies, service.list_policies_page):
        with pytest.raises(rgw_iam.RGWIAMError, match="Unable to list IAM policies") as exc_info:
            read()
        assert exc_info.value.__cause__ is error


@pytest.mark.parametrize("error", [
    _client_error("MethodNotAllowed", "ListPolicies", status_code=405),
    _client_error("NotImplemented", "ListPolicies", status_code=501),
    _client_error("XNotImplemented", "ListPolicies", status_code=501),
    _client_error("405", "ListPolicies", status_code=405),
    _client_error("501", "ListPolicies", status_code=501),
])
def test_builtin_policy_catalogue_paginates_and_filters(monkeypatch, error):
    service, fake = _service(monkeypatch)
    fake.raise_on["list_policies"] = error
    expected = service.list_policies()
    items = []
    marker = None
    for _ in range(3):
        page, marker = service.list_policies_page(marker=marker, max_items=2)
        items.extend(page)
    assert items == expected
    assert marker is None
    assert all("Marker" not in kwargs for operation, kwargs in fake.calls if operation == "list_policies")

    first, marker = service.list_policies_page(max_items=1, search="READONLY")
    second, marker = service.list_policies_page(marker=marker, max_items=2, search="READONLY")
    assert first + second == [policy for policy in expected if "ReadOnly" in policy.name]
    assert marker is None


def test_builtin_policy_cursor_rechecks_provider_and_rejects_catalogue_changes(monkeypatch):
    service, fake = _service(monkeypatch)
    fake.raise_on["list_policies"] = _client_error("NotImplemented", "ListPolicies", status_code=501)
    _, marker = service.list_policies_page(max_items=1)
    assert marker is not None

    fake.raise_on["list_policies"] = _client_error("AccessDenied", "ListPolicies", status_code=403)
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to list IAM policies"):
        service.list_policies_page(marker=marker)

    fake.raise_on.pop("list_policies")
    with pytest.raises(rgw_iam.RGWIAMPaginationError, match="catalogue changed"):
        service.list_policies_page(marker=marker)


def test_remote_policy_cursor_does_not_switch_to_builtin_catalogue(monkeypatch):
    service, fake = _service(monkeypatch)
    fake.raise_on["list_policies"] = _client_error("NotImplemented", "ListPolicies", status_code=501)
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to list IAM policies"):
        service.list_policies_page(marker="remote-marker")


def test_policy_catalogue_keeps_native_pagination(monkeypatch):
    service, fake = _service(monkeypatch)

    def list_policies(**kwargs):
        if kwargs.get("Marker") == "next":
            return {"Policies": [{"PolicyName": "second", "Arn": "arn:second"}]}
        return {
            "Policies": [{"PolicyName": "first", "Arn": "arn:first"}],
            "IsTruncated": True,
            "Marker": "next",
        }

    monkeypatch.setattr(fake, "list_policies", list_policies)
    first, marker = service.list_policies_page(max_items=1)
    assert [policy.name for policy in first] == ["first"]
    assert marker == "next"
    second, marker = service.list_policies_page(marker=marker, max_items=1)
    assert [policy.name for policy in second] == ["second"]
    assert marker is None
    assert service.list_policies() == first + second


def test_policy_catalogue_does_not_fall_back_after_native_first_page(monkeypatch):
    service, fake = _service(monkeypatch)
    error = _client_error("NotImplemented", "ListPolicies", status_code=501)

    def list_policies(**kwargs):
        if "Marker" in kwargs:
            raise error
        return {
            "Policies": [{"PolicyName": "first", "Arn": "arn:first"}],
            "IsTruncated": True,
            "Marker": "next",
        }

    monkeypatch.setattr(fake, "list_policies", list_policies)
    for read in (
        service.list_policies,
        lambda: service.list_policies_page(max_items=2),
        lambda: service.list_policies_page(search="READONLY"),
    ):
        with pytest.raises(rgw_iam.RGWIAMError, match="Unable to list IAM policies") as exc_info:
            read()
        assert exc_info.value.__cause__ is error


@pytest.mark.parametrize("marker", ["builtin-policy:", "builtin-policy:0", "builtin-policy:6", "builtin-policy:-1"])
def test_builtin_policy_catalogue_rejects_invalid_cursor(monkeypatch, marker):
    service, fake = _service(monkeypatch)
    fake.raise_on["list_policies"] = _client_error("NotImplemented", "ListPolicies", status_code=501)
    with pytest.raises(rgw_iam.RGWIAMPaginationError, match="Invalid built-in IAM policy pagination marker"):
        service.list_policies_page(marker=marker)


def test_policy_document_normalization(monkeypatch):
    service, _ = _service(monkeypatch)
    assert service._normalize_policy_document({"a": 1}) == {"a": 1}
    assert service._normalize_policy_document('{"a": 1}') == {"a": 1}
    assert service._normalize_policy_document("invalid-json") is None
    assert service._normalize_policy_document("[]") is None
    assert service._normalize_policy_document("42") is None


@pytest.mark.parametrize(
    ("operation", "raise_on", "call", "message"),
    [
        ("list_users", _client_error("AccessDenied", "ListUsers"), lambda svc: svc.list_users(), "Unable to list IAM users"),
        ("create_user", BotoCoreError(), lambda svc: svc.create_user("alice"), "Unable to create IAM user"),
        ("get_user", BotoCoreError(), lambda svc: svc.get_user("alice"), "Unable to fetch IAM user"),
        ("delete_user", BotoCoreError(), lambda svc: svc.delete_user("alice"), "Unable to delete IAM user"),
        (
            "list_access_keys",
            _client_error("AccessDenied", "ListAccessKeys"),
            lambda svc: svc.list_access_keys("alice"),
            "Unable to list IAM access keys",
        ),
        (
            "create_access_key",
            _client_error("AccessDenied", "CreateAccessKey"),
            lambda svc: svc.create_access_key("alice"),
            "Unable to create IAM access key",
        ),
        (
            "delete_access_key",
            _client_error("AccessDenied", "DeleteAccessKey"),
            lambda svc: svc.delete_access_key("alice", "AKIA1"),
            "Unable to delete IAM access key",
        ),
        (
            "update_access_key",
            _client_error("AccessDenied", "UpdateAccessKey"),
            lambda svc: svc.update_access_key_status("alice", "AKIA1", "Active"),
            "Unable to update IAM access key",
        ),
    ],
)
def test_user_methods_wrap_underlying_client_errors(monkeypatch, operation, raise_on, call, message):
    service, fake = _service(monkeypatch)
    fake.raise_on[operation] = raise_on
    with pytest.raises(rgw_iam.RGWIAMError, match=message):
        call(service)


def test_user_group_and_role_policy_error_paths(monkeypatch):
    service, fake = _service(monkeypatch)

    fake.raise_on["get_user_policy"] = _client_error("NoSuchEntity", "GetUserPolicy")
    assert service.get_user_inline_policy("alice", "p1") is None
    fake.raise_on["get_user_policy"] = _client_error("AccessDenied", "GetUserPolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to fetch inline policy for user"):
        service.get_user_inline_policy("alice", "p1")

    fake.raise_on["delete_user_policy"] = _client_error("NoSuchEntity", "DeleteUserPolicy")
    service.delete_user_inline_policy("alice", "p1")
    fake.raise_on["delete_user_policy"] = _client_error("AccessDenied", "DeleteUserPolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to delete inline policy from user"):
        service.delete_user_inline_policy("alice", "p1")

    fake.raise_on["detach_user_policy"] = _client_error("AccessDenied", "DetachUserPolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to detach policy from user"):
        service.detach_user_policy("alice", "arn:policy:user")

    fake.raise_on["list_groups_for_user"] = _client_error("AccessDenied", "ListGroupsForUser")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to list groups for user"):
        service.list_groups_for_user("alice")

    fake.raise_on["list_groups"] = _client_error("AccessDenied", "ListGroups")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to list IAM groups"):
        service.list_groups()
    fake.raise_on["create_group"] = BotoCoreError()
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to create IAM group"):
        service.create_group("grp-x")
    fake.raise_on["delete_group"] = _client_error("AccessDenied", "DeleteGroup")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to delete IAM group"):
        service.delete_group("grp-x")
    fake.raise_on["add_user_to_group"] = _client_error("AccessDenied", "AddUserToGroup")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to add user to group"):
        service.add_user_to_group("grp-x", "alice")
    fake.raise_on["remove_user_from_group"] = _client_error("AccessDenied", "RemoveUserFromGroup")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to remove user from group"):
        service.remove_user_from_group("grp-x", "alice")

    fake.raise_on["get_group_policy"] = _client_error("NoSuchEntity", "GetGroupPolicy")
    assert service.get_group_inline_policy("grp-x", "p1") is None
    fake.raise_on["get_group_policy"] = _client_error("AccessDenied", "GetGroupPolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to fetch inline policy for group"):
        service.get_group_inline_policy("grp-x", "p1")
    fake.raise_on["delete_group_policy"] = _client_error("NoSuchEntity", "DeleteGroupPolicy")
    service.delete_group_inline_policy("grp-x", "p1")
    fake.raise_on["delete_group_policy"] = _client_error("AccessDenied", "DeleteGroupPolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to delete inline policy from group"):
        service.delete_group_inline_policy("grp-x", "p1")
    fake.raise_on["detach_group_policy"] = _client_error("AccessDenied", "DetachGroupPolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to detach policy from group"):
        service.detach_group_policy("grp-x", "arn:policy:group")

    fake.raise_on["list_roles"] = BotoCoreError()
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to list IAM roles"):
        service.list_roles()
    fake.raise_on["create_role"] = _client_error("AccessDenied", "CreateRole")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to create IAM role"):
        service.create_role("role-x", {"Statement": []})
    fake.raise_on["get_role"] = _client_error("NoSuchEntity", "GetRole")
    assert service.get_role("missing") is None
    fake.raise_on["get_role"] = _client_error("AccessDenied", "GetRole")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to fetch IAM role"):
        service.get_role("role-x")
    fake.raise_on["delete_role"] = _client_error("AccessDenied", "DeleteRole")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to delete IAM role"):
        service.delete_role("role-x")
    fake.raise_on["update_assume_role_policy"] = BotoCoreError()
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to update role trust policy"):
        service.update_role_assume_policy("role-x", {"Statement": []})

    fake.raise_on["get_role_policy"] = _client_error("NoSuchEntity", "GetRolePolicy")
    assert service.get_role_inline_policy("role-x", "p1") is None
    fake.raise_on["get_role_policy"] = _client_error("AccessDenied", "GetRolePolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to fetch inline policy for role"):
        service.get_role_inline_policy("role-x", "p1")
    fake.raise_on["delete_role_policy"] = _client_error("NoSuchEntity", "DeleteRolePolicy")
    service.delete_role_inline_policy("role-x", "p1")
    fake.raise_on["delete_role_policy"] = _client_error("AccessDenied", "DeleteRolePolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to delete inline policy from role"):
        service.delete_role_inline_policy("role-x", "p1")
    fake.raise_on["detach_role_policy"] = _client_error("AccessDenied", "DetachRolePolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to detach policy from role"):
        service.detach_role_policy("role-x", "arn:policy:role")


def test_policy_get_create_delete_runtime_error_paths(monkeypatch):
    service, fake = _service(monkeypatch)

    fake.raise_on["get_policy_version"] = _client_error("AccessDenied", "GetPolicyVersion")
    policy = service.get_policy("arn:custom", include_document=True)
    assert policy is not None
    assert policy.document is None

    fake.raise_on["get_policy"] = _client_error("AccessDenied", "GetPolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to fetch IAM policy"):
        service.get_policy("arn:custom")
    fake.raise_on["get_policy"] = BotoCoreError()
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to fetch IAM policy"):
        service.get_policy("arn:custom")

    fake.raise_on["create_policy"] = _client_error("AccessDenied", "CreatePolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to create IAM policy"):
        service.create_policy("p-new", {"Statement": []})
    fake.raise_on["create_policy"] = BotoCoreError()
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to create IAM policy"):
        service.create_policy("p-new", {"Statement": []})

    fake.raise_on["delete_policy"] = _client_error("AccessDenied", "DeletePolicy")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to delete IAM policy"):
        service.delete_policy("arn:missing")
    fake.raise_on["delete_policy"] = BotoCoreError()
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to delete IAM policy"):
        service.delete_policy("arn:missing")


def test_create_user_create_key_success_and_existing_without_lookup_match(monkeypatch):
    service, fake = _service(monkeypatch)

    user, access_key = service.create_user("alice", create_key=True)
    assert user.name == "alice"
    assert access_key is not None
    assert access_key.access_key_id == "AKIA2"

    fake.raise_on["create_user"] = _client_error("EntityAlreadyExists", "CreateUser")
    monkeypatch.setattr(service, "get_user", lambda *args, **kwargs: None)
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to create IAM user"):
        service.create_user("alice", allow_existing=True)


def test_create_user_rolls_back_user_when_access_key_creation_fails(monkeypatch):
    service, fake = _service(monkeypatch)
    fake.raise_on["create_access_key"] = _client_error("AccessDenied", "CreateAccessKey")

    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to create IAM access key"):
        service.create_user("alice", create_key=True)

    assert [call[0] for call in fake.calls] == [
        "create_user",
        "create_access_key",
        "delete_user",
    ]


def test_create_user_reports_access_key_and_rollback_failures(monkeypatch):
    service, fake = _service(monkeypatch)
    fake.raise_on["create_access_key"] = _client_error("AccessDenied", "CreateAccessKey")
    fake.raise_on["delete_user"] = _client_error("AccessDenied", "DeleteUser")

    with pytest.raises(CompensationFailureError) as exc_info:
        service.create_user("alice", create_key=True)

    assert isinstance(exc_info.value, rgw_iam.RGWIAMError)
    message = str(exc_info.value)
    assert "Unable to create IAM access key" in message
    assert "Unable to roll back created IAM user alice" in message
    assert "Unable to delete IAM user" in message


def test_get_user_and_delete_user_non_no_such_entity_paths(monkeypatch):
    service, fake = _service(monkeypatch)
    monkeypatch.setattr(fake, "get_user", lambda **kwargs: {"User": {}})
    assert service.get_user("alice") is None

    service2, fake2 = _service(monkeypatch)
    fake2.raise_on["get_user"] = _client_error("AccessDenied", "GetUser")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to fetch IAM user"):
        service2.get_user("alice")

    fake2.raise_on["delete_user"] = _client_error("AccessDenied", "DeleteUser")
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to delete IAM user"):
        service2.delete_user("alice")


@pytest.mark.parametrize(
    ("operation", "call", "message"),
    [
        (
            "delete_access_key",
            lambda svc: svc.delete_access_key("alice", "AKIA1"),
            "Unable to delete IAM access key",
        ),
        (
            "update_access_key",
            lambda svc: svc.update_access_key_status("alice", "AKIA1", "Inactive"),
            "Unable to update IAM access key",
        ),
        (
            "list_attached_user_policies",
            lambda svc: svc.list_user_policies("alice"),
            "Unable to list user policies",
        ),
        (
            "list_user_policies",
            lambda svc: svc.list_user_inline_policies("alice"),
            "Unable to list inline policies for user",
        ),
        (
            "get_user_policy",
            lambda svc: svc.get_user_inline_policy("alice", "p"),
            "Unable to fetch inline policy for user",
        ),
        (
            "put_user_policy",
            lambda svc: svc.put_user_inline_policy("alice", "p", {"Statement": []}),
            "Unable to put inline policy on user",
        ),
        (
            "delete_user_policy",
            lambda svc: svc.delete_user_inline_policy("alice", "p"),
            "Unable to delete inline policy from user",
        ),
        (
            "attach_user_policy",
            lambda svc: svc.attach_user_policy("alice", "arn:policy:user"),
            "Unable to attach policy to user",
        ),
        (
            "detach_user_policy",
            lambda svc: svc.detach_user_policy("alice", "arn:policy:user"),
            "Unable to detach policy from user",
        ),
        (
            "delete_group",
            lambda svc: svc.delete_group("grp-a"),
            "Unable to delete IAM group",
        ),
        (
            "remove_user_from_group",
            lambda svc: svc.remove_user_from_group("grp-a", "alice"),
            "Unable to remove user from group",
        ),
        (
            "list_attached_group_policies",
            lambda svc: svc.list_group_policies("grp-a"),
            "Unable to list group policies",
        ),
        (
            "list_group_policies",
            lambda svc: svc.list_group_inline_policies("grp-a"),
            "Unable to list inline policies for group",
        ),
        (
            "get_group_policy",
            lambda svc: svc.get_group_inline_policy("grp-a", "p"),
            "Unable to fetch inline policy for group",
        ),
        (
            "put_group_policy",
            lambda svc: svc.put_group_inline_policy("grp-a", "p", {"Statement": []}),
            "Unable to put inline policy on group",
        ),
        (
            "delete_group_policy",
            lambda svc: svc.delete_group_inline_policy("grp-a", "p"),
            "Unable to delete inline policy from group",
        ),
        (
            "attach_group_policy",
            lambda svc: svc.attach_group_policy("grp-a", "arn:policy:group"),
            "Unable to attach policy to group",
        ),
        (
            "detach_group_policy",
            lambda svc: svc.detach_group_policy("grp-a", "arn:policy:group"),
            "Unable to detach policy from group",
        ),
        (
            "get_role",
            lambda svc: svc.get_role("role-a"),
            "Unable to fetch IAM role",
        ),
        (
            "delete_role",
            lambda svc: svc.delete_role("role-a"),
            "Unable to delete IAM role",
        ),
        (
            "list_attached_role_policies",
            lambda svc: svc.list_role_policies("role-a"),
            "Unable to list role policies",
        ),
        (
            "list_role_policies",
            lambda svc: svc.list_role_inline_policies("role-a"),
            "Unable to list inline policies for role",
        ),
        (
            "get_role_policy",
            lambda svc: svc.get_role_inline_policy("role-a", "p"),
            "Unable to fetch inline policy for role",
        ),
        (
            "put_role_policy",
            lambda svc: svc.put_role_inline_policy("role-a", "p", {"Statement": []}),
            "Unable to put inline policy on role",
        ),
        (
            "delete_role_policy",
            lambda svc: svc.delete_role_inline_policy("role-a", "p"),
            "Unable to delete inline policy from role",
        ),
        (
            "attach_role_policy",
            lambda svc: svc.attach_role_policy("role-a", "arn:policy:role"),
            "Unable to attach policy to role",
        ),
        (
            "detach_role_policy",
            lambda svc: svc.detach_role_policy("role-a", "arn:policy:role"),
            "Unable to detach policy from role",
        ),
    ],
)
def test_remaining_botocore_error_wrapping(monkeypatch, operation, call, message):
    service, fake = _service(monkeypatch)
    fake.raise_on[operation] = BotoCoreError()
    with pytest.raises(rgw_iam.RGWIAMError, match=message):
        call(service)


def test_remaining_tolerant_detach_paths_and_group_users_error(monkeypatch):
    service, fake = _service(monkeypatch)

    fake.raise_on["detach_user_policy"] = _client_error("NoSuchEntity", "DetachUserPolicy")
    service.detach_user_policy("alice", "arn:policy:user")
    fake.raise_on["detach_role_policy"] = _client_error("NoSuchEntity", "DetachRolePolicy")
    service.detach_role_policy("role-a", "arn:policy:role")
    fake.raise_on["untag_role"] = _client_error("NoSuchEntity", "UntagRole")
    service.untag_role("role-a", ["owner"])

    fake.raise_on["get_group"] = BotoCoreError()
    with pytest.raises(rgw_iam.RGWIAMError, match="Unable to list IAM group members"):
        service.list_group_users("grp-a")


def test_remaining_success_paths_for_groups_and_policies(monkeypatch):
    service, _ = _service(monkeypatch)
    groups = service.list_groups_for_user("alice")
    assert groups and groups[0].name == "grp-user"

    policies = service.list_policies()
    assert policies and policies[0].name == "custom-policy"

    created = service.create_policy("policy-created", {"Statement": []})
    assert created.name == "policy-created"
    assert created.document == {"Statement": []}

    assert service._normalize_policy_document(None) is None
