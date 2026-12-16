# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import event

from app.core.domain_errors import CompensationFailureError, ManagerIAMManagedUserConflictError
from app.db import (
    AccountIAMUser, ManagedPrivateAccess, PortalExternalAccessCredential,
    PortalIAMRevocation, PortalStorageSpaceMetadata, User,
)
from app.models.iam import (
    AccessKey, IAMDetailedPageRequest, IAMGroup, IAMGroupCreate, IAMGroupUpdate, IAMRole,
    IAMRoleCreate, IAMRoleUpdate, IAMTag, IAMUser, IAMUserCreate, IAMUserUpdate,
)
from app.models.access_key_metadata import AccessKeyMetadataInput, AccessKeyStatusChange
from app.models.policy import InlinePolicy, Policy
from app.routers.manager import iam_common, iam_groups, iam_roles, iam_users
from app.services import manager_iam_support
from app.services.manager_iam_support import ManagedIAMPrincipal
from app.services.rgw_iam import RGWIAMError
from app.services.s3_execution_context import S3ExecutionContext
from app.utils.time import utcnow
from tests.s3_account_factory import make_s3_account

EXPLICIT_ROLE_TRUST = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Principal": {"AWS": "arn:aws:iam::research:root"},
            "Action": "sts:AssumeRole",
        }
    ],
}


def _context() -> S3ExecutionContext:
    return S3ExecutionContext(
        context_id="7",
        context_kind="account",
        id=7,
        name="research",
        access_key="AK",
        secret_key="SK",
    )


def test_iam_context_without_credentials_maps_to_http_400() -> None:
    context = S3ExecutionContext(
        context_id="7",
        context_kind="account",
        id=7,
        name="research",
        access_key=None,
        secret_key=None,
    )

    with pytest.raises(HTTPException) as exc_info:
        iam_common.get_iam_service_for_context(context)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Execution context credentials are missing"


def test_iam_read_preserves_structured_upstream_status() -> None:
    def denied_read():
        try:
            raise ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "ListPolicies",
            )
        except ClientError as exc:
            raise RGWIAMError("Unable to list IAM policies") from exc

    with pytest.raises(HTTPException) as exc_info:
        iam_common.run_iam_read(denied_read)

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Unable to list IAM policies"


def test_iam_read_propagates_unexpected_runtime_error() -> None:
    regression = RuntimeError("unexpected IAM read regression")

    with pytest.raises(RuntimeError) as exc_info:
        iam_common.run_iam_read(lambda: (_ for _ in ()).throw(regression))

    assert exc_info.value is regression


def test_inline_policy_name_mismatch_maps_to_http_400() -> None:
    with pytest.raises(HTTPException) as exc_info:
        iam_common.ensure_inline_policy_name(
            InlinePolicy(name="payload-name", document={}),
            "url-name",
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Inline policy name in payload does not match the URL."


class _Audit:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def record_action(self, **kwargs) -> None:
        self.calls.append(kwargs)


def test_run_audited_iam_mutation_returns_mutation_result() -> None:
    context = _context()
    actor = SimpleNamespace(id=17, email="manager@example.test")
    audit = _Audit()

    result = iam_common.run_audited_iam_mutation(
        mutation=lambda: Policy(name="ReadOnly", arn="arn:aws:iam::ceph:policy/ReadOnly"),
        audit_service=audit,
        current_user=actor,
        context=context,
        action="attach_user_policy",
        entity_type="iam_user",
        entity_id="alice",
        metadata={"policy_arn": "arn:aws:iam::ceph:policy/ReadOnly"},
    )

    assert result.arn == "arn:aws:iam::ceph:policy/ReadOnly"
    assert audit.calls == [
        {
            "user": actor,
            "scope": "manager",
            "action": "attach_user_policy",
            "entity_type": "iam_user",
            "entity_id": "alice",
            "execution_context": context,
            "metadata": {"policy_arn": "arn:aws:iam::ceph:policy/ReadOnly"},
        }
    ]


class _Metadata:
    def __init__(self, _db) -> None:
        self.calls: list[tuple[int, str, str]] = []

    def rename_iam_principal_metadata(self, account_id: int, old: str, new: str) -> None:
        self.calls.append((account_id, old, new))


class _UserService:
    def __init__(self) -> None:
        self.current_name = "alice"
        self.path = "/old/"
        self.update_calls: list[dict] = []

    def get_user(self, name: str):
        if name != self.current_name:
            return None
        return IAMUser(name=name, user_id="stable-user-id", arn=f"arn:user/{name}", path=self.path)

    def update_user(self, name: str, *, new_name=None, new_path=None) -> None:
        self.update_calls.append({"name": name, "new_name": new_name, "new_path": new_path})
        if new_name is not None:
            self.current_name = new_name
        if new_path is not None:
            self.path = new_path

    def list_groups_for_user(self, _name: str):
        return [IAMGroup(name="researchers")]

    def list_user_policies(self, _name: str):
        return [Policy(name="ReadOnly", arn="arn:policy/read")]

    def list_user_inline_policies(self, _name: str):
        return ["inline-read"]

    def list_access_keys(self, _name: str):
        return [SimpleNamespace(access_key_id="AKIA")]


class _GroupService:
    def __init__(self) -> None:
        self.current_name = "researchers"
        self.path = "/old/"
        self.update_calls: list[dict] = []

    def get_group(self, name: str):
        if name != self.current_name:
            return None
        return IAMGroup(name=name, arn=f"arn:group/{name}", path=self.path, policies=["arn:policy/read"])

    def update_group(self, name: str, *, new_name=None, new_path=None) -> None:
        self.update_calls.append({"name": name, "new_name": new_name, "new_path": new_path})
        if new_name is not None:
            self.current_name = new_name
        if new_path is not None:
            self.path = new_path


class _RoleService:
    def __init__(self) -> None:
        self.role = IAMRole(
            name="reader",
            path="/service/",
            max_session_duration=3600,
            assume_role_policy_document={"Version": "2012-10-17", "Statement": []},
            tags=[IAMTag(key="team", value="storage"), IAMTag(key="team", value="research")],
        )
        self.duration_calls: list[int] = []
        self.policy_calls: list[object] = []
        self.tag_calls: list[list[IAMTag]] = []
        self.untag_calls: list[list[str]] = []
        self.fail_policy_update = False

    def get_role(self, name: str):
        return self.role if name == self.role.name else None

    def update_role_max_session_duration(self, _name: str, value: int) -> None:
        self.duration_calls.append(value)
        self.role.max_session_duration = value

    def update_role_assume_policy(self, _name: str, value) -> None:
        self.policy_calls.append(value)
        if self.fail_policy_update:
            raise RGWIAMError("trust update failed")
        self.role.assume_role_policy_document = value

    def list_role_tags(self, _name: str):
        return list(self.role.tags or [])

    def tag_role(self, _name: str, tags: list[IAMTag]) -> None:
        self.tag_calls.append(tags)
        self.role.tags = [*(self.role.tags or []), *tags]

    def untag_role(self, _name: str, keys: list[str]) -> None:
        self.untag_calls.append(keys)
        self.role.tags = [tag for tag in self.role.tags or [] if tag.key not in keys]


class _CreateIdentityService:
    def __init__(self, fail_on: str | set[str] | None = None) -> None:
        self.fail_on = fail_on
        self.calls: list[tuple[str, tuple, dict]] = []

    def _record(self, operation: str, *args, **kwargs) -> None:
        self.calls.append((operation, args, kwargs))
        if self.fail_on == operation or (
            isinstance(self.fail_on, set) and operation in self.fail_on
        ):
            raise RGWIAMError(f"{operation} failed")

    def create_user(self, name: str, create_key: bool = False):
        self._record("create_user", name, create_key=create_key)
        key = AccessKey(access_key_id="AKIA-created") if create_key else None
        return IAMUser(name=name), key

    def create_access_key(self, name: str) -> AccessKey:
        self._record("create_access_key", name)
        return AccessKey(access_key_id="AKIA-created")

    def add_user_to_group(self, group_name: str, user_name: str) -> None:
        self._record("add_user_to_group", group_name, user_name)

    def remove_user_from_group(self, group_name: str, user_name: str) -> None:
        self._record("remove_user_from_group", group_name, user_name)

    def attach_user_policy(self, name: str, policy_arn: str) -> None:
        self._record("attach_user_policy", name, policy_arn)

    def detach_user_policy(self, name: str, policy_arn: str) -> None:
        self._record("detach_user_policy", name, policy_arn)

    def put_user_inline_policy(self, name: str, policy_name: str, document: dict) -> None:
        self._record("put_user_inline_policy", name, policy_name, document)

    def delete_user_inline_policy(self, name: str, policy_name: str) -> None:
        self._record("delete_user_inline_policy", name, policy_name)

    def delete_access_key(self, name: str, access_key_id: str) -> None:
        self._record("delete_access_key", name, access_key_id)

    def delete_user(self, name: str) -> None:
        self._record("delete_user", name)

    def create_group(self, name: str) -> IAMGroup:
        self._record("create_group", name)
        return IAMGroup(name=name)

    def attach_group_policy(self, name: str, policy_arn: str) -> None:
        self._record("attach_group_policy", name, policy_arn)

    def put_group_inline_policy(self, name: str, policy_name: str, document: dict) -> None:
        self._record("put_group_inline_policy", name, policy_name, document)

    def delete_group_inline_policy(self, name: str, policy_name: str) -> None:
        self._record("delete_group_inline_policy", name, policy_name)

    def detach_group_policy(self, name: str, policy_arn: str) -> None:
        self._record("detach_group_policy", name, policy_arn)

    def delete_group(self, name: str) -> None:
        self._record("delete_group", name)

    def create_role(self, name: str, assume_policy, **kwargs) -> IAMRole:
        self._record("create_role", name, assume_policy, **kwargs)
        return IAMRole(name=name)

    def attach_role_policy(self, name: str, policy_arn: str) -> None:
        self._record("attach_role_policy", name, policy_arn)

    def put_role_inline_policy(self, name: str, policy_name: str, document: dict) -> None:
        self._record("put_role_inline_policy", name, policy_name, document)

    def delete_role_inline_policy(self, name: str, policy_name: str) -> None:
        self._record("delete_role_inline_policy", name, policy_name)

    def detach_role_policy(self, name: str, policy_arn: str) -> None:
        self._record("detach_role_policy", name, policy_arn)

    def delete_role(self, name: str) -> None:
        self._record("delete_role", name)


def test_group_create_orchestration_applies_all_policies_and_audits(monkeypatch):
    service = _CreateIdentityService()
    audit = _Audit()
    context = _context()
    payload = IAMGroupCreate(
        name="researchers",
        policies=["arn:policy/read"],
        inline_policies=[InlinePolicy(name="local-read", document={"Statement": []})],
    )
    monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _context: service)

    result = iam_groups.create_group(
        payload,
        context=context,
        current_user=object(),
        audit_service=audit,
    )

    assert result.name == "researchers"
    assert [call[0] for call in service.calls] == [
        "create_group",
        "attach_group_policy",
        "put_group_inline_policy",
    ]
    assert audit.calls[0]["metadata"] == {
        "policies": ["arn:policy/read"],
        "inline_policies": ["local-read"],
    }


