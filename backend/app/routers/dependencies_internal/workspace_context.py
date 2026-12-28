# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.domain_errors import S3AccountNotFoundError
from app.db import S3Account, User, UserS3Account
from app.services.access_context_contracts import EffectiveAccountLink
from app.services import effective_access_service
from app.services.s3_account_repository import S3AccountRepository
from app.services.organization_scope import native_resource_in_scope
from app.utils.http_errors import raise_http_error_from_value_error
from app.utils.request_paths import path_matches_prefix


settings = get_settings()


def browser_workspace_header(request: Optional[Request]) -> str:
    if not request:
        return ""
    return (request.headers.get("X-S3-Workspace") or "").strip().lower()


def resolve_workspace_surface(request: Optional[Request]) -> str:
    if not request:
        return "manager"
    path = str(request.url.path)
    browser_prefix = f"{settings.api_prefix}/browser"
    if path_matches_prefix(path, browser_prefix):
        if browser_workspace_header(request) == "manager-browser":
            return "manager-browser"
        return "browser"
    return "manager"


def _resolve_default_account_id(db: Session, user: User) -> int:
    links = effective_access_service.EffectiveAccessService(db).resolve_user(user).account_links
    if len(links) == 1:
        return links[0].account_id
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="S3Account id required")


def resolve_account_by_id(db: Session, account_id: int) -> S3Account:
    try:
        return S3AccountRepository(db).get(account_id)
    except S3AccountNotFoundError as exc:
        raise_http_error_from_value_error(exc)


def resolve_user_account_link(
    db: Session,
    user: User,
    account_id: Optional[int],
    allow_default: bool,
) -> tuple[S3Account, UserS3Account | EffectiveAccountLink]:
    if account_id is None or account_id <= 0:
        if not allow_default:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="S3Account id required")
        account_id = _resolve_default_account_id(db, user)
    link = effective_access_service.EffectiveAccessService(db).resolve_user(user).account_link_for(account_id)
    if not link:
        visible_account = db.scalar(select(S3Account.id).where(
            S3Account.id == account_id, native_resource_in_scope(S3Account, user.organization_id),
        ))
        if visible_account is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="S3 account not found")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this account")
    return resolve_account_by_id(db, account_id), link
