# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Callable, Generic, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.domain_errors import (
    ManagerIAMCredentialsMissingError,
    ManagerIAMManagedUserConflictError,
    ManagerIAMUserNotFoundError,
    ResourceConflictError,
)
from app.db import AccountIAMUser, PortalExternalAccessCredential, PortalIAMRevocation, User
from app.models.iam import (
    AccessKey,
    IAMGroup,
    IAMGroupCreate,
    IAMRole,
    IAMRoleCreate,
    IAMUser,
    IAMUserCreate,
    IAMUserUpdate,
    IAMUserWithKey,
)
from app.models.policy import InlinePolicy, Policy
from app.services.access_key_metadata_service import AccessKeyMetadataService
from app.services.managed_private_access_query_service import (
    ManagedPrivateAccessQueryService,
    owner_label,
)
from app.services.managed_private_access_sources import iam_source_reference
from app.services.managed_resource_naming import PORTAL_MANAGED_IAM_GROUP_NAMES
from app.services.resource_name_validation import validate_inline_policy_requests
from app.services.rgw_iam import RGWIAMError, RGWIAMService, get_iam_service_for_execution_context
from app.services.s3_execution_context import S3ExecutionContext
from app.utils.s3_errors import matches_s3_error


_IAMIdentity = TypeVar("_IAMIdentity", IAMUser, IAMGroup)


@dataclass(frozen=True)
class IAMIdentityUpdateResult(Generic[_IAMIdentity]):
    identity: _IAMIdentity
    previous_name: str | None
    name_updated: bool
    path_updated: bool
    path_unconfirmed: bool = False
    name_unconfirmed: bool = False

    @property
    def audit_metadata(self) -> dict[str, str | bool | None]:
        return {
            "previous_name": self.previous_name,
            "name_updated": self.name_updated,
            "path_updated": self.path_updated,
        }

    def require_confirmed(self) -> None:
        if self.name_unconfirmed or self.path_unconfirmed:
            fields = [field for field, unconfirmed in (
                ("name", self.name_unconfirmed), ("path", self.path_unconfirmed),
            ) if unconfirmed]
            raise RGWIAMError(f"IAM identity update could not be confirmed: {', '.join(fields)}")


_IAMEntity = TypeVar("_IAMEntity")


@dataclass(frozen=True)
class ManagedIAMPrincipal:
    source: str
    connection_id: int | None = None
    owner: str | None = None
    key_owners: dict[str, str | None] = field(default_factory=dict)


def managed_iam_principals(
    db: Session, context: S3ExecutionContext, usernames: set[str],
) -> dict[str, ManagedIAMPrincipal]:
    """Resolve protection and display ownership for a set of IAM principals."""
    source = iam_source_reference(context)
    if source is None or not usernames:
        return {}
    source_kind, source_id = source
    private_source = "private_access" if source_kind == "account" else "private_connection"
    managed = {
        username: ManagedIAMPrincipal(private_source, row.s3_connection_id, owner_label(row))
        for username, row in ManagedPrivateAccessQueryService(db).managed_iam_users(
            source_kind, source_id, usernames,
        ).items()
    }
    portal_names = usernames - managed.keys()
    if source_kind != "account" or not portal_names:
        return managed

    # Project only ownership fields. A Portal principal remains protected even
    # when its UI owner has been deleted or remote revocation is still pending.
    local = db.execute(
        select(AccountIAMUser.iam_username, AccountIAMUser.active_access_key, User.full_name, User.email)
        .outerjoin(User, User.id == AccountIAMUser.user_id)
        .where(AccountIAMUser.account_id == source_id, AccountIAMUser.iam_username.in_(portal_names))
        .order_by(AccountIAMUser.id)
    )
    for username, key_id, full_name, email in local:
        owner = full_name or email
        principal = managed.setdefault(username, ManagedIAMPrincipal("portal", owner=owner))
        if key_id is not None:
            principal.key_owners.setdefault(key_id, owner)

    external = db.execute(
        select(PortalExternalAccessCredential.iam_username, PortalExternalAccessCredential.access_key_id,
               PortalExternalAccessCredential.external_email)
        .where(
            PortalExternalAccessCredential.account_id == source_id,
            PortalExternalAccessCredential.iam_username.in_(portal_names),
            PortalExternalAccessCredential.revoked_at.is_(None),
        )
        .order_by(PortalExternalAccessCredential.id)
    )
    for username, key_id, email in external:
        principal = managed.setdefault(username, ManagedIAMPrincipal("portal", owner=email))
        principal.key_owners.setdefault(key_id, email)

    remaining = portal_names - managed.keys()
    if remaining:
        revocations = db.execute(
            select(PortalIAMRevocation.iam_username, User.full_name, User.email)
            .outerjoin(User, User.id == PortalIAMRevocation.user_id)
            .where(PortalIAMRevocation.account_id == source_id, PortalIAMRevocation.iam_username.in_(remaining))
            .order_by(PortalIAMRevocation.id)
        )
        for username, full_name, email in revocations:
            managed.setdefault(username, ManagedIAMPrincipal("portal", owner=full_name or email))
    return managed