def test_group_create_orchestration_rolls_back_after_policy_failure():
    service = _CreateIdentityService(fail_on="put_group_inline_policy")
    payload = IAMGroupCreate(
        name="researchers",
        policies=["arn:policy/read"],
        inline_policies=[InlinePolicy(name="local-read", document={})],
    )

    with pytest.raises(RGWIAMError, match="put_group_inline_policy failed"):
        manager_iam_support.create_iam_group(service, payload)

    assert [call[0] for call in service.calls] == [
        "create_group",
        "attach_group_policy",
        "put_group_inline_policy",
        "detach_group_policy",
        "delete_group",
    ]


def test_group_create_orchestration_does_not_undo_failed_policy_attachment():
    service = _CreateIdentityService(fail_on="attach_group_policy")
    payload = IAMGroupCreate(
        name="researchers",
        policies=["arn:policy/read"],
        inline_policies=[],
    )

    with pytest.raises(RGWIAMError, match="attach_group_policy failed"):
        manager_iam_support.create_iam_group(service, payload)

    assert [call[0] for call in service.calls] == [
        "create_group",
        "attach_group_policy",
        "delete_group",
    ]


def test_user_create_orchestration_rolls_back_after_inline_policy_failure():
    service = _CreateIdentityService(fail_on="put_user_inline_policy")
    payload = IAMUserCreate(
        name="alice",
        create_key=True,
        groups=["researchers"],
        policies=["arn:policy/read"],
        inline_policies=[InlinePolicy(name="local-read", document={})],
    )

    with pytest.raises(RGWIAMError, match="put_user_inline_policy failed"):
        manager_iam_support.create_iam_user(service, payload)

    assert [call[0] for call in service.calls] == [
        "create_user",
        "add_user_to_group",
        "attach_user_policy",
        "put_user_inline_policy",
        "detach_user_policy",
        "remove_user_from_group",
        "delete_access_key",
        "delete_user",
    ]


def test_user_create_orchestration_continues_rollback_after_cleanup_failure():
    service = _CreateIdentityService(
        fail_on={"put_user_inline_policy", "detach_user_policy"}
    )
    payload = IAMUserCreate(
        name="alice",
        create_key=True,
        groups=["researchers"],
        policies=["arn:policy/read"],
        inline_policies=[InlinePolicy(name="local-read", document={})],
    )

    with pytest.raises(RGWIAMError) as exc_info:
        manager_iam_support.create_iam_user(service, payload)

    message = str(exc_info.value)
    assert "put_user_inline_policy failed" in message
    assert "detach_user_policy failed" in message
    assert [call[0] for call in service.calls][-4:] == [
        "detach_user_policy",
        "remove_user_from_group",
        "delete_access_key",
        "delete_user",
    ]


@pytest.mark.parametrize("entity_type", ["user", "group", "role"])
def test_iam_creation_compensates_only_successful_steps_in_reverse_order(entity_type):
    failure = RGWIAMError("third inline policy failed")

    class _PartialFailureService(_CreateIdentityService):
        def _record(self, operation, *args, **kwargs):
            super()._record(operation, *args, **kwargs)
            if operation == f"put_{entity_type}_inline_policy" and args[1] == "failed":
                raise failure

    service = _PartialFailureService()
    name = "research"
    common = dict(
        name=name,
        policies=["arn:policy/first", "arn:policy/second"],
        inline_policies=[InlinePolicy(name=policy, document={}) for policy in ("first", "second", "failed")],
    )
    if entity_type == "user":
        payload = IAMUserCreate(**common, create_key=True, groups=["first-group", "second-group"])
    elif entity_type == "group":
        payload = IAMGroupCreate(**common)
    else:
        payload = IAMRoleCreate(**common, assume_role_policy_document=EXPLICIT_ROLE_TRUST)

    with pytest.raises(RGWIAMError) as exc_info:
        getattr(manager_iam_support, f"create_iam_{entity_type}")(service, payload)

    assert exc_info.value is failure
    expected = [
        (f"delete_{entity_type}_inline_policy", (name, "second")),
        (f"delete_{entity_type}_inline_policy", (name, "first")),
        (f"detach_{entity_type}_policy", (name, "arn:policy/second")),
        (f"detach_{entity_type}_policy", (name, "arn:policy/first")),
    ]
    if entity_type == "user":
        expected.extend([
            ("remove_user_from_group", ("second-group", name)),
            ("remove_user_from_group", ("first-group", name)),
            ("delete_access_key", (name, "AKIA-created")),
        ])
    expected.append((f"delete_{entity_type}", (name,)))
    failed_step = next(i for i, call in enumerate(service.calls) if call[1][:2] == (name, "failed"))
    assert [(operation, args) for operation, args, _ in service.calls[failed_step + 1:]] == expected


