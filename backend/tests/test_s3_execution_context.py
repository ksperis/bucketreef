# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from types import SimpleNamespace

from app.db import S3Account
from app.services.access_context_contracts import AccountCapabilities
from app.services.s3_execution_context import (
    ResolvedS3BucketTarget,
    S3ExecutionContext,
    build_ceph_admin_s3_context,
)


def test_account_context_selects_root_credentials_only_explicitly() -> None:
    account = S3Account(
        id=42,
        name="account-a",
        rgw_account_id="RGWACCOUNT",
        rgw_user_uid="root-user",
        rgw_tenant="tenant",
        rgw_access_key="ROOT-AK",
        rgw_secret_key="ROOT-SK",
        storage_endpoint_id=3,
    )
    capabilities = AccountCapabilities(can_manage_iam=True)

    root = S3ExecutionContext.from_account_root_credentials(
        account, manager_capabilities=capabilities,
    )
    metadata = S3ExecutionContext.from_account(account)
    personal = S3ExecutionContext.from_account(
        account, context_kind="portal_account", access_key="PERSONAL-AK", secret_key="PERSONAL-SK",
    )

    assert root.effective_rgw_credentials() == ("ROOT-AK", "ROOT-SK")
    assert root.manager_capabilities is capabilities
    assert root.context_kind == "account"
    assert root.source_account is account
    assert root.storage_endpoint_id == 3
    assert metadata.effective_rgw_credentials() == (None, None)
    assert personal.context_kind == "portal_account"
    assert personal.effective_rgw_credentials() == ("PERSONAL-AK", "PERSONAL-SK")


def test_account_root_context_preserves_missing_credentials() -> None:
    account = S3Account(id=42, name="account-a", rgw_access_key="ROOT-AK")

    context = S3ExecutionContext.from_account_root_credentials(account)

    assert context.effective_rgw_credentials() == ("ROOT-AK", None)


def test_resolved_bucket_target_from_context_preserves_execution_identity() -> None:
    context = S3ExecutionContext(
        context_id="conn-9",
        context_kind="connection",
        name="connection-a",
        access_key="AKIA-CONNECTION",
        secret_key="SECRET-CONNECTION",
    )

    target = ResolvedS3BucketTarget.from_context(context, "bucket-a")

    assert target.context is context
    assert target.bucket_name == "bucket-a"
    assert target.request_bucket_name is None
    assert target.context_id == "conn-9"
    assert target.context_name == "connection-a"


def test_resolved_bucket_target_from_ceph_admin_qualifies_tenant_bucket() -> None:
    endpoint = SimpleNamespace(id=7, name="Ceph RGW")
    source = SimpleNamespace(
        endpoint=endpoint,
        access_key="AKIA-ADMIN",
        secret_key="SECRET-ADMIN",
    )

    target = ResolvedS3BucketTarget.from_ceph_admin(
        source,
        tenant="tenant_a",
        bucket_name="bucket-a",
    )

    assert target.bucket_name == "bucket-a"
    assert target.request_bucket_name == "tenant_a:bucket-a"
    assert target.context_id == "ceph-admin-7"
    assert target.context_name == "Ceph RGW"
    assert target.context.storage_endpoint is endpoint
    assert target.context.effective_rgw_credentials() == ("AKIA-ADMIN", "SECRET-ADMIN")


def test_build_ceph_admin_s3_context_preserves_endpoint_identity_and_credentials() -> None:
    endpoint = SimpleNamespace(id=7)
    source = SimpleNamespace(
        endpoint=endpoint,
        access_key="AKIA-ADMIN",
        secret_key="SECRET-ADMIN",
    )

    context = build_ceph_admin_s3_context(source)

    assert context.context_id == "ceph-admin-7"
    assert context.context_kind == "ceph_admin"
    assert context.storage_endpoint is endpoint
    assert context.storage_endpoint_id == 7
    assert context.ceph_admin_endpoint_id == 7
    assert context.effective_rgw_credentials() == ("AKIA-ADMIN", "SECRET-ADMIN")


def test_connection_metadata_context_reuses_endpoint_projection_without_credentials() -> None:
    endpoint = SimpleNamespace(
        id=3,
        name="S3 Endpoint",
        provider="ceph",
        endpoint_url="https://s3.example.test",
        region="us-east-1",
        force_path_style=True,
        verify_tls=True,
    )
    connection = SimpleNamespace(
        id=9,
        name="connection-a",
        access_key_id="AKIA-CONNECTION",
        secret_access_key="SECRET-CONNECTION",
        session_token="SESSION-CONNECTION",
        rgw_account_id="RGWACCOUNT",
        rgw_user_uid="tenant$user",
        rgw_tenant="tenant",
        storage_endpoint_id=3,
        storage_endpoint=endpoint,
        custom_endpoint_url=None,
        custom_region=None,
        custom_force_path_style=None,
        custom_verify_tls=None,
        custom_provider=None,
    )

    context = S3ExecutionContext.from_connection(connection, metadata_only=True)

    assert context.context_id == "conn-9"
    assert context.name == "connection-a"
    assert context.effective_rgw_credentials() == (None, None)
    assert context.session_token() is None
    assert context.session_endpoint == "https://s3.example.test"
    assert context.session_region == "us-east-1"
    assert context.session_force_path_style is True
    assert context.session_verify_tls is True
    assert context.s3_connection_id == 9
    assert context.rgw_account_id is None
    assert context.rgw_user_uid is None
    assert context.rgw_tenant is None
    assert context.source_connection is None


def test_s3_user_metadata_context_omits_identity_and_credentials() -> None:
    endpoint = SimpleNamespace(id=4)
    user = SimpleNamespace(
        id=11,
        name="s3-user-a",
        rgw_access_key="AKIA-USER",
        rgw_secret_key="SECRET-USER",
        email="user@example.test",
        rgw_user_uid="tenant$user",
        rgw_tenant="tenant",
        storage_endpoint_id=4,
        storage_endpoint=endpoint,
    )

    context = S3ExecutionContext.from_s3_user(user, metadata_only=True)

    assert context.context_id == "s3u-11"
    assert context.name == "s3-user-a"
    assert context.effective_rgw_credentials() == (None, None)
    assert context.storage_endpoint is endpoint
    assert context.storage_endpoint_id == 4
    assert context.email is None
    assert context.rgw_user_uid is None
    assert context.rgw_tenant is None
    assert context.s3_user_id is None
    assert context.source_s3_user is None