def managed_iam_principal(
    db: Session, context: S3ExecutionContext, username: str,
) -> ManagedIAMPrincipal | None:
    return managed_iam_principals(db, context, {username}).get(username)


def annotate_managed_user(item: IAMUser, managed: ManagedIAMPrincipal | None) -> IAMUser:
    if managed is not None:
        item.is_bucketreef_managed = True
        item.management_source = managed.source
        item.management_owner = managed.owner
        if managed.source in {"private_access", "private_connection"}:
            item.is_private_access_managed = True
            item.managed_connection_id = managed.connection_id
    return item


def ensure_unmanaged_iam_user(
    db: Session, context: S3ExecutionContext, user_name: str, *, allow_personal_access: bool = False,
) -> None:
    managed = managed_iam_principal(db, context, user_name)
    if managed is None or (allow_personal_access and managed.source == "private_access"):
        return
    raise ManagerIAMManagedUserConflictError(
        "This IAM user is protected by its BucketReef management workflow"
    )


def build_iam_service_for_context(context: S3ExecutionContext) -> RGWIAMService:
    service = get_iam_service_for_execution_context(context)
    if service is None:
        raise ManagerIAMCredentialsMissingError("Execution context credentials are missing")
    return service


def load_iam_user_details(service: RGWIAMService, user: IAMUser) -> IAMUser:
    user.groups = [group.name for group in service.list_groups_for_user(user.name)]
    user.policies = [policy.arn for policy in service.list_user_policies(user.name) if policy.arn]
    inline = service.list_user_inline_policies(user.name)
    user.inline_policies = inline or None
    user.has_keys = bool(service.list_access_keys(user.name))
    return user


def update_iam_access_key_status(
    service: RGWIAMService, user_name: str, access_key_id: str, status: str,
) -> AccessKey:
    service.update_access_key_status(user_name, access_key_id, status)
    updated = next(
        (key for key in service.list_access_keys(user_name) if key.access_key_id == access_key_id),
        None,
    )
    if updated is None or updated.status != status:
        raise RGWIAMError("IAM access key status update could not be confirmed")
    return updated


def delete_iam_access_key(service: RGWIAMService, user_name: str, access_key_id: str) -> None:
    service.delete_access_key(user_name, access_key_id)
    try:
        remaining = service.list_access_keys(user_name)
    except RGWIAMError as exc:
        # ListAccessKeys returns NoSuchEntity when the user has already disappeared.
        if matches_s3_error(exc, codes={"NoSuchEntity"}):
            return
        raise
    if any(key.access_key_id == access_key_id for key in remaining):
        raise RGWIAMError("IAM access key deletion could not be confirmed")


def delete_iam_user(service: RGWIAMService, user_name: str) -> None:
    service.delete_user(user_name)
    if service.get_user(user_name) is not None:
        raise RGWIAMError("IAM user deletion could not be confirmed")