@pytest.mark.parametrize("entity_type", ["user", "group", "role"])
def test_iam_creation_failure_does_not_delete_an_unconfirmed_identity(entity_type):
    service = _CreateIdentityService(fail_on=f"create_{entity_type}")
    common = dict(name="research", policies=[], inline_policies=[])
    if entity_type == "user":
        payload = IAMUserCreate(**common, create_key=False, groups=[])
    elif entity_type == "group":
        payload = IAMGroupCreate(**common)
    else:
        payload = IAMRoleCreate(**common, assume_role_policy_document=EXPLICIT_ROLE_TRUST)

    with pytest.raises(RGWIAMError, match=f"create_{entity_type} failed"):
        getattr(manager_iam_support, f"create_iam_{entity_type}")(service, payload)

    assert [call[0] for call in service.calls] == [f"create_{entity_type}"]


def test_role_creation_reports_all_rollback_failures_and_preserves_cause():
    service = _CreateIdentityService(
        fail_on={"put_role_inline_policy", "detach_role_policy", "delete_role"},
    )
    payload = IAMRoleCreate(
        name="research",
        assume_role_policy_document=EXPLICIT_ROLE_TRUST,
        policies=["arn:policy/read"],
        inline_policies=[InlinePolicy(name="failed", document={})],
    )
    with pytest.raises(CompensationFailureError) as exc_info:
        manager_iam_support.create_iam_role(service, payload)

    assert str(exc_info.value) == (
        "put_role_inline_policy failed; Unable to fully roll back created IAM role research: "
        "detach_role_policy failed; delete_role failed"
    )
    assert isinstance(exc_info.value.__cause__, RGWIAMError)
    assert str(exc_info.value.__cause__) == "put_role_inline_policy failed"
    assert [call[0] for call in service.calls][-2:] == ["detach_role_policy", "delete_role"]


@pytest.mark.parametrize("entity_type", ["user", "group", "role"])
@pytest.mark.parametrize("failure_stage, expected_status", [("create", 409), ("attach", 403), ("rollback", 502)])
def test_iam_creation_routes_preserve_provider_status_unless_rollback_fails(
    monkeypatch, entity_type, failure_stage, expected_status,
):
    class _ProviderFailureService(_CreateIdentityService):
        def _record(self, operation, *args, **kwargs):
            super()._record(operation, *args, **kwargs)
            if operation == f"create_{entity_type}" and failure_stage == "create":
                cause = ClientError(
                    {"Error": {"Code": "EntityAlreadyExists"}, "ResponseMetadata": {"HTTPStatusCode": 409}},
                    operation,
                )
                raise RGWIAMError("Identity already exists") from cause
            if operation == f"attach_{entity_type}_policy":
                cause = ClientError(
                    {"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}},
                    operation,
                )
                raise RGWIAMError("Policy attachment denied") from cause
            if operation == f"delete_{entity_type}" and failure_stage == "rollback":
                raise RGWIAMError("Identity cleanup failed")

    service = _ProviderFailureService()
    audit = _Audit()
    common = dict(name="research", policies=["arn:policy/read"], inline_policies=[])
    kwargs = dict(context=_context(), current_user=object(), audit_service=audit)
    if entity_type == "user":
        module = iam_users
        payload = IAMUserCreate(**common, create_key=False, groups=[])
        monkeypatch.setattr(module, "ensure_unmanaged_iam_user", lambda *_args, **_kwargs: None)
        kwargs["db"] = object()
    elif entity_type == "group":
        module = iam_groups
        payload = IAMGroupCreate(**common)
    else:
        module = iam_roles
        payload = IAMRoleCreate(**common, assume_role_policy_document=EXPLICIT_ROLE_TRUST)
    monkeypatch.setattr(module, "get_iam_service_for_context", lambda _context: service)

    with pytest.raises(HTTPException) as exc_info:
        getattr(module, f"create_{entity_type}")(payload, **kwargs)

    assert exc_info.value.status_code == expected_status
    assert not audit.calls
    if failure_stage == "rollback":
        assert "Identity cleanup failed" in exc_info.value.detail
    elif failure_stage == "attach":
        assert service.calls[-1][0] == f"delete_{entity_type}"
    else:
        assert [operation for operation, _, _ in service.calls] == [f"create_{entity_type}"]


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_create_access_key_compensates_remote_key_when_metadata_persistence_fails(monkeypatch, cleanup_fails):
    service = _CreateIdentityService(fail_on="delete_access_key" if cleanup_fails else None)
    context = _context()
    audit = _Audit()

    class _FailingMetadata:
        def __init__(self, _db) -> None:
            pass

        def validate_payload(self, _context, _payload) -> None:
            return None

        def set_iam_metadata(self, *_args, **_kwargs):
            raise RuntimeError("metadata persistence failed")

    monkeypatch.setattr(iam_users, "ensure_unmanaged_iam_user", lambda *_args: None)
    monkeypatch.setattr(iam_users, "iam_source_reference", lambda _context: None)
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: service)
    monkeypatch.setattr(iam_users, "AccessKeyMetadataService", _FailingMetadata)

    with pytest.raises(
        CompensationFailureError if cleanup_fails else RuntimeError,
        match="remote key cleanup failed" if cleanup_fails else "metadata persistence failed",
    ):
        iam_users.create_access_key(
            "alice",
            AccessKeyMetadataInput(name="backup"),
            context=context,
            current_user=object(),
            audit_service=audit,
            db=object(),
        )

    assert [call[0] for call in service.calls] == ["create_access_key", "delete_access_key"]
    assert service.calls[-1][1] == ("alice", "AKIA-created")
    assert audit.calls == []


def test_role_create_orchestration_applies_all_policies_and_audits(monkeypatch):
    service = _CreateIdentityService()
    audit = _Audit()
    context = _context()
    payload = IAMRoleCreate(
        name="reader",
        path="/service/",
        assume_role_policy_document=EXPLICIT_ROLE_TRUST,
        max_session_duration=7200,
        tags=[IAMTag(key="team", value="storage")],
        policies=["arn:policy/read"],
        inline_policies=[InlinePolicy(name="local-read", document={"Statement": []})],
    )
    monkeypatch.setattr(iam_roles, "get_iam_service_for_context", lambda _context: service)

    result = iam_roles.create_role(
        payload,
        context=context,
        current_user=object(),
        audit_service=audit,
    )

    assert result.name == "reader"
    assert [call[0] for call in service.calls] == [
        "create_role",
        "attach_role_policy",
        "put_role_inline_policy",
    ]
    assert service.calls[0][1][1] == EXPLICIT_ROLE_TRUST
    assert audit.calls[0]["metadata"] == {
        "policies": ["arn:policy/read"],
        "inline_policies": ["local-read"],
        "max_session_duration": 7200,
        "tag_keys": ["team"],
    }


def test_role_create_orchestration_rolls_back_after_policy_failure():
    service = _CreateIdentityService(fail_on="put_role_inline_policy")
    payload = IAMRoleCreate(
        name="reader",
        assume_role_policy_document=EXPLICIT_ROLE_TRUST,
        policies=["arn:policy/read"],
        inline_policies=[InlinePolicy(name="local-read", document={})],
    )

    with pytest.raises(RGWIAMError, match="put_role_inline_policy failed"):
        manager_iam_support.create_iam_role(service, payload)

    assert [call[0] for call in service.calls] == [
        "create_role",
        "attach_role_policy",
        "put_role_inline_policy",
        "detach_role_policy",
        "delete_role",
    ]


