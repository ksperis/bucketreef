# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import json
import logging
from typing import Any, Literal, Optional, Protocol

from sqlalchemy import String, cast, inspect, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db_transactions import (
    rollback_on_error,
    run_replayable_db_unit,
)
from app.core.sensitive_data import sanitize_audit_metadata
from app.db import AuditLog, User
from app.models.audit import (
    AuditLogEntry,
    AuditLogListingRequest,
    AuditLogListResponse,
    AuditStatus,
)
from app.services.access_context_contracts import ManagerActor
from app.services.s3_execution_context import S3ExecutionContext
from app.services.audit_policy import should_persist_audit_action
from app.services.webhook_service import WebhookEventPublisher, WebhookQueueError

logger = logging.getLogger(__name__)

MAX_AUDIT_METADATA_LENGTH = 16384

_MANAGER_ACTIVITY_SEARCH_COLUMNS = (
    AuditLog.user_email,
    AuditLog.action,
    AuditLog.entity_type,
    AuditLog.entity_id,
    AuditLog.context_name,
)
_AUDIT_SEARCH_COLUMNS = (
    *_MANAGER_ACTIVITY_SEARCH_COLUMNS,
    AuditLog.user_role,
    AuditLog.scope,
    AuditLog.context_kind,
    AuditLog.context_id,
    AuditLog.status,
    AuditLog.message,
    cast(AuditLog.audit_metadata, String),
)
_SEARCH_COLUMNS_BY_MODE = {
    "all": _AUDIT_SEARCH_COLUMNS,
    "manager_activity": _MANAGER_ACTIVITY_SEARCH_COLUMNS,
}


class AuditAccountSource(Protocol):
    id: int
    name: str


