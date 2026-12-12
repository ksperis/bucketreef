# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Shared API contract for independent workspace account grants."""

from __future__ import annotations

from typing import Optional

from pydantic import model_validator

from app.core.domain_enums import AccountBrowserMode, S3UserBrowserMode
from app.models.base import ApiModel
from app.utils.account_roles import ManagerAccountRoleValue, PortalAccountRoleValue


class AccountRoleGrant(ApiModel):
    manager_role: Optional[ManagerAccountRoleValue]
    portal_role: Optional[PortalAccountRoleValue]
    allow_manager_browser_data_access: bool

    @model_validator(mode="after")
    def _validate_manager_browser_access(self) -> "AccountRoleGrant":
        if self.allow_manager_browser_data_access and self.manager_role is None:
            raise ValueError("Manager Browser data access requires a Manager role")
        return self


class AccountAccessGrant(AccountRoleGrant):
    browser_mode: AccountBrowserMode | None = None

    @model_validator(mode="after")
    def _validate_workspace_access(self) -> "AccountAccessGrant":
        if self.manager_role is None and self.portal_role is None and self.browser_mode is None:
            raise ValueError("At least one account workspace grant is required")
        return self


class ConnectionAccessGrant(ApiModel):
    manager_access: bool
    browser_access: bool


class S3UserAccessGrant(ApiModel):
    allow_manager_browser_data_access: bool
    manager_access: bool
    browser_mode: S3UserBrowserMode | None = None

    @model_validator(mode="after")
    def _validate_workspace_access(self) -> "S3UserAccessGrant":
        if not self.manager_access and self.browser_mode is None:
            raise ValueError("At least one RGW User workspace grant is required")
        if self.allow_manager_browser_data_access and not self.manager_access:
            raise ValueError("Manager Browser data access requires Manager access")
        return self