def test_group_create_orchestration_does_not_absorb_unexpected_runtime_errors():
    service = _CreateIdentityService()
    payload = IAMGroupCreate(
        name="researchers",
        policies=["arn:policy/read"],
        inline_policies=[],
    )
    regression = RuntimeError("unexpected manager IAM regression")

    def fail_attach(name: str, policy_arn: str) -> None:
        service.calls.append(("attach_group_policy", (name, policy_arn), {}))
        raise regression

    service.attach_group_policy = fail_attach  # type: ignore[method-assign]

    with pytest.raises(RuntimeError) as exc_info:
        manager_iam_support.create_iam_group(service, payload)

    assert exc_info.value is regression
    assert [call[0] for call in service.calls] == ["create_group", "attach_group_policy"]


def test_user_detail_rehydrates_provider_relationships(monkeypatch):
    service = _UserService()
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _account: service)
    monkeypatch.setattr(iam_users, "managed_iam_principal", lambda *_args: None)

    result = iam_users.get_user("alice", context=_context(), db=object(), _=object())

    assert result.path == "/old/"
    assert result.groups == ["researchers"]
    assert result.policies == ["arn:policy/read"]
    assert result.inline_policies == ["inline-read"]
    assert result.has_keys is True


def test_update_user_renames_moves_metadata_and_audits_changed_fields(monkeypatch):
    service = _UserService()
    audit = _Audit()
    metadata = _Metadata(object())
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _account: service)
    monkeypatch.setattr(manager_iam_support, "managed_iam_principal", lambda *_args: None)
    monkeypatch.setattr(iam_users, "managed_iam_principal", lambda *_args: None)
    monkeypatch.setattr(manager_iam_support, "AccessKeyMetadataService", lambda _db: metadata)
    context = _context()

    result = iam_users.update_user(
        "alice",
        IAMUserUpdate(name="alice-renamed", path="/service/"),
        context=context,
        current_user=object(),
        audit_service=audit,
        db=object(),
    )

    assert service.update_calls == [{"name": "alice", "new_name": "alice-renamed", "new_path": "/service/"}]
    assert metadata.calls == [(7, "alice", "alice-renamed")]
    assert result.name == "alice-renamed"
    assert result.path == "/service/"
    assert len(audit.calls) == 1
    assert audit.calls[0]["action"] == "update_iam_user"
    assert audit.calls[0]["execution_context"] is context
    assert audit.calls[0]["metadata"] == {"previous_name": "alice", "name_updated": True, "path_updated": True}


@pytest.mark.parametrize("kind", ["user", "group"])
@pytest.mark.parametrize("apply_name,apply_path", [(False, False), (True, False), (False, True), (True, True)])
def test_identity_update_audits_only_confirmed_changes(monkeypatch, kind, apply_name, apply_path):
    audit = _Audit()
    metadata = _Metadata(object())
    monkeypatch.setattr(manager_iam_support, "managed_iam_principal", lambda *_args: None)
    monkeypatch.setattr(iam_users, "managed_iam_principal", lambda *_args: None)
    monkeypatch.setattr(manager_iam_support, "AccessKeyMetadataService", lambda _db: metadata)
    if kind == "user":
        service = _UserService()
        route = iam_users.update_user
        payload = IAMUserUpdate(name="renamed", path="/service/")
        kwargs = {"db": object()}
        monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: service)
    else:
        service = _GroupService()
        route = iam_groups.update_group
        payload = IAMGroupUpdate(name="renamed", path="/service/")
        kwargs = {}
        monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _context: service)

    old_name = service.current_name
    original_update = getattr(service, f"update_{kind}")

    def partial_update(name, *, new_name, new_path):
        original_update(name, new_name=new_name if apply_name else None,
                        new_path=new_path if apply_path else None)

    monkeypatch.setattr(service, f"update_{kind}", partial_update)
    if apply_name and apply_path:
        result = route(old_name, payload, context=_context(), current_user=object(), audit_service=audit, **kwargs)
        assert result.name == "renamed"
        assert result.path == "/service/"
    else:
        with pytest.raises(HTTPException) as exc_info:
            route(old_name, payload, context=_context(), current_user=object(), audit_service=audit, **kwargs)
        assert exc_info.value.status_code == 502
        assert "could not be confirmed" in exc_info.value.detail
    assert metadata.calls == ([(7, old_name, "renamed")] if kind == "user" and apply_name else [])
    if apply_name or apply_path:
        assert len(audit.calls) == 1
        assert audit.calls[0]["entity_id"] == ("renamed" if apply_name else old_name)
        assert audit.calls[0]["metadata"] == {
            "previous_name": old_name if apply_name else None,
            "name_updated": apply_name,
            "path_updated": apply_path,
        }
    else:
        assert audit.calls == []


@pytest.mark.parametrize("kind", ["user", "group"])
def test_identity_path_update_rejects_unchanged_provider_state(monkeypatch, kind):
    audit = _Audit()
    monkeypatch.setattr(manager_iam_support, "managed_iam_principal", lambda *_args: None)
    if kind == "user":
        service = _UserService()
        service.update_user = lambda *args, **kwargs: None
        monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: service)
        route, payload, kwargs = iam_users.update_user, IAMUserUpdate(path="/new/"), {"db": object()}
    else:
        service = _GroupService()
        service.update_group = lambda *args, **kwargs: None
        monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _context: service)
        route, payload, kwargs = iam_groups.update_group, IAMGroupUpdate(path="/new/"), {}
    with pytest.raises(HTTPException) as exc_info:
        route(service.current_name, payload, context=_context(), current_user=object(), audit_service=audit, **kwargs)
    assert exc_info.value.status_code == 502
    assert "path" in exc_info.value.detail
    assert audit.calls == []


def test_user_rename_does_not_move_metadata_to_different_identity(monkeypatch):
    service = _UserService()
    audit = _Audit()
    metadata = _Metadata(object())

    def lookup(name):
        return IAMUser(name=name, user_id="original" if name == "alice" else "different", path="/old/")

    service.get_user = lookup
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: service)
    monkeypatch.setattr(manager_iam_support, "managed_iam_principal", lambda *_args: None)
    monkeypatch.setattr(manager_iam_support, "AccessKeyMetadataService", lambda _db: metadata)

    with pytest.raises(HTTPException) as exc_info:
        iam_users.update_user("alice", IAMUserUpdate(name="renamed"), context=_context(),
                              current_user=object(), audit_service=audit, db=object())
    assert exc_info.value.status_code == 502
    assert "original identity" in exc_info.value.detail
    assert metadata.calls == []
    assert audit.calls == []


def test_user_rename_audited_before_loading_relationships(monkeypatch):
    service = _UserService()
    audit = _Audit()
    metadata = _Metadata(object())
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: service)
    monkeypatch.setattr(manager_iam_support, "managed_iam_principal", lambda *_args: None)
    monkeypatch.setattr(manager_iam_support, "AccessKeyMetadataService", lambda _db: metadata)

    def failed_relationship_read(_name):
        raise RGWIAMError("Unable to list IAM user groups")

    service.list_groups_for_user = failed_relationship_read
    with pytest.raises(HTTPException) as exc_info:
        iam_users.update_user("alice", IAMUserUpdate(name="renamed"), context=_context(),
                              current_user=object(), audit_service=audit, db=object())
    assert exc_info.value.status_code == 502
    assert metadata.calls == [(7, "alice", "renamed")]
    assert audit.calls[0]["metadata"] == {
        "previous_name": "alice", "name_updated": True, "path_updated": False,
    }


def test_identity_noop_avoids_mutation_and_reload():
    existing = IAMGroup(name="researchers", path="/old/")
    result = manager_iam_support.update_iam_identity(
        existing, identity_name="researchers", requested_name="researchers", requested_path="/old/",
        update=lambda *args, **kwargs: pytest.fail("No mutation expected"),
        reload=lambda *args: pytest.fail("No reload expected"),
    )
    result.require_confirmed()
    assert result.identity is existing
    assert not result.name_updated and not result.path_updated