def update_iam_identity(
    existing: _IAMIdentity,
    *,
    identity_name: str,
    requested_name: str | None,
    requested_path: str | None,
    update: Callable[..., None],
    reload: Callable[[str], _IAMIdentity | None],
) -> IAMIdentityUpdateResult[_IAMIdentity]:
    if existing.name != identity_name:
        raise RGWIAMError("IAM identity lookup returned an unexpected name")
    new_name = requested_name if requested_name != identity_name else None
    new_path = requested_path if requested_path != existing.path else None
    if new_name is None and new_path is None:
        return IAMIdentityUpdateResult(existing, None, False, False)

    update(identity_name, new_name=new_name, new_path=new_path)
    effective_name = new_name or identity_name
    updated = reload(effective_name)
    if updated is None and new_name is not None:
        # A provider may apply the path change but ignore the rename.
        effective_name = identity_name
        updated = reload(effective_name)
    if updated is None or updated.name != effective_name:
        raise RGWIAMError("Updated IAM identity could not be reloaded")
    if isinstance(existing, IAMUser) and existing.user_id is not None:
        if not isinstance(updated, IAMUser) or updated.user_id != existing.user_id:
            raise RGWIAMError("Updated IAM user does not match the original identity")

    name_updated = new_name is not None and updated.name == new_name
    path_updated = new_path is not None and updated.path == new_path
    return IAMIdentityUpdateResult(
        identity=updated,
        previous_name=identity_name if name_updated else None,
        name_updated=name_updated,
        path_updated=path_updated,
        path_unconfirmed=new_path is not None and not path_updated,
        name_unconfirmed=new_name is not None and not name_updated,
    )


def update_iam_user(
    db: Session,
    context: S3ExecutionContext,
    service: RGWIAMService,
    user_name: str,
    payload: IAMUserUpdate,
) -> IAMIdentityUpdateResult[IAMUser]:
    ensure_unmanaged_iam_user(db, context, user_name)
    existing = service.get_user(user_name)
    if existing is None:
        raise ManagerIAMUserNotFoundError("User not found")

    if payload.name is not None and payload.name != user_name:
        ensure_unmanaged_iam_user(db, context, payload.name)
    result = update_iam_identity(
        existing, identity_name=user_name, requested_name=payload.name,
        requested_path=payload.path, update=service.update_user, reload=service.get_user,
    )
    if result.name_updated and context.id is not None:
        AccessKeyMetadataService(db).rename_iam_principal_metadata(
            context.id,
            user_name,
            result.identity.name,
        )
    return result


def validate_iam_user_create(
    payload: IAMUserCreate,
    context: S3ExecutionContext,
) -> None:
    if any(group in PORTAL_MANAGED_IAM_GROUP_NAMES for group in payload.groups):
        raise ResourceConflictError(
            "Portal-managed IAM groups cannot be assigned through generic IAM user creation"
        )
    validate_inline_policy_requests(payload.inline_policies, "user", context)


def create_iam_user(
    service: RGWIAMService,
    payload: IAMUserCreate,
) -> IAMUserWithKey:
    created_user, created_key = service.create_user(
        payload.name,
        create_key=payload.create_key,
    )
    with _iam_creation_rollback("IAM user", payload.name, service.delete_user) as undo:
        if created_key is not None:
            undo.append(partial(service.delete_access_key, payload.name, created_key.access_key_id))
        for group_name in payload.groups:
            service.add_user_to_group(group_name, payload.name)
            undo.append(partial(service.remove_user_from_group, group_name, payload.name))
        _configure_iam_policies(
            undo,
            entity_name=payload.name,
            policies=payload.policies,
            inline_policies=payload.inline_policies,
            attach_policy_fn=service.attach_user_policy,
            put_inline_policy_fn=service.put_user_inline_policy,
            detach_policy_fn=service.detach_user_policy,
            delete_inline_policy_fn=service.delete_user_inline_policy,
        )
    return IAMUserWithKey(**created_user.model_dump(), access_key=created_key)


@contextmanager
def _iam_creation_rollback(
    entity_label: str,
    entity_name: str,
    delete_entity_fn: Callable[[str], None],
) -> Iterator[list[Callable[[], None]]]:
    """Compensate confirmed IAM creation steps in reverse order on provider failure."""
    undo: list[Callable[[], None]] = [partial(delete_entity_fn, entity_name)]
    try:
        yield undo
    except RGWIAMError as exc:
        failures: list[str] = []
        for rollback_fn in reversed(undo):
            try:
                rollback_fn()
            except RGWIAMError as rollback_exc:
                failures.append(str(rollback_exc))
        if failures:
            raise RGWIAMError(
                f"{exc}; Unable to fully roll back created {entity_label} {entity_name}: "
                + "; ".join(failures)
            ) from exc
        raise


