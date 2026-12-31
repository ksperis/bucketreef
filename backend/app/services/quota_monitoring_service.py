# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.db import QuotaAlertState, S3Account, S3User, StorageEndpoint
from app.core.domain_enums import StorageProvider
from app.models.app_settings import AppSettings
from app.services.allocated_storage_usage import verified_allocated_usage
from app.services.app_settings_service import load_app_settings_for_db
from app.services.data_retention_service import DataRetentionService
from app.services.quota_alert_content import QuotaAlertContent, build_quota_alert_content
from app.services.quota_alert_email_service import QuotaAlertEmailService
from app.services.quota_alert_recipients_service import (
    QuotaAlertRecipientIndex,
    QuotaAlertRecipientsService,
)
from app.services.quota_alert_state_service import (
    QUOTA_ALERT_FULL,
    QUOTA_ALERT_THRESHOLD,
    QuotaAlertStateKey,
    QuotaAlertStateService,
    QuotaAlertTransition,
)
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.rgw_endpoint_clients import get_endpoint_runtime_rgw_client
from app.services.rgw_supervision import get_supervision_rgw_client
from app.services.quota_subject import SubjectContext
from app.services.quota_usage_history_service import QuotaUsageHistoryService
from app.services.user_notifications_service import UserNotificationsService
from app.services.webhook_catalog import QUOTA_THRESHOLD_EVENT_TYPE
from app.services.webhook_service import WebhookEventPublisher, WebhookQueueError
from app.utils.rgw_payloads import extract_bucket_list, rgw_qualified_uid
from app.utils.time import utcnow
from app.utils.usage_stats import extract_usage_stats

logger = logging.getLogger(__name__)

_QuotaMonitorMode = Literal["quota_alerts", "usage_history"]


@dataclass(frozen=True)
class _QuotaUsageSnapshot:
    used_bytes: int
    used_objects: int
    bucket_count: int
    quota_size_bytes: int | None
    quota_objects: int | None
    ratio_pct: float | None
    # False when the quota read itself failed: the quota values above are
    # unknown, not confirmed absent. Alert processing must keep the last
    # reliable level instead of treating the failure as "no quota".
    quota_read_available: bool


@dataclass(frozen=True)
class _QuotaEmailRequest:
    subject: SubjectContext
    snapshot: _QuotaUsageSnapshot
    alert_level: str
    threshold_percent: int


@dataclass
class _QuotaMonitorRun:
    settings: AppSettings
    now: datetime
    mode: _QuotaMonitorMode
    summary: dict[str, Any]
    endpoint_map: dict[int, StorageEndpoint]
    usage_clients: dict[int, RGWAdminClient | None]
    runtime_clients: dict[int, RGWAdminClient | None]
    notifications: UserNotificationsService
    history: QuotaUsageHistoryService
    alert_states: QuotaAlertStateService
    recipients: QuotaAlertRecipientsService
    email: QuotaAlertEmailService
    states: dict[QuotaAlertStateKey, QuotaAlertState]
    recipient_index: QuotaAlertRecipientIndex
    mailer: Any | None