def audit_metadata_object(value: object) -> Optional[dict[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("Persisted audit metadata must be a JSON object")
    return value


def _truncate_audit_metadata(serialized: str) -> dict[str, Any]:
    lower = 0
    upper = len(serialized)
    best: dict[str, Any] = {
        "truncated": True,
        "original_length": len(serialized),
        "preview": "",
    }
    while lower <= upper:
        preview_length = (lower + upper) // 2
        candidate = {
            "truncated": True,
            "original_length": len(serialized),
            "preview": serialized[:preview_length],
        }
        if len(json.dumps(candidate)) <= MAX_AUDIT_METADATA_LENGTH:
            best = candidate
            lower = preview_length + 1
        else:
            upper = preview_length - 1
    return best


class AuditService:
    def __init__(self, db: Session) -> None:
        self.db = db

    @staticmethod
    def _resolve_webhook_account(
        account: Optional[AuditAccountSource],
        execution_context: Optional[S3ExecutionContext],
    ) -> tuple[Optional[int], Optional[str]]:
        if account is not None:
            raw_account_id = account.id
            resolved_account_id = raw_account_id if isinstance(raw_account_id, int) and raw_account_id > 0 else None
            return resolved_account_id, account.name or None
        if execution_context is not None and execution_context.context_kind in {"account", "portal_account"}:
            raw_account_id = execution_context.id
            resolved_account_id = raw_account_id if isinstance(raw_account_id, int) and raw_account_id > 0 else None
            return resolved_account_id, execution_context.name or None
        return None, None

    @staticmethod
    def _resolve_execution_context(
        execution_context: Optional[S3ExecutionContext],
        account: Optional[AuditAccountSource],
        scope: str,
    ) -> tuple[Optional[str], Optional[str], Optional[str]]:
        if execution_context is not None:
            return (
                execution_context.context_kind,
                execution_context.context_id,
                execution_context.name or None,
            )
        if account is not None and isinstance(account.id, int) and account.id > 0:
            return (
                "portal_account" if scope == "portal" else "account",
                str(account.id),
                account.name or None,
            )
        return None, None, None

    def _ensure_clean_transaction_boundary(self) -> None:
        has_pending_changes = bool(self.db.new or self.db.deleted)
        if not has_pending_changes:
            has_pending_changes = any(
                self.db.is_modified(row, include_collections=True)
                for row in self.db.dirty
            )
        if has_pending_changes:
            raise RuntimeError(
                "Audit logging requires business database changes to be committed first"
            )

    def _persist_log(self, payload: AuditLog) -> bool:
        self._ensure_clean_transaction_boundary()

        payload_values = {
            "user_id": payload.user_id,
            "organization_id": payload.organization_id,
            "user_email": payload.user_email,
            "user_role": payload.user_role,
            "scope": payload.scope,
            "action": payload.action,
            "entity_type": payload.entity_type,
            "entity_id": payload.entity_id,
            "context_kind": payload.context_kind,
            "context_id": payload.context_id,
            "context_name": payload.context_name,
            "status": payload.status,
            "message": payload.message,
            "audit_metadata": payload.audit_metadata,
            "request_id": payload.request_id,
            "ip_address": payload.ip_address,
            "user_agent": payload.user_agent,
        }

        def persist_once(write_db: Session) -> tuple[int, Any]:
            row = AuditLog(**payload_values)
            write_db.add(row)
            write_db.flush()
            return int(row.id), row.created_at

        try:
            persisted_id, created_at = run_replayable_db_unit(self.db, persist_once)
        except SQLAlchemyError as exc:
            logger.warning(
                "Failed to persist audit log for action %s: %s",
                payload.action,
                exc,
            )
            return False
        payload.id = persisted_id
        payload.created_at = created_at
        return True

    def _publish_webhook(
        self,
        payload: AuditLog,
        *,
        account_id: Optional[int],
        account_name: Optional[str],
        commit: bool,
    ) -> None:
        try:
            boundary = rollback_on_error(self.db) if commit else self.db.begin_nested()
            with boundary:
                WebhookEventPublisher(self.db).publish_audit_event(
                    scope=payload.scope,
                    action=payload.action,
                    user_email=payload.user_email,
                    user_role=payload.user_role,
                    entity_type=payload.entity_type,
                    entity_id=payload.entity_id,
                    account_id=account_id,
                    account_name=account_name,
                    status=payload.status,
                    message=payload.message,
                    metadata=audit_metadata_object(payload.audit_metadata),
                    occurred_at=payload.created_at,
                    commit=commit,
                )
        except WebhookQueueError as exc:
            logger.warning(
                "Failed to queue webhook for audit action %s: %s",
                payload.action,
                exc,
            )

    def record_action(
        self,
        *,
        user: Optional[ManagerActor],
        scope: str,
        action: str,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        execution_context: Optional[S3ExecutionContext] = None,
        account: Optional[AuditAccountSource] = None,
        metadata: Optional[dict[str, Any]] = None,
        status: AuditStatus = "success",
        message: Optional[str] = None,
        user_email: Optional[str] = None,
        user_role: Optional[str] = None,
        request_id: Optional[str] = None,
        organization_id: int | None = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
        commit: bool = True,
    ) -> None:
        """Record an event, or stage it with a mutation when the audit is authoritative."""
        if not should_persist_audit_action(action):
            return

        resolved_account_id, resolved_account_name = self._resolve_webhook_account(
            account,
            execution_context,
        )
        context_kind, context_id, context_name = self._resolve_execution_context(
            execution_context,
            account,
            scope,
        )
        resolved_user_email = user.email if user else (user_email or "unknown")
        resolved_user_role = user.role if user else (user_role or "unknown")
        resolved_user_id = (
            user.id
            if isinstance(user, User) and inspect(user).identity is not None
            else None
        )

        payload = AuditLog(
            user_id=resolved_user_id,
            user_email=resolved_user_email,
            user_role=resolved_user_role,
            scope=scope,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            context_kind=context_kind,
            context_id=context_id,
            context_name=context_name,
            status=status,
            message=message,
            audit_metadata=self._prepare_metadata(metadata),
            request_id=request_id,
            organization_id=organization_id,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        if not commit:
            self.db.add(payload)
            self.db.flush()
        elif not self._persist_log(payload):
            return

        self._publish_webhook(
            payload,
            account_id=resolved_account_id,
            account_name=resolved_account_name,
            commit=commit,
        )

    def list_logs(
        self,
        *,
        limit: int = 200,
        scope: Optional[str] = None,
        role: Optional[str] = None,
        context_kind: Optional[str] = None,
        context_id: Optional[str] = None,
        organization_id: int | None = None,
        allocation_id: int | None = None,
        cursor: Optional[int] = None,
        search: Optional[str] = None,
        status: Optional[AuditStatus] = None,
        search_mode: Literal["all", "manager_activity"] = "all",
    ) -> list[AuditLog]:
        statement = select(AuditLog)
        if scope:
            statement = statement.where(AuditLog.scope == scope)
        if role:
            statement = statement.where(AuditLog.user_role == role)
        if context_kind is not None:
            statement = statement.where(AuditLog.context_kind == context_kind)
        if context_id is not None:
            statement = statement.where(AuditLog.context_id == context_id)
        if organization_id is not None:
            statement = statement.where(AuditLog.organization_id == organization_id)
        if allocation_id is not None:
            statement = statement.where(AuditLog.audit_metadata["allocation_id"].as_integer() == allocation_id)
        if cursor:
            statement = statement.where(AuditLog.id < cursor)
        if status:
            statement = statement.where(AuditLog.status == status)
        if search:
            trimmed = search.strip()
            if trimmed:
                pattern = f"%{trimmed}%"
                search_columns = _SEARCH_COLUMNS_BY_MODE[search_mode]
                statement = statement.where(
                    or_(*(column.ilike(pattern) for column in search_columns))
                )
        sliced_limit = min(max(limit, 1), 500)
        return self.db.scalars(
            statement.order_by(AuditLog.id.desc()).limit(sliced_limit)
        ).all()

    def list_admin_logs_page(self, request: AuditLogListingRequest) -> AuditLogListResponse:
        logs = self.list_logs(
            limit=request.limit,
            scope=request.scope,
            role=request.role,
            context_kind=request.context_kind,
            context_id=request.context_id,
            organization_id=request.organization_id,
            allocation_id=request.allocation_id,
            cursor=request.cursor,
            search=request.search,
        )
        entries = [AuditLogEntry(**self.serialize_log(item)) for item in logs]
        next_cursor = entries[-1].id if entries and len(entries) == request.limit else None
        return AuditLogListResponse(logs=entries, next_cursor=next_cursor)

    def serialize_log(self, log: AuditLog) -> dict[str, Any]:
        return {
            "id": log.id,
            "created_at": log.created_at,
            "user_email": log.user_email,
            "user_role": log.user_role,
            "scope": log.scope,
            "action": log.action,
            "entity_type": log.entity_type,
            "entity_id": log.entity_id,
            "context_kind": log.context_kind,
            "context_id": log.context_id,
            "context_name": log.context_name,
            "status": log.status,
            "message": log.message,
            "metadata": audit_metadata_object(log.audit_metadata),
        }

    def _prepare_metadata(
        self,
        metadata: Optional[dict[str, Any]],
    ) -> Optional[dict[str, Any]]:
        if not metadata:
            return None
        sanitized_metadata = sanitize_audit_metadata(metadata)
        try:
            serialized = json.dumps(sanitized_metadata, default=self._fallback_encoder)
        except (TypeError, ValueError):
            serialized = json.dumps({"raw": sanitize_audit_metadata(str(metadata))})
        if len(serialized) > MAX_AUDIT_METADATA_LENGTH:
            return _truncate_audit_metadata(serialized)
        value = json.loads(serialized)
        if not isinstance(value, dict):
            raise ValueError("Audit metadata must be a JSON object")
        return value

    @staticmethod
    def _fallback_encoder(value: Any) -> str:
        return str(value)