def _configure_iam_policies(
    undo: list[Callable[[], None]],
    *,
    entity_name: str,
    policies: list[str],
    inline_policies: list[InlinePolicy],
    attach_policy_fn: Callable[[str, str], None],
    put_inline_policy_fn: Callable[[str, str, dict[str, Any]], None],
    detach_policy_fn: Callable[[str, str], None],
    delete_inline_policy_fn: Callable[[str, str], None],
) -> None:
    for policy_arn in policies:
        attach_policy_fn(entity_name, policy_arn)
        undo.append(partial(detach_policy_fn, entity_name, policy_arn))
    for inline in inline_policies:
        put_inline_policy_fn(entity_name, inline.name, inline.document)
        undo.append(partial(delete_inline_policy_fn, entity_name, inline.name))


def _configure_created_iam_identity(
    result: _IAMEntity,
    *,
    entity_label: str,
    entity_name: str,
    policies: list[str],
    inline_policies: list[InlinePolicy],
    attach_policy_fn: Callable[[str, str], None],
    put_inline_policy_fn: Callable[[str, str, dict[str, Any]], None],
    detach_policy_fn: Callable[[str, str], None],
    delete_inline_policy_fn: Callable[[str, str], None],
    delete_entity_fn: Callable[[str], None],
) -> _IAMEntity:
    with _iam_creation_rollback(entity_label, entity_name, delete_entity_fn) as undo:
        _configure_iam_policies(
            undo,
            entity_name=entity_name,
            policies=policies,
            inline_policies=inline_policies,
            attach_policy_fn=attach_policy_fn,
            put_inline_policy_fn=put_inline_policy_fn,
            detach_policy_fn=detach_policy_fn,
            delete_inline_policy_fn=delete_inline_policy_fn,
        )
    return result


def create_iam_group(
    service: RGWIAMService,
    payload: IAMGroupCreate,
) -> IAMGroup:
    return _configure_created_iam_identity(
        service.create_group(payload.name),
        entity_label="IAM group",
        entity_name=payload.name,
        policies=payload.policies,
        inline_policies=payload.inline_policies,
        attach_policy_fn=service.attach_group_policy,
        put_inline_policy_fn=service.put_group_inline_policy,
        detach_policy_fn=service.detach_group_policy,
        delete_inline_policy_fn=service.delete_group_inline_policy,
        delete_entity_fn=service.delete_group,
    )


def create_iam_role(
    service: RGWIAMService,
    payload: IAMRoleCreate,
) -> IAMRole:
    return _configure_created_iam_identity(
        service.create_role(
            payload.name,
            payload.assume_role_policy_document,
            path=payload.path,
            max_session_duration=payload.max_session_duration,
            tags=payload.tags,
        ),
        entity_label="IAM role",
        entity_name=payload.name,
        policies=payload.policies,
        inline_policies=payload.inline_policies,
        attach_policy_fn=service.attach_role_policy,
        put_inline_policy_fn=service.put_role_inline_policy,
        detach_policy_fn=service.detach_role_policy,
        delete_inline_policy_fn=service.delete_role_inline_policy,
        delete_entity_fn=service.delete_role,
    )


def load_inline_policies(
    entity_name: str,
    *,
    list_names_fn: Callable[[str], list[str]],
    get_policy_fn: Callable[[str, str], dict[str, Any] | None],
) -> list[InlinePolicy]:
    names = list_names_fn(entity_name)
    policies: list[InlinePolicy] = []
    for name in names:
        document = get_policy_fn(entity_name, name) or {}
        policies.append(InlinePolicy(name=name, document=document))
    return policies


def save_inline_policy(
    entity_name: str,
    *,
    policy_name: str,
    document: dict[str, Any],
    put_policy_fn: Callable[[str, str, dict[str, Any]], None],
    get_policy_fn: Callable[[str, str], dict[str, Any] | None],
) -> InlinePolicy:
    put_policy_fn(entity_name, policy_name, document)
    saved = get_policy_fn(entity_name, policy_name) or document
    return InlinePolicy(name=policy_name, document=saved)


def resolve_attached_policy(
    payload: Policy,
    *,
    get_policy_fn: Callable[[str], Policy | None],
) -> Policy:
    fetched = get_policy_fn(payload.arn)
    if fetched:
        return fetched
    return Policy(
        name=payload.name,
        arn=payload.arn,
        path=payload.path,
        default_version_id=payload.default_version_id,
    )


def attach_iam_policy(
    entity_name: str,
    payload: Policy,
    *,
    attach_policy_fn: Callable[[str, str], None],
    get_policy_fn: Callable[[str], Policy | None],
) -> Policy:
    attach_policy_fn(entity_name, payload.arn)
    return resolve_attached_policy(payload, get_policy_fn=get_policy_fn)