@pytest.mark.parametrize("observed_status", ["Inactive", "Active", None, "missing"])
def test_iam_access_key_status_requires_provider_confirmation(monkeypatch, observed_status):
    audit = _Audit()
    calls = []
    keys = [AccessKey(access_key_id="other", status="Inactive")]
    if observed_status != "missing":
        keys.append(AccessKey(access_key_id="target", status=observed_status))
    service = SimpleNamespace(
        update_access_key_status=lambda *args: calls.append(args),
        list_access_keys=lambda _name: keys,
    )
    monkeypatch.setattr(iam_users, "ensure_unmanaged_iam_user", lambda *_args: None)
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: service)
    if observed_status == "Inactive":
        result = iam_users.update_access_key_status(
            "alice", "target", AccessKeyStatusChange(active=False), context=_context(),
            current_user=object(), audit_service=audit, db=object(),
        )
        assert result is keys[-1]
        assert audit.calls[0]["metadata"] == {"access_key_id": "target", "active": False}
    else:
        with pytest.raises(HTTPException) as exc_info:
            iam_users.update_access_key_status(
                "alice", "target", AccessKeyStatusChange(active=False), context=_context(),
                current_user=object(), audit_service=audit, db=object(),
            )
        assert exc_info.value.status_code == 502
        assert "could not be confirmed" in exc_info.value.detail
        assert not audit.calls
    assert calls == [("alice", "target", "Inactive")]


@pytest.mark.parametrize("kind", ["user", "key"])
@pytest.mark.parametrize("observed", ["removed", "present", "missing_user", "denied"])
def test_iam_deletion_preserves_metadata_until_provider_confirmation(monkeypatch, kind, observed):
    audit = _Audit()
    calls = []
    metadata_calls = []

    def provider_error(code):
        cause = ClientError({"Error": {"Code": code, "Message": code}}, "ReadIdentity")
        raise RGWIAMError("Unable to reload identity") from cause

    def get_user(_name):
        if observed == "denied":
            provider_error("AccessDenied")
        return IAMUser(name="alice") if observed == "present" else None

    def list_keys(_name):
        if observed == "denied":
            provider_error("AccessDenied")
        if observed == "missing_user":
            provider_error("NoSuchEntity")
        keys = [AccessKey(access_key_id="other", status="Active")]
        if observed == "present":
            keys.append(AccessKey(access_key_id="target", status="Active"))
        return keys

    service = SimpleNamespace(
        delete_user=lambda *args: calls.append(args),
        delete_access_key=lambda *args: calls.append(args),
        get_user=get_user,
        list_access_keys=list_keys,
    )
    metadata = SimpleNamespace(
        delete_iam_principal_metadata=lambda *args: metadata_calls.append(args),
        delete_iam_metadata=lambda *args: metadata_calls.append(args),
    )
    monkeypatch.setattr(iam_users, "ensure_unmanaged_iam_user", lambda *_args: None)
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: service)
    monkeypatch.setattr(iam_users, "AccessKeyMetadataService", lambda _db: metadata)
    route = iam_users.delete_user if kind == "user" else iam_users.delete_access_key
    args = ("alice",) if kind == "user" else ("alice", "target")
    kwargs = dict(context=_context(), current_user=object(), audit_service=audit, db=object())
    if observed in {"removed", "missing_user"}:
        route(*args, **kwargs)
        assert metadata_calls == [(7, *args)]
        assert len(audit.calls) == 1
    else:
        with pytest.raises(HTTPException) as exc_info:
            route(*args, **kwargs)
        assert exc_info.value.status_code == 502
        assert metadata_calls == []
        assert audit.calls == []
    assert calls == [args]


def test_update_user_blocks_bucketreef_managed_identity(monkeypatch):
    service = _UserService()
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _account: service)
    monkeypatch.setattr(
        manager_iam_support,
        "managed_iam_principal",
        lambda _db, _account, _name: ManagedIAMPrincipal("portal"),
    )

    with pytest.raises(HTTPException) as exc_info:
        iam_users.update_user(
            "alice", IAMUserUpdate(name="renamed"), context=_context(), current_user=object(), audit_service=_Audit(), db=object()
        )

    assert exc_info.value.status_code == 409
    assert service.update_calls == []


def test_manager_cannot_claim_a_tracked_personal_iam_name(monkeypatch):
    service = _UserService()
    monkeypatch.setattr(manager_iam_support, "managed_iam_principal", lambda _db, _context, name:
                        ManagedIAMPrincipal("private_access", 12) if name == "tracked" else None)
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: service)
    with pytest.raises(HTTPException) as exc_info:
        iam_users.update_user("alice", IAMUserUpdate(name="tracked"), context=_context(),
                              current_user=object(), audit_service=_Audit(), db=object())
    assert exc_info.value.status_code == 409
    assert service.update_calls == []
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _context: pytest.fail("IAM must not be called"))
    with pytest.raises(HTTPException) as exc_info:
        iam_users.create_user(IAMUserCreate(name="tracked", create_key=False, groups=[], policies=[], inline_policies=[]), context=_context(),
                              current_user=object(), audit_service=_Audit(), db=object())
    assert exc_info.value.status_code == 409


def test_external_portal_iam_identity_is_managed_until_revocation_completes(db_session, monkeypatch):
    account = make_s3_account(db_session, id=7, name="manager-iam-protection")
    db_session.add(account)
    db_session.flush()
    storage_space = PortalStorageSpaceMetadata(
        account_id=account.id,
        bucket_name="managed-space",
        visibility="shared",
    )
    db_session.add(storage_space)
    db_session.flush()
    active_username = "bkr-portal-external-active"
    pending_username = "bkr-portal-external-pending"
    revoked_username = "bkr-portal-external-revoked"
    db_session.add_all(
        [
            PortalExternalAccessCredential(
                account_id=account.id,
                storage_space_metadata_id=storage_space.id,
                bucket_name=storage_space.bucket_name,
                external_email="active@example.test",
                permission="read_only",
                iam_username=active_username,
                access_key_id="AKIA-ACTIVE",
                status="Active",
            ),
            PortalExternalAccessCredential(
                account_id=account.id,
                storage_space_metadata_id=storage_space.id,
                bucket_name=storage_space.bucket_name,
                external_email="pending@example.test",
                permission="read_write",
                iam_username=pending_username,
                access_key_id="AKIA-PENDING",
                status="RevocationPending",
            ),
            PortalExternalAccessCredential(
                account_id=account.id,
                storage_space_metadata_id=storage_space.id,
                bucket_name=storage_space.bucket_name,
                external_email="revoked@example.test",
                permission="read_only",
                iam_username=revoked_username,
                access_key_id="AKIA-REVOKED",
                status="Inactive",
                revoked_at=utcnow(),
            ),
        ]
    )
    db_session.flush()

    for username, key_id, owner in (
        (active_username, "AKIA-ACTIVE", "active@example.test"),
        (pending_username, "AKIA-PENDING", "pending@example.test"),
    ):
        assert manager_iam_support.managed_iam_principal(
            db_session, _context(), username,
        ) == ManagedIAMPrincipal("portal", owner=owner, key_owners={key_id: owner})
        with pytest.raises(ManagerIAMManagedUserConflictError):
            manager_iam_support.ensure_unmanaged_iam_user(
                db_session,
                _context(),
                username,
            )

    assert manager_iam_support.managed_iam_principal(
        db_session,
        _context(),
        revoked_username,
    ) is None

    for username, key_id, owner in (
        (active_username, "AKIA-ACTIVE", "active@example.test"),
        (pending_username, "AKIA-PENDING", "pending@example.test"),
        (revoked_username, "AKIA-REVOKED", None),
    ):
        service = SimpleNamespace(list_access_keys=lambda _: [
            AccessKey(access_key_id=key_id), AccessKey(access_key_id="AK-ADDITIONAL"),
        ])
        monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _: service)
        keys = iam_users.list_access_keys(username, _context(), object(), db_session)
        assert [key.is_private_access_managed for key in keys] == [False, False]
        assert [key.management_source for key in keys] == ["portal" if owner else None] * 2
        assert [key.management_owner for key in keys] == [owner, owner]