class QuotaMonitoringService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def run_quota_alerts(self) -> dict[str, Any]:
        return self._run_monitor(mode="quota_alerts")

    def collect_usage_history(self) -> dict[str, Any]:
        return self._run_monitor(mode="usage_history")

    def _run_monitor(
        self,
        *,
        mode: _QuotaMonitorMode,
    ) -> dict[str, Any]:
        settings = load_app_settings_for_db(self.db)
        now = utcnow()
        enabled = (
            settings.general.quota_alerts_enabled
            if mode == "quota_alerts"
            else settings.general.usage_history_enabled
        )
        summary = self._new_summary(now=now)
        if not enabled:
            summary.update(
                status="skipped",
                reason=(
                    "Both quota alerts and usage history collection are "
                    "disabled for this run."
                ),
            )
            return self._finish_run(summary)

        run = self._prepare_run(
            settings=settings,
            now=now,
            mode=mode,
            summary=summary,
        )
        subjects = self._load_subjects(endpoint_map=run.endpoint_map)
        summary["subjects_total"] = len(subjects)
        # Client construction consumes endpoint ORM state but performs no
        # remote I/O. Build all clients while the read snapshot is active,
        # then close it before collecting from RGW.
        for endpoint in run.endpoint_map.values():
            run.usage_clients[int(endpoint.id)] = self._resolve_usage_client(
                endpoint,
                run.usage_clients,
            )
            run.runtime_clients[int(endpoint.id)] = self._resolve_runtime_client(
                endpoint,
                run.runtime_clients,
            )
        self.db.rollback()

        collected: list[tuple[SubjectContext, _QuotaUsageSnapshot]] = []
        for subject in subjects:
            snapshot = self._collect_subject_snapshot(subject, run)
            if snapshot is not None:
                collected.append((subject, snapshot))

        summary_before_persistence = deepcopy(run.summary)
        email_requests = run_replayable_db_unit(
            self.db,
            lambda write_db: self._persist_collected(
                write_db,
                collected,
                run,
                summary_before_persistence=summary_before_persistence,
            ),
        )
        for request in email_requests:
            self._send_alert_email(
                request.subject,
                request.snapshot,
                request.alert_level,
                request.threshold_percent,
                run,
            )
        return self._finish_run(summary)

    @staticmethod
    def _new_summary(
        *,
        now: datetime,
    ) -> dict[str, Any]:
        return {
            "started_at": now.isoformat(),
            "subjects_total": 0,
            "subjects_processed": 0,
            "history_hourly_upserts": 0,
            "history_daily_upserts": 0,
            "alerts_triggered": 0,
            "alerts_sent": 0,
            "notifications_created": 0,
            "email_errors": 0,
            "errors": [],
            "warnings": [],
            "status": None,
            "reason": None,
        }

    def _prepare_run(
        self,
        *,
        settings: AppSettings,
        now: datetime,
        mode: _QuotaMonitorMode,
        summary: dict[str, Any],
    ) -> _QuotaMonitorRun:
        quota_alerts_enabled = mode == "quota_alerts"
        endpoint_map = {
            endpoint.id: endpoint
            for endpoint in self.db.scalars(select(StorageEndpoint)).all()
        }
        alert_states = QuotaAlertStateService(self.db)
        recipients = QuotaAlertRecipientsService(self.db)
        email = QuotaAlertEmailService()
        states: dict[QuotaAlertStateKey, QuotaAlertState] = {}
        recipient_index = QuotaAlertRecipientIndex()
        mailer = None
        if quota_alerts_enabled:
            mailer, mail_error_reason = email.build_mailer(
                settings.quota_notifications
            )
            if mailer is None and mail_error_reason:
                summary["warnings"].append(mail_error_reason)
        return _QuotaMonitorRun(
            settings=settings,
            now=now,
            mode=mode,
            summary=summary,
            endpoint_map=endpoint_map,
            usage_clients={},
            runtime_clients={},
            notifications=UserNotificationsService(self.db),
            history=QuotaUsageHistoryService(self.db),
            alert_states=alert_states,
            recipients=recipients,
            email=email,
            states=states,
            recipient_index=recipient_index,
            mailer=mailer,
        )

    def _persist_collected(
        self,
        write_db: Session,
        collected: list[tuple[SubjectContext, _QuotaUsageSnapshot]],
        run: _QuotaMonitorRun,
        *,
        summary_before_persistence: dict[str, Any],
    ) -> list[_QuotaEmailRequest]:
        run.summary.clear()
        run.summary.update(deepcopy(summary_before_persistence))
        run.notifications = UserNotificationsService(write_db)
        run.history = QuotaUsageHistoryService(write_db)
        run.alert_states = QuotaAlertStateService(write_db)
        run.recipients = QuotaAlertRecipientsService(write_db)
        if run.mode == "quota_alerts":
            run.states = run.alert_states.load_states()
            run.recipient_index = run.recipients.load()
        else:
            run.states = {}
            run.recipient_index = QuotaAlertRecipientIndex()

        email_requests: list[_QuotaEmailRequest] = []
        for subject, snapshot in collected:
            if run.mode == "usage_history":
                self._record_usage_history(subject, snapshot, run)
            if run.mode == "quota_alerts":
                email_request = self._process_quota_alert(
                    subject,
                    snapshot,
                    run,
                    write_db=write_db,
                )
                if email_request is not None:
                    email_requests.append(email_request)
            run.summary["subjects_processed"] += 1
        return email_requests

    def _collect_subject_snapshot(
        self,
        subject: SubjectContext,
        run: _QuotaMonitorRun,
    ) -> _QuotaUsageSnapshot | None:
        usage = self._collect_subject_usage(subject, run)
        if usage is None:
            return None
        used_bytes, used_objects, bucket_count = usage

        quota_size_bytes, quota_objects, quota_read_available = self._collect_subject_quota(
            subject,
            run,
        )
        ratio_pct = self._compute_usage_ratio(
            used_bytes=used_bytes,
            used_objects=used_objects,
            quota_size_bytes=quota_size_bytes,
            quota_objects=quota_objects,
        )
        return _QuotaUsageSnapshot(
            used_bytes=used_bytes,
            used_objects=used_objects,
            bucket_count=bucket_count,
            quota_size_bytes=quota_size_bytes,
            quota_objects=quota_objects,
            ratio_pct=ratio_pct,
            quota_read_available=quota_read_available,
        )

    def _collect_subject_usage(
        self,
        subject: SubjectContext,
        run: _QuotaMonitorRun,
    ) -> tuple[int, int, int] | None:
        usage_client = run.usage_clients.get(subject.endpoint_id)
        if usage_client is None:
            run.summary["errors"].append(
                self._subject_issue(
                    subject,
                    "error",
                    f"Usage client unavailable for endpoint '{subject.endpoint_name}'.",
                )
            )
            return None
        try:
            if subject.storage_allocation_id is not None:
                return verified_allocated_usage(
                    usage_client, account_id=subject.quota_account_id, uid=subject.usage_uid, tenant=subject.rgw_tenant,
                )
            return self._collect_usage(
                usage_client,
                subject.usage_uid,
                subject.rgw_tenant,
            )
        except (RGWAdminError, ValueError) as exc:
            logger.warning(
                "Quota monitor usage collection failed for %s:%s: %s",
                subject.subject_type,
                subject.subject_id,
                exc,
            )
            run.summary["errors"].append(
                self._subject_issue(
                    subject,
                    "error",
                    f"Usage collection failed: {exc}",
                )
            )
            return None

    def _collect_subject_quota(
        self,
        subject: SubjectContext,
        run: _QuotaMonitorRun,
    ) -> tuple[int | None, int | None, bool]:
        """Return the quota limits and whether the quota read was available.

        A False availability means the read failed or the client is missing:
        the limits are unknown, not confirmed absent. A successful read
        returning no limits is a confirmed "no quota" measurement.
        """
        runtime_client = run.runtime_clients.get(subject.endpoint_id)
        if runtime_client is None:
            run.summary["warnings"].append(
                self._subject_issue(
                    subject,
                    "warning",
                    f"Quota client unavailable for endpoint '{subject.endpoint_name}'.",
                )
            )
            return None, None, False
        try:
            quota_size_bytes, quota_objects = self._collect_quota(runtime_client, subject)
        except RGWAdminError as exc:
            logger.warning(
                "Quota monitor quota collection failed for %s:%s: %s",
                subject.subject_type,
                subject.subject_id,
                exc,
            )
            run.summary["warnings"].append(
                self._subject_issue(
                    subject,
                    "warning",
                    f"Quota collection failed: {exc}",
                )
            )
            return None, None, False
        return quota_size_bytes, quota_objects, True

    @staticmethod
    def _subject_issue(
        subject: SubjectContext,
        kind: str,
        message: str,
    ) -> dict[str, Any]:
        return {
            "subject_type": subject.subject_type,
            "subject_id": subject.subject_id,
            kind: message,
        }

    @staticmethod
    def _record_usage_history(
        subject: SubjectContext,
        snapshot: _QuotaUsageSnapshot,
        run: _QuotaMonitorRun,
    ) -> None:
        run.history.upsert_hourly(
            subject,
            snapshot.used_bytes,
            snapshot.used_objects,
            snapshot.bucket_count,
            snapshot.quota_size_bytes,
            snapshot.quota_objects,
            snapshot.ratio_pct,
            run.now,
        )
        run.summary["history_hourly_upserts"] += 1
        run.history.upsert_daily(
            subject,
            snapshot.used_bytes,
            snapshot.used_objects,
            snapshot.bucket_count,
            snapshot.ratio_pct,
            run.now,
        )
        run.summary["history_daily_upserts"] += 1

    def _process_quota_alert(
        self,
        subject: SubjectContext,
        snapshot: _QuotaUsageSnapshot,
        run: _QuotaMonitorRun,
        *,
        write_db: Session,
    ) -> _QuotaEmailRequest | None:
        threshold_percent = run.settings.quota_notifications.threshold_percent
        if not snapshot.quota_read_available:
            # A transient quota read failure is not a business measurement:
            # keep the last reliable alert level untouched. The collector
            # warnings already publish the unavailability in the run summary,
            # and usage history collection stays independent of it.
            return None
        transition = run.alert_states.update(
            subject=subject,
            states=run.states,
            ratio_pct=snapshot.ratio_pct,
            threshold_percent=threshold_percent,
            now=run.now,
        )
        if not transition.should_alert or transition.next_level not in {
            QUOTA_ALERT_THRESHOLD,
            QUOTA_ALERT_FULL,
        }:
            return None

        run.summary["alerts_triggered"] += 1
        content = build_quota_alert_content(
            subject=subject,
            previous_level=transition.previous_level,
            alert_level=transition.next_level,
            ratio_pct=snapshot.ratio_pct,
            threshold_percent=threshold_percent,
            used_bytes=snapshot.used_bytes,
            used_objects=snapshot.used_objects,
            quota_size_bytes=snapshot.quota_size_bytes,
            quota_objects=snapshot.quota_objects,
            checked_at=run.now,
        )
        self._create_quota_notifications(subject, content, run)
        self._publish_quota_webhook(
            subject,
            transition,
            content,
            run,
            write_db=write_db,
        )
        return _QuotaEmailRequest(
            subject=subject,
            snapshot=snapshot,
            alert_level=transition.next_level,
            threshold_percent=threshold_percent,
        )

    @staticmethod
    def _create_quota_notifications(
        subject: SubjectContext,
        content: QuotaAlertContent,
        run: _QuotaMonitorRun,
    ) -> None:
        notification_user_ids = run.recipients.notification_user_ids(
            subject=subject,
            index=run.recipient_index,
        )
        run.summary["notifications_created"] += (
            run.notifications.create_quota_alert_notifications(
                user_ids=notification_user_ids,
                subject_type=subject.subject_type,
                subject_id=subject.subject_id,
                storage_endpoint_id=subject.endpoint_id,
                event_key=content.event_key,
                title=content.title,
                message=content.message,
                severity=content.severity,
                payload=content.payload,
                created_at=run.now,
            )
        )

    def _publish_quota_webhook(
        self,
        subject: SubjectContext,
        transition: QuotaAlertTransition,
        content: QuotaAlertContent,
        run: _QuotaMonitorRun,
        *,
        write_db: Session,
    ) -> None:
        try:
            WebhookEventPublisher(write_db).publish_event_in_current_transaction(
                event_type=QUOTA_THRESHOLD_EVENT_TYPE,
                data={
                    **content.payload,
                    "subject_id": int(subject.subject_id),
                    "endpoint_id": int(subject.endpoint_id),
                    "previous_level": transition.previous_level,
                    "title": content.title,
                    "message": content.message,
                    "severity": content.severity,
                },
                occurred_at=run.now,
            )
        except WebhookQueueError as exc:
            logger.warning(
                "Failed to queue quota webhook for %s:%s: %s",
                subject.subject_type,
                subject.subject_id,
                exc,
            )

    @staticmethod
    def _send_alert_email(
        subject: SubjectContext,
        snapshot: _QuotaUsageSnapshot,
        alert_level: str,
        threshold_percent: int,
        run: _QuotaMonitorRun,
    ) -> None:
        recipients = run.recipients.email_recipients(
            subject=subject,
            index=run.recipient_index,
            include_subject_contact=(
                run.settings.quota_notifications.include_subject_contact_email
                and subject.storage_allocation_id is None
            ),
        )
        if not recipients:
            run.summary["email_errors"] += 1
            run.summary["warnings"].append(
                f"No recipients found for {subject.subject_type}:"
                f"{subject.subject_id} alert."
            )
            return
        sent = run.email.send_alert_email(
            mailer=run.mailer,
            recipients=recipients,
            subject=subject,
            alert_level=alert_level,
            ratio_pct=snapshot.ratio_pct,
            threshold_percent=threshold_percent,
            used_bytes=snapshot.used_bytes,
            used_objects=snapshot.used_objects,
            quota_size_bytes=snapshot.quota_size_bytes,
            quota_objects=snapshot.quota_objects,
            checked_at=run.now,
        )
        if sent:
            run.summary["alerts_sent"] += 1
        else:
            run.summary["email_errors"] += 1

    def _finish_run(self, summary: dict[str, Any]) -> dict[str, Any]:
        retention_now = utcnow()
        summary["retention"] = run_replayable_db_unit(
            self.db,
            lambda write_db: DataRetentionService(
                write_db,
                commit_on_success=False,
                reference_now=retention_now,
            ).purge_all(),
        )
        summary["finished_at"] = utcnow().isoformat()
        return summary

    def _load_subjects(
        self,
        *,
        endpoint_map: dict[int, StorageEndpoint],
    ) -> list[SubjectContext]:
        subjects: list[SubjectContext] = []

        accounts = self.db.scalars(select(S3Account)).all()
        for account in accounts:
            endpoint_id = account.storage_endpoint_id
            endpoint = endpoint_map.get(endpoint_id)
            if not endpoint:
                continue
            subjects.append(
                SubjectContext(
                    subject_type="account",
                    subject_id=account.id,
                    endpoint_id=endpoint_id,
                    endpoint_name=endpoint.name,
                    subject_name=account.name,
                    subject_identifier=account.rgw_account_id,
                    usage_uid=account.rgw_user_uid,
                    quota_account_id=account.rgw_account_id,
                    quota_user_uid=None,
                    contact_email=account.email,
                    rgw_tenant=account.rgw_tenant,
                    storage_allocation_id=account.storage_allocation_id,
                )
            )

        s3_users = self.db.scalars(select(S3User)).all()
        for s3_user in s3_users:
            endpoint_id = s3_user.storage_endpoint_id
            endpoint = endpoint_map.get(endpoint_id)
            if not endpoint:
                continue
            subjects.append(
                SubjectContext(
                    subject_type="s3_user",
                    subject_id=s3_user.id,
                    endpoint_id=endpoint_id,
                    endpoint_name=endpoint.name,
                    subject_name=s3_user.name,
                    subject_identifier=s3_user.rgw_user_uid,
                    usage_uid=s3_user.rgw_user_uid,
                    quota_account_id=None,
                    quota_user_uid=s3_user.rgw_user_uid,
                    contact_email=s3_user.email,
                    rgw_tenant=s3_user.rgw_tenant,
                    storage_allocation_id=s3_user.storage_allocation_id,
                )
            )
        return subjects

    def _resolve_runtime_client(
        self,
        endpoint: StorageEndpoint,
        cache: dict[int, RGWAdminClient | None],
    ) -> RGWAdminClient | None:
        return self._resolve_cached_client(
            endpoint,
            cache,
            get_endpoint_runtime_rgw_client,
        )

    def _resolve_usage_client(
        self,
        endpoint: StorageEndpoint,
        cache: dict[int, RGWAdminClient | None],
    ) -> RGWAdminClient | None:
        return self._resolve_cached_client(
            endpoint,
            cache,
            get_supervision_rgw_client,
        )

    @staticmethod
    def _resolve_cached_client(
        endpoint: StorageEndpoint,
        cache: dict[int, RGWAdminClient | None],
        factory: Callable[[StorageEndpoint], RGWAdminClient],
    ) -> RGWAdminClient | None:
        cached = cache.get(endpoint.id)
        if endpoint.id in cache:
            return cached
        if endpoint.provider != StorageProvider.CEPH.value:
            cache[endpoint.id] = None
            return None
        try:
            client = factory(endpoint)
        except (RGWAdminError, ValueError):
            client = None
        cache[endpoint.id] = client
        return client

    def _collect_usage(
        self,
        admin: RGWAdminClient,
        usage_uid: str | None,
        tenant: str = "",
    ) -> tuple[int, int, int]:
        if not usage_uid:
            return 0, 0, 0
        payload = admin.get_all_buckets(
            uid=usage_uid,
            tenant=tenant or None,
            with_stats=True,
        )
        buckets = extract_bucket_list(payload)
        total_bytes = 0
        total_objects = 0
        bucket_count = len(buckets)
        for bucket in buckets:
            if not isinstance(bucket, dict):
                continue
            used_bytes, used_objects = extract_usage_stats(bucket.get("usage"))
            total_bytes += int(used_bytes or 0)
            total_objects += int(used_objects or 0)
        return total_bytes, total_objects, bucket_count

    def _collect_quota(
        self,
        client: RGWAdminClient,
        subject: SubjectContext,
    ) -> tuple[int | None, int | None]:
        if subject.subject_type == "account":
            if not subject.quota_account_id:
                return None, None
            return client.get_account_quota(subject.quota_account_id)
        if not subject.quota_user_uid:
            return None, None
        return client.get_user_quota(rgw_qualified_uid(subject.quota_user_uid, subject.rgw_tenant))

    def _compute_usage_ratio(
        self,
        *,
        used_bytes: int,
        used_objects: int,
        quota_size_bytes: int | None,
        quota_objects: int | None,
    ) -> float | None:
        ratios: list[float] = []
        if quota_size_bytes and quota_size_bytes > 0:
            ratios.append((float(used_bytes) / float(quota_size_bytes)) * 100.0)
        if quota_objects and quota_objects > 0:
            ratios.append((float(used_objects) / float(quota_objects)) * 100.0)
        if not ratios:
            return None
        return round(max(ratios), 3)
