# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.core.domain_errors import S3AccessKeyNotFoundError, S3UserNotFoundError
from app.models.s3_user import S3UserAccessKey, S3UserGeneratedKey
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.rgw_user_key_parser import RgwUserKeyParser
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.utils.rgw_payloads import require_rgw_user_identity


class S3UserAccessKeyService:
    """Manage remote RGW access keys for an S3 user execution context."""

    @staticmethod
    def _identity(context: S3ExecutionContext) -> tuple[str, str, str]:
        uid = context.rgw_user_uid
        interface_access_key = context.access_key
        if not uid or not interface_access_key:
            raise ValueError("S3 user execution context is missing its RGW identity")
        return uid, context.rgw_tenant or "", interface_access_key

    @staticmethod
    def _mutable_access_key(
        access_key: str,
        *,
        interface_access_key: str,
        action: str,
    ) -> str:
        normalized = (access_key or "").strip()
        if not normalized:
            raise ValueError("access_key is required")
        if normalized == interface_access_key:
            raise ValueError(f"Cannot {action} the interface access key; rotate it instead")
        return normalized

    def list_keys(
        self,
        context: S3ExecutionContext,
        admin: RGWAdminClient,
    ) -> list[S3UserAccessKey]:
        uid, tenant, interface_access_key = self._identity(context)
        try:
            user_info = admin.get_user(
                uid,
                tenant=tenant or None,
                allow_not_found=True,
            )
        except RGWAdminError as exc:
            raise ValueError(f"Unable to list keys: {exc}") from exc
        if not user_info or user_info.get("not_found"):
            raise S3UserNotFoundError("RGW user not found")
        require_rgw_user_identity(user_info, uid, tenant)
        return self._parse_keys(admin, user_info, interface_access_key)

    @staticmethod
    def _parse_keys(
        admin: RGWAdminClient,
        remote: dict[str, Any],
        interface_access_key: str,
    ) -> list[S3UserAccessKey]:
        return RgwUserKeyParser.to_access_keys(
            admin.extract_keys(remote),
            ui_managed_access_key=interface_access_key,
        )

    def create_key(
        self,
        context: S3ExecutionContext,
        admin: RGWAdminClient,
    ) -> S3UserGeneratedKey:
        try:
            uid, tenant, before_payload = S3UserRgwContextService.verified_user(context, admin)
        except RGWAdminError as exc:
            raise ValueError(f"Unable to verify RGW user before key creation: {exc}") from exc
        existing_access_keys = RgwUserKeyParser.access_key_ids(admin.extract_keys(before_payload))
        try:
            response = admin.create_access_key(
                uid,
                tenant=tenant or None,
            )
        except RGWAdminError as exc:
            raise ValueError(f"Unable to create access key: {exc}") from exc
        if isinstance(response, dict) and response.get("not_found"):
            raise S3UserNotFoundError("RGW user not found")
        key = RgwUserKeyParser.to_generated_key(
            admin.extract_keys(response),
            existing_access_keys=existing_access_keys,
        )
        return key

    def set_key_status(
        self,
        context: S3ExecutionContext,
        admin: RGWAdminClient,
        access_key: str,
        active: bool,
    ) -> S3UserAccessKey:
        _, _, interface_access_key = self._identity(context)
        normalized = self._mutable_access_key(
            access_key,
            interface_access_key=interface_access_key,
            action="disable",
        )
        S3UserRgwContextService.verified_user(context, admin)
        return self._update_verified_key_status(context, admin, normalized, active)

    def ensure_key_inactive(
        self,
        context: S3ExecutionContext,
        admin: RGWAdminClient,
        access_key: str,
        *,
        before_update: Callable[[], None],
    ) -> S3UserAccessKey | None:
        """Disable an existing key after verifying the user, or report its absence."""
        _, _, interface_access_key = self._identity(context)
        normalized = self._mutable_access_key(
            access_key,
            interface_access_key=interface_access_key,
            action="disable",
        )
        _, _, remote = S3UserRgwContextService.verified_user(context, admin)
        key = self._find_key(admin, remote, normalized, interface_access_key)
        if key is None or not key.is_active:
            return key
        before_update()
        return self._update_verified_key_status(context, admin, normalized, False)

    @classmethod
    def _find_key(
        cls,
        admin: RGWAdminClient,
        remote: dict[str, Any],
        access_key: str,
        interface_access_key: str,
    ) -> S3UserAccessKey | None:
        return next(
            (
                key
                for key in cls._parse_keys(admin, remote, interface_access_key)
                if key.access_key_id == access_key
            ),
            None,
        )

    def _update_verified_key_status(
        self,
        context: S3ExecutionContext,
        admin: RGWAdminClient,
        access_key: str,
        active: bool,
    ) -> S3UserAccessKey:
        uid, tenant, interface_access_key = self._identity(context)
        try:
            admin.set_access_key_status(
                uid,
                access_key,
                active,
                tenant=tenant or None,
            )
        except RGWAdminError as exc:
            if exc.status_code == 404:
                raise S3AccessKeyNotFoundError("Access key not found") from exc
            raise ValueError(f"Unable to update access key status: {exc}") from exc
        _, _, remote = S3UserRgwContextService.verified_user(context, admin)
        key = self._find_key(admin, remote, access_key, interface_access_key)
        if key is None:
            raise S3AccessKeyNotFoundError("Access key not found after status update")
        return key

    def delete_key(
        self,
        context: S3ExecutionContext,
        admin: RGWAdminClient,
        access_key: str,
        *,
        missing_ok: bool = False,
    ) -> None:
        uid, tenant, interface_access_key = self._identity(context)
        normalized = self._mutable_access_key(
            access_key,
            interface_access_key=interface_access_key,
            action="delete",
        )
        _, _, remote = S3UserRgwContextService.verified_user(context, admin)
        if missing_ok and normalized not in RgwUserKeyParser.access_key_ids(admin.extract_keys(remote)):
            return
        try:
            admin.delete_access_key(
                uid,
                normalized,
                tenant=tenant or None,
            )
        except RGWAdminError as exc:
            raise ValueError(f"Unable to delete access key: {exc}") from exc