def test_pending_portal_iam_revocation_reserves_identity_until_cleanup(db_session, monkeypatch):
    account = make_s3_account(db_session, id=7, name="pending-portal-iam-protection")
    db_session.add(account)
    db_session.flush()
    pending = PortalIAMRevocation(
        account_id=account.id,
        user_id=123,
        iam_user_id="pending-iam-id",
        iam_username="pending-portal-user",
    )
    db_session.add(pending)
    db_session.flush()
    username = pending.iam_username
    context = _context()

    assert manager_iam_support.managed_iam_principal(db_session, context, username) == ManagedIAMPrincipal("portal")
    with pytest.raises(ManagerIAMManagedUserConflictError):
        manager_iam_support.ensure_unmanaged_iam_user(db_session, context, username)

    service = _UserService()
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _account: service)
    audit = _Audit()
    with pytest.raises(HTTPException) as rename_error:
        iam_users.update_user(
            "alice", IAMUserUpdate(name=username), context=context, current_user=object(),
            audit_service=audit, db=db_session,
        )
    assert rename_error.value.status_code == 409
    assert service.update_calls == []

    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _account: pytest.fail("IAM must not be called"))
    with pytest.raises(HTTPException) as create_error:
        iam_users.create_user(
            IAMUserCreate(name=username, create_key=False, groups=[], policies=[], inline_policies=[]),
            context=context, current_user=object(),
            audit_service=audit, db=db_session,
        )
    assert create_error.value.status_code == 409
    assert audit.calls == []

    other_context = _context()
    other_context.id = 8
    assert manager_iam_support.managed_iam_principal(db_session, other_context, username) is None
    db_session.delete(pending)
    db_session.flush()
    assert manager_iam_support.managed_iam_principal(db_session, context, username) is None


def test_iam_page_batches_managed_principals_with_source_and_owner_precedence(db_session, monkeypatch):
    account = make_s3_account(db_session, id=7, name="iam-page")
    other_account = make_s3_account(db_session, id=8, name="other-iam-page")
    owner = User(email="owner@example.test", full_name="Local owner", hashed_password="x", role="ui_user", is_active=True)
    other_owner = User(email="other@example.test", hashed_password="x", role="ui_user", is_active=True)
    db_session.add_all([account, other_account, owner, other_owner])
    db_session.flush()
    space = PortalStorageSpaceMetadata(account_id=7, bucket_name="space", visibility="shared")
    db_session.add(space)
    db_session.flush()

    def private(source_kind, source_id, username, access_key):
        return ManagedPrivateAccess(
            owner_user_id=owner.id, source_context_type=source_kind, source_context_id=source_id,
            remote_principal_type="iam_user", remote_principal_identifier=username,
            iam_username=username, access_key_id=access_key, state="active",
        )

    db_session.add_all([
        private("account", 7, "private", "AK-PRIVATE"),
        private("account", 8, "foreign", "AK-FOREIGN"),
        private("connection", 7, "connection", "AK-CONNECTION"),
        AccountIAMUser(account_id=7, user_id=owner.id, iam_user_id="local-id", iam_username="local", active_access_key="AK-LOCAL"),
        AccountIAMUser(account_id=8, user_id=other_owner.id, iam_user_id="foreign-id", iam_username="foreign"),
        PortalExternalAccessCredential(
            account_id=7, storage_space_metadata_id=space.id, bucket_name="space",
            external_email="external@example.test", permission="read_only",
            iam_username="local", access_key_id="AK-EXTERNAL", status="Active",
        ),
        PortalExternalAccessCredential(
            account_id=7, storage_space_metadata_id=space.id, bucket_name="space",
            external_email="pending@example.test", permission="read_only",
            iam_username="pending", access_key_id="AK-PENDING", status="RevocationPending",
        ),
        PortalExternalAccessCredential(
            account_id=7, storage_space_metadata_id=space.id, bucket_name="space",
            external_email="revoked@example.test", permission="read_only",
            iam_username="revoked", access_key_id="AK-REVOKED", status="Inactive", revoked_at=utcnow(),
        ),
        PortalIAMRevocation(account_id=7, user_id=other_owner.id, iam_user_id="pending-id", iam_username="revoking"),
        PortalIAMRevocation(account_id=7, user_id=999999, iam_user_id="deleted-id", iam_username="deleted-owner"),
    ])
    db_session.commit()
    names = ["private", "local", "pending", "revoking", "deleted-owner", "revoked", "foreign", "connection", "unmanaged"]
    service = SimpleNamespace(list_users_page=lambda **_: ([IAMUser(name=name) for name in names], "next"))
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _: service)
    statements = []

    def capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        page = iam_users.list_users_page(IAMDetailedPageRequest(), _context(), db_session, object())
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert len(statements) == 4
    assert page.next_marker == "next"
    assert [item.name for item in page.items] == names
    assert [(item.management_source, item.management_owner) for item in page.items] == [
        ("private_access", "Local owner"), ("portal", "Local owner"), ("portal", "pending@example.test"),
        ("portal", "other@example.test"), ("portal", None),
        (None, None), (None, None), (None, None), (None, None),
    ]
    assert [item.is_bucketreef_managed for item in page.items] == [True] * 5 + [False] * 4
    assert [item.is_private_access_managed for item in page.items] == [True] + [False] * 8

    service.list_group_users = lambda _: [IAMUser(name=name) for name in names]
    monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _: service)
    statements.clear()
    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        members = iam_groups.list_group_users("operators", _context(), object(), db_session)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert len(statements) == 4
    assert members == page.items

    service.list_access_keys = lambda _: [AccessKey(access_key_id=key) for key in ("AK-LOCAL", "AK-EXTERNAL", "AK-ADDITIONAL")]
    keys = iam_users.list_access_keys("local", _context(), object(), db_session)
    assert [key.management_source for key in keys] == ["portal"] * 3
    assert [key.management_owner for key in keys] == ["Local owner", "external@example.test", "Local owner"]

    connection_context = _context()
    connection_context.s3_connection_id = 7
    assert manager_iam_support.managed_iam_principals(db_session, connection_context, set(names)) == {
        "connection": ManagedIAMPrincipal("private_connection", owner="Local owner"),
    }


def test_update_user_maps_provider_name_conflict_to_http_409(monkeypatch):
    service = _UserService()

    def conflict(*_args, **_kwargs):
        error = ClientError(
            {"Error": {"Code": "EntityAlreadyExists", "Message": "exists"}, "ResponseMetadata": {"HTTPStatusCode": 409}},
            "UpdateUser",
        )
        raise RGWIAMError("Unable to update IAM user") from error

    service.update_user = conflict
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _account: service)
    monkeypatch.setattr(manager_iam_support, "managed_iam_principal", lambda *_args: None)

    with pytest.raises(HTTPException) as exc_info:
        iam_users.update_user(
            "alice", IAMUserUpdate(name="taken"), context=_context(), current_user=object(), audit_service=_Audit(), db=object()
        )

    assert exc_info.value.status_code == 409


def test_group_detail_update_and_managed_protection(monkeypatch):
    service = _GroupService()
    audit = _Audit()
    monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _account: service)
    context = _context()

    detail = iam_groups.get_group("researchers", context=context, _=object())
    assert detail.path == "/old/"
    result = iam_groups.update_group(
        "researchers", IAMGroupUpdate(name="scientists", path="/teams/"), context=context, current_user=object(), audit_service=audit
    )
    assert result.name == "scientists"
    assert service.update_calls == [{"name": "researchers", "new_name": "scientists", "new_path": "/teams/"}]
    assert audit.calls[0]["action"] == "update_iam_group"
    assert audit.calls[0]["execution_context"] is context

    with pytest.raises(HTTPException) as exc_info:
        iam_groups.update_group(
            "bkr-portal-user", IAMGroupUpdate(path="/moved/"), context=context, current_user=object(), audit_service=audit
        )
    assert exc_info.value.status_code == 409


