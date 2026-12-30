# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from app.services.rgw_admin_transport import RGWAdminError, RGWAdminOperationResponse
from app.utils.quota_stats import extract_rgw_account_quota_limits
from app.utils.rgw_payloads import (
    extract_rgw_account_id,
    extract_rgw_account_name,
    rgw_qualified_uid,
)
from app.utils.rgw_account_extra_params import validate_rgw_account_extra_params


class RGWAdminAccountOperations:
    def create_account(
        self,
        account_id: Optional[str] = None,
        account_name: Optional[str] = None,
        tenant: Optional[str] = None,
        email: Optional[str] = None,
        max_users: Optional[int] = None,
        max_buckets: Optional[int] = None,
        max_roles: Optional[int] = None,
        max_groups: Optional[int] = None,
        max_access_keys: Optional[int] = None,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "name": account_name or account_id or "",
            "format": "json",
        }
        if account_id:
            params["id"] = account_id
        if tenant:
            params["tenant"] = tenant
        if email is not None:
            params["email"] = email
        if max_users is not None:
            params["max-users"] = int(max_users)
        if max_buckets is not None:
            params["max-buckets"] = int(max_buckets)
        if max_roles is not None:
            params["max-roles"] = int(max_roles)
        if max_groups is not None:
            params["max-groups"] = int(max_groups)
        if max_access_keys is not None:
            params["max-access-keys"] = int(max_access_keys)
        validate_rgw_account_extra_params(extra_params)
        self._merge_extra_params(params, extra_params)
        result = self._request(
            "POST",
            "/admin/account",
            params=params,
            data=None,
            allow_conflict=True,
            allow_not_found=True,
        )
        if result.get("not_found"):
            raise RGWAdminError("RGW account API not available or account endpoint returned 404.")
        self._mark_account_api_support(True)
        return result

    def update_account(
        self,
        account_id: str,
        *,
        account_name: Optional[str] = None,
        email: Optional[str] = None,
        max_users: Optional[int] = None,
        max_buckets: Optional[int] = None,
        max_roles: Optional[int] = None,
        max_groups: Optional[int] = None,
        max_access_keys: Optional[int] = None,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "id": account_id,
            "format": "json",
        }
        if account_name is not None:
            params["name"] = account_name
        if email is not None:
            params["email"] = email
        if max_users is not None:
            params["max-users"] = int(max_users)
        if max_buckets is not None:
            params["max-buckets"] = int(max_buckets)
        if max_roles is not None:
            params["max-roles"] = int(max_roles)
        if max_groups is not None:
            params["max-groups"] = int(max_groups)
        if max_access_keys is not None:
            params["max-access-keys"] = int(max_access_keys)
        validate_rgw_account_extra_params(extra_params)
        self._merge_extra_params(params, extra_params)
        result = self._request(
            "PUT",
            "/admin/account",
            params=params,
            data=None,
            allow_conflict=True,
            allow_not_found=True,
            allow_not_implemented=True,
        )
        if isinstance(result, dict) and result.get("not_implemented"):
            self._mark_account_api_support(False)
            return result
        self._mark_account_api_support(True)
        return result

    def delete_account(self, account_id: str) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "id": account_id,
            "format": "json",
        }
        result = self._request(
            "DELETE",
            "/admin/account",
            params=params,
            data=None,
            allow_not_found=True,
            allow_not_implemented=True,
        )
        if isinstance(result, dict) and result.get("not_implemented"):
            self._mark_account_api_support(False)
            return result
        self._mark_account_api_support(True)
        return result

    def delete_account_operation(self, account_id: str) -> RGWAdminOperationResponse:
        return self._request_operation(
            "DELETE",
            "/admin/account",
            params={"id": account_id, "format": "json"},
        )

    def set_account_quota(
        self,
        account_id: str,
        max_size_bytes: Optional[int] = None,
        max_objects: Optional[int] = None,
        quota_type: str = "account",
        enabled: bool = True,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "quota": "",
            "id": account_id,
            "quota-type": quota_type,
            "format": "json",
        }
        if max_size_bytes is not None:
            params["max-size"] = int(max_size_bytes)
        if max_objects is not None:
            params["max-objects"] = int(max_objects)
        params["enabled"] = "true" if enabled else "false"
        result = self._request(
            "PUT",
            "/admin/account",
            params=params,
            data=None,
            allow_not_found=True,
            allow_not_implemented=True,
        )
        if isinstance(result, dict) and result.get("not_implemented"):
            self._mark_account_api_support(False)
            return result
        self._mark_account_api_support(True)
        return result

    def _get_account_once(
        self,
        account_id: str,
        *,
        allow_not_found: bool = False,
        allow_not_implemented: bool = False,
        allow_forbidden: bool = False,
    ) -> Optional[Dict[str, Any]]:
        params: Dict[str, Any] = {"id": account_id, "format": "json"}
        result = self._request(
            "GET",
            "/admin/account",
            params=params,
            allow_not_found=allow_not_found,
            allow_not_implemented=allow_not_implemented,
            allow_forbidden=allow_forbidden,
        )
        if result.get("not_implemented"):
            self._mark_account_api_support(False)
            return None
        self._mark_account_api_support(True)
        if result.get("not_found") or result.get("forbidden"):
            return None
        return result

    def get_account(
        self,
        account_id: str,
        allow_not_found: bool = False,
        allow_not_implemented: bool = False,
        allow_forbidden: bool = False,
    ) -> Optional[Dict[str, Any]]:
        if not allow_not_implemented:
            return self._get_account_once(
                account_id,
                allow_not_found=allow_not_found,
                allow_forbidden=allow_forbidden,
            )
        if self.account_api_supported is False:
            return None
        if self.account_api_supported is None:
            with self._account_api_support_lock:
                if self.account_api_supported is False:
                    return None
                if self.account_api_supported is None:
                    return self._get_account_once(
                        account_id,
                        allow_not_found=allow_not_found,
                        allow_not_implemented=True,
                        allow_forbidden=allow_forbidden,
                    )
        return self._get_account_once(
            account_id,
            allow_not_found=allow_not_found,
            allow_not_implemented=True,
            allow_forbidden=allow_forbidden,
        )

    def get_account_quota(self, account_id: str) -> Tuple[Optional[int], Optional[int]]:
        payload = self.get_account(account_id, allow_not_found=True) or {}
        if payload.get("not_found"):
            return None, None
        return extract_rgw_account_quota_limits(payload)

    @staticmethod
    def _normalize_account_list_entry(
        entry: object,
    ) -> tuple[str, Optional[str], Dict[str, Any]] | None:
        account_name: Optional[str] = None
        if isinstance(entry, dict):
            account_id = extract_rgw_account_id(entry) or ""
            account_name = extract_rgw_account_name(entry)
            normalized: Dict[str, Any] = dict(entry)
        else:
            account_id = str(entry).strip()
            normalized = {}
        if not account_id:
            return None
        normalized.setdefault("account_id", account_id)
        normalized.setdefault("id", account_id)
        if account_name:
            normalized.setdefault("account_name", account_name)
        return account_id, account_name, normalized

    def _account_list_detail(
        self,
        account_id: str,
        account_name: Optional[str],
    ) -> Dict[str, Any]:
        detail = self.get_account(account_id, allow_not_found=True)
        if not detail or detail.get("not_found"):
            fallback: Dict[str, Any] = {
                "account_id": account_id,
                "id": account_id,
            }
            if account_name:
                fallback["account_name"] = account_name
            return fallback
        detail.setdefault("account_id", extract_rgw_account_id(detail) or account_id)
        detail.setdefault("account_name", extract_rgw_account_name(detail) or account_name)
        return detail

    def list_accounts(self, include_details: bool = True) -> list[Dict[str, Any]]:
        params: Dict[str, Any] = {"format": "json"}
        result = self._request("GET", "/admin/metadata/account", params=params)
        if not isinstance(result, list):
            return []
        accounts: list[Dict[str, Any]] = []
        for entry in result:
            if not entry:
                continue
            normalized = self._normalize_account_list_entry(entry)
            if normalized is None:
                continue
            account_id, account_name, fallback = normalized
            accounts.append(
                self._account_list_detail(account_id, account_name)
                if include_details
                else fallback
            )
        return accounts

    def create_user_with_account_id(
        self,
        uid: str,
        account_id: str,
        display_name: Optional[str] = None,
        account_root: bool = True,
        email: Optional[str] = None,
        generate_key: bool = True,
        extra_params: Optional[Dict[str, Any]] = None,
        tenant: Optional[str] = None,
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._validate_explicit_key_credentials(
            access_key,
            secret_key,
            generate_key=generate_key,
        )
        params: Dict[str, Any] = {
            "uid": rgw_qualified_uid(uid, tenant),
            "account-id": account_id,
            "display-name": display_name or uid,
            "generate-key": self._to_rgw_bool(bool(generate_key)),
            "format": "json",
        }
        if email is not None:
            params["email"] = email
        if account_root:
            params["account-root"] = "true"
        if tenant:
            params["tenant"] = tenant
        if access_key:
            params.update({"access-key": access_key, "secret-key": secret_key})
        self._validate_user_extra_params(extra_params)
        self._merge_extra_params(params, extra_params)
        return self._request(
            "PUT",
            "/admin/user",
            params=params,
            allow_conflict=True,
        )