@pytest.mark.parametrize("target_group", sorted(iam_groups.PORTAL_MANAGED_IAM_GROUP_NAMES))
def test_group_rename_cannot_claim_portal_managed_name(monkeypatch, target_group):
    service = _GroupService()
    audit = _Audit()
    monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _account: service)

    with pytest.raises(HTTPException) as exc_info:
        iam_groups.update_group(
            "researchers",
            IAMGroupUpdate(name=target_group),
            context=_context(),
            current_user=object(),
            audit_service=audit,
        )

    assert exc_info.value.status_code == 409
    assert service.update_calls == []
    assert service.current_name == "researchers"
    assert audit.calls == []


@pytest.mark.parametrize("group_name", ["bkr-portal-manager", "bkr-portal-user"])
@pytest.mark.parametrize("operation,extra", [
    ("create_group", {"payload": IAMGroupCreate(name="bkr-portal-manager", policies=[], inline_policies=[])}),
    ("update_group", {"payload": IAMGroupUpdate(path="/moved/")}),
    ("delete_group", {}),
    ("add_user_to_group", {"payload": IAMUser(name="alice")}),
    ("remove_user_from_group", {"user_name": "alice"}),
    ("put_group_inline_policy", {"policy_name": "bkr-portal-manager", "payload": InlinePolicy(name="bkr-portal-manager", document={})}),
    ("delete_group_inline_policy", {"policy_name": "bkr-portal-manager"}),
    ("attach_group_policy", {"payload": Policy(name="read", arn="arn:policy/read")}),
    ("detach_group_policy", {"policy_arn": "arn:policy/read"}),
])
def test_portal_group_mutations_are_rejected_before_iam_calls(monkeypatch, group_name, operation, extra):
    if operation == "create_group":
        extra = {"payload": IAMGroupCreate(name=group_name, policies=[], inline_policies=[])}
        kwargs = extra
    else:
        kwargs = {"group_name": group_name, **extra}
    if operation in {"add_user_to_group", "remove_user_from_group"}:
        kwargs["db"] = object()

    monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _account: pytest.fail("IAM must not be called"))
    audit = _Audit()
    with pytest.raises(HTTPException) as exc_info:
        getattr(iam_groups, operation)(
            **kwargs, context=_context(), current_user=object(), audit_service=audit,
        )
    assert exc_info.value.status_code == 409
    assert audit.calls == []


@pytest.mark.parametrize("management_source", ["portal", "private_access", "private_connection"])
@pytest.mark.parametrize("operation,extra", [
    ("delete_user", {}),
    ("create_access_key", {}),
    ("update_access_key_metadata", {"access_key_id": "AKIA", "payload": AccessKeyMetadataInput(name="key")}),
    ("update_access_key_status", {"access_key_id": "AKIA", "payload": AccessKeyStatusChange(active=False)}),
    ("delete_access_key", {"access_key_id": "AKIA"}),
    ("put_user_inline_policy", {"policy_name": "p", "payload": InlinePolicy(name="p", document={})}),
    ("delete_user_inline_policy", {"policy_name": "p"}),
    ("attach_user_policy", {"payload": Policy(name="read", arn="arn:policy/read")}),
    ("detach_user_policy", {"policy_arn": "arn:policy/read"}),
])
def test_managed_user_mutations_follow_workflow_permissions(monkeypatch, management_source, operation, extra):
    monkeypatch.setattr(
        manager_iam_support, "managed_iam_principal",
        lambda _db, _account, _name: ManagedIAMPrincipal(management_source),
    )
    if management_source == "private_access" and operation in {
        "put_user_inline_policy", "delete_user_inline_policy", "attach_user_policy", "detach_user_policy",
    }:
        service = _CreateIdentityService()
        monkeypatch.setattr(service, "get_user_inline_policy", lambda *_: None, raising=False)
        monkeypatch.setattr(service, "get_policy", lambda *_: None, raising=False)
        monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _: service)
        audit = _Audit()
        getattr(iam_users, operation)(
            "alice", **extra, context=_context(), current_user=object(), audit_service=audit, db=object(),
        )
        assert len(service.calls) == 1 and service.calls[0][0] == operation
        assert len(audit.calls) == 1
        return
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _account: pytest.fail("IAM must not be called"))
    audit = _Audit()
    with pytest.raises(HTTPException) as exc_info:
        getattr(iam_users, operation)(
            "alice", **extra, context=_context(), current_user=object(), audit_service=audit, db=object(),
        )
    assert exc_info.value.status_code == 409
    assert audit.calls == []


@pytest.mark.parametrize("management_source", ["portal", "private_access", "private_connection"])
@pytest.mark.parametrize("operation,extra", [
    ("add_user_to_group", {"payload": IAMUser(name="alice")}),
    ("remove_user_from_group", {"user_name": "alice"}),
])
def test_managed_user_group_membership_follows_workflow_permissions(monkeypatch, management_source, operation, extra):
    monkeypatch.setattr(
        manager_iam_support, "managed_iam_principal",
        lambda _db, _account, _name: ManagedIAMPrincipal(management_source),
    )
    if management_source == "private_access":
        service = _CreateIdentityService()
        monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _: service)
        audit = _Audit()
        getattr(iam_groups, operation)(
            "researchers", **extra, context=_context(), current_user=object(), audit_service=audit, db=object(),
        )
        assert service.calls == [(operation, ("researchers", "alice"), {})]
        assert len(audit.calls) == 1
        return
    monkeypatch.setattr(iam_groups, "get_iam_service_for_context", lambda _account: pytest.fail("IAM must not be called"))
    audit = _Audit()
    with pytest.raises(HTTPException) as exc_info:
        getattr(iam_groups, operation)(
            "researchers", **extra, context=_context(), current_user=object(), audit_service=audit, db=object(),
        )
    assert exc_info.value.status_code == 409
    assert audit.calls == []


@pytest.mark.parametrize("group_name", ["bkr-portal-manager", "bkr-portal-user"])
def test_iam_user_creation_rejects_portal_managed_group_membership(monkeypatch, group_name):
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _account: pytest.fail("IAM must not be called"))
    audit = _Audit()
    with pytest.raises(HTTPException) as exc_info:
        iam_users.create_user(
            IAMUserCreate(
                name="alice",
                create_key=False,
                groups=[group_name],
                policies=[],
                inline_policies=[],
            ),
            context=_context(), current_user=object(), audit_service=audit,
        )
    assert exc_info.value.status_code == 409
    assert audit.calls == []


def test_update_role_calls_only_changed_native_operations_and_audits_each_success(monkeypatch):
    service = _RoleService()
    audit = _Audit()
    monkeypatch.setattr(iam_roles, "get_iam_service_for_context", lambda _account: service)
    context = _context()

    unchanged = iam_roles.update_role(
        "reader",
        IAMRoleUpdate(max_session_duration=3600, assume_role_policy_document={"Statement": [], "Version": "2012-10-17"}),
        context=context,
        current_user=object(),
        audit_service=audit,
    )
    assert unchanged.max_session_duration == 3600
    assert service.duration_calls == []
    assert service.policy_calls == []
    assert audit.calls == []

    updated_policy = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow"}]}
    updated = iam_roles.update_role(
        "reader",
        IAMRoleUpdate(max_session_duration=7200, assume_role_policy_document=updated_policy),
        context=context,
        current_user=object(),
        audit_service=audit,
    )
    assert updated.max_session_duration == 7200
    assert service.duration_calls == [7200]
    assert service.policy_calls == [updated_policy]
    assert [call["metadata"] for call in audit.calls] == [
        {"max_session_duration": 7200},
        {"assume_role_policy_updated": True},
    ]
    assert all(call["execution_context"] is context for call in audit.calls)


def test_update_role_keeps_audit_for_successful_duration_before_later_failure(monkeypatch):
    service = _RoleService()
    service.fail_policy_update = True
    audit = _Audit()
    monkeypatch.setattr(iam_roles, "get_iam_service_for_context", lambda _account: service)

    with pytest.raises(HTTPException) as exc_info:
        iam_roles.update_role(
            "reader",
            IAMRoleUpdate(max_session_duration=7200, assume_role_policy_document={"Version": "2012-10-17", "Statement": [{}]}),
            context=_context(),
            current_user=object(),
            audit_service=audit,
        )

    assert exc_info.value.status_code == 502
    assert service.duration_calls == [7200]
    assert [call["metadata"] for call in audit.calls] == [{"max_session_duration": 7200}]


def test_role_tags_preserve_duplicate_keys_and_delete_all_values(monkeypatch):
    service = _RoleService()
    audit = _Audit()
    monkeypatch.setattr(iam_roles, "get_iam_service_for_context", lambda _account: service)
    context = _context()

    listed = iam_roles.list_role_tags("reader", context=context, _=object())
    assert [(tag.key, tag.value) for tag in listed] == [("team", "storage"), ("team", "research")]

    added = [IAMTag(key="scope", value="one"), IAMTag(key="scope", value="two")]
    iam_roles.put_role_tags("reader", added, context=context, current_user=object(), audit_service=audit)
    assert service.tag_calls == [added]
    remaining = iam_roles.delete_role_tag("reader", "team", context=context, current_user=object(), audit_service=audit)
    assert service.untag_calls == [["team"]]
    assert all(tag.key != "team" for tag in remaining)
    assert [call["action"] for call in audit.calls] == ["tag_iam_role", "untag_iam_role"]
    assert audit.calls[0]["metadata"] == {"tag_keys": ["scope", "scope"]}
    assert audit.calls[1]["metadata"] == {"tag_keys": ["team"]}


def test_role_tag_update_rejects_provider_false_success(monkeypatch):
    service = _RoleService()
    audit = _Audit()
    monkeypatch.setattr(iam_roles, "get_iam_service_for_context", lambda _account: service)
    service.tag_role = lambda _name, tags: service.tag_calls.append(tags)

    with pytest.raises(HTTPException) as exc_info:
        iam_roles.put_role_tags(
            "reader",
            [IAMTag(key="scope", value="functional")],
            context=_context(),
            current_user=object(),
            audit_service=audit,
        )

    assert exc_info.value.status_code == 502
    assert "did not persist" in str(exc_info.value.detail)
    assert audit.calls == []


def test_role_tag_delete_rejects_provider_false_success(monkeypatch):
    service = _RoleService()
    audit = _Audit()
    monkeypatch.setattr(iam_roles, "get_iam_service_for_context", lambda _account: service)
    service.untag_role = lambda _name, keys: service.untag_calls.append(keys)

    with pytest.raises(HTTPException) as exc_info:
        iam_roles.delete_role_tag(
            "reader",
            "team",
            context=_context(),
            current_user=object(),
            audit_service=audit,
        )

    assert exc_info.value.status_code == 502
    assert "did not persist" in str(exc_info.value.detail)
    assert audit.calls == []


@pytest.mark.parametrize("model", [IAMUserUpdate, IAMGroupUpdate])
def test_iam_identity_update_path_validation_is_shared(model):
    assert model(path="/").path == "/"
    assert model(path="/service/").path == "/service/"
    with pytest.raises(ValidationError):
        model(path="service")
    with pytest.raises(ValidationError):
        model(path="/" + "x" * 511 + "/")


def test_iam_role_update_rejects_unsupported_path_field():
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        IAMRoleUpdate.model_validate({"path": "/service/"})


@pytest.mark.parametrize(
    ("model", "field"),
    [
        (IAMUserUpdate, "name"),
        (IAMUserUpdate, "path"),
        (IAMGroupUpdate, "name"),
        (IAMGroupUpdate, "path"),
        (IAMRoleUpdate, "assume_role_policy_document"),
        (IAMRoleUpdate, "max_session_duration"),
    ],
)
def test_iam_updates_reject_explicit_null_for_concrete_fields(model, field):
    with pytest.raises(ValidationError, match=rf"{field} cannot be null"):
        model.model_validate({field: None})


def test_role_create_requires_explicit_assume_role_policy():
    with pytest.raises(ValidationError, match="assume_role_policy_document"):
        IAMRoleCreate.model_validate({"name": "reader", "policies": [], "inline_policies": []})


@pytest.mark.parametrize("document", ['{"Statement":[]}', [], 42, False])
def test_iam_role_trust_policy_requires_an_object(client, monkeypatch, document):
    overrides = client.app.dependency_overrides
    monkeypatch.setitem(overrides, iam_roles.get_s3_execution_context, _context)
    monkeypatch.setitem(overrides, iam_roles.require_iam_capable_manager, object)
    monkeypatch.setattr(
        iam_roles,
        "get_iam_service_for_context",
        lambda _context: pytest.fail("Invalid trust policies must not reach IAM"),
    )

    create = client.post(
        "/api/manager/iam/roles",
        json={"name": "reader", "assume_role_policy_document": document, "policies": [], "inline_policies": []},
    )
    update = client.patch(
        "/api/manager/iam/roles/reader",
        json={"assume_role_policy_document": document, "max_session_duration": 7200},
    )
    assert create.status_code == update.status_code == 422
    for response in (create, update):
        assert any(
            error["loc"] == ["body", "assume_role_policy_document"]
            for error in response.json()["detail"]
        )


@pytest.mark.parametrize("duration", [3599, 43201])
def test_role_duration_bounds_are_enforced(duration):
    with pytest.raises(ValidationError):
        IAMRoleCreate(
            name="reader",
            assume_role_policy_document=EXPLICIT_ROLE_TRUST,
            max_session_duration=duration,
            policies=[],
            inline_policies=[],
        )
    with pytest.raises(ValidationError):
        IAMRoleUpdate(max_session_duration=duration)


@pytest.mark.parametrize(
    ("model", "payload", "field"),
    [
        (
            IAMUserCreate,
            {"name": "alice", "create_key": False, "groups": [], "policies": [], "inline_policies": []},
            "groups",
        ),
        (
            IAMUserCreate,
            {"name": "alice", "create_key": False, "groups": [], "policies": [], "inline_policies": []},
            "policies",
        ),
        (
            IAMUserCreate,
            {"name": "alice", "create_key": False, "groups": [], "policies": [], "inline_policies": []},
            "inline_policies",
        ),
        (IAMGroupCreate, {"name": "researchers", "policies": [], "inline_policies": []}, "policies"),
        (IAMGroupCreate, {"name": "researchers", "policies": [], "inline_policies": []}, "inline_policies"),
        (IAMRoleCreate, {"name": "reader", "policies": [], "inline_policies": []}, "policies"),
        (IAMRoleCreate, {"name": "reader", "policies": [], "inline_policies": []}, "inline_policies"),
    ],
)
def test_iam_create_requires_non_null_collection_contracts(model, payload, field):
    missing = dict(payload)
    missing.pop(field)
    with pytest.raises(ValidationError):
        model.model_validate(missing)

    null_value = {**payload, field: None}
    with pytest.raises(ValidationError):
        model.model_validate(null_value)


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "alice", "groups": [], "policies": [], "inline_policies": []},
        {"name": "alice", "create_key": None, "groups": [], "policies": [], "inline_policies": []},
    ],
)
def test_iam_user_create_requires_explicit_create_key(payload):
    with pytest.raises(ValidationError) as caught:
        IAMUserCreate.model_validate(payload)

    assert caught.value.errors()[0]["loc"] == ("create_key",)
