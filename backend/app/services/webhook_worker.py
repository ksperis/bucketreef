# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Optional

import requests
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.db_transactions import run_replayable_db_unit
from app.core.sensitive_data import sanitized_error_log_detail
from app.db import WebhookDelivery, WebhookEndpoint
from app.services.operation_lease_service import OperationLeaseService, generate_operation_owner
from app.services.webhook_service import (
    serialize_webhook_payload,
    validate_webhook_target_url,
    webhook_runtime_config,
)
from app.utils.time import utcnow

logger = logging.getLogger(__name__)

WEBHOOK_DISPATCH_OPERATION = "webhooks:dispatch"
_TERMINAL_STATUSES = ("delivered", "failed")
_RETRYABLE_HTTP = {408, 425, 429}
# Extra seconds a delivery attempt reservation stays live past the HTTP
# timeout, mirroring the dispatch lease margin. Correctness does not depend
# on it: a late result from an expired attempt is rejected by its token.
_IN_FLIGHT_GRACE_SECONDS = 10.0


class WebhookDeliveryWorker:
    def __init__(self, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory
        self._settings = get_settings()
        self._runtime = webhook_runtime_config(self._settings)
        self._owner = generate_operation_owner("webhook-worker")
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.Lock()
        self._last_purge_at = None

    def start(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="webhook-delivery-worker",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        with self._lock:
            self._stop_event.set()
            self._wake_event.set()
            thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)

    def wake_up(self) -> None:
        self._wake_event.set()

    def _run_loop(self) -> None:
        last_lease = None
        try:
            while not self._stop_event.is_set():
                processed = False
                try:
                    with self._session_factory() as db:
                        lease = OperationLeaseService(db).acquire(
                            WEBHOOK_DISPATCH_OPERATION,
                            ttl_seconds=self._runtime.lease_seconds,
                            owner=self._owner,
                            lease_context={"source": "webhook-worker"},
                        )
                    if lease is not None:
                        last_lease = lease
                        processed = self._dispatch_due()
                        self._purge_if_due()
                except Exception:
                    logger.exception("Webhook worker iteration failed")
                wait_seconds = 0.05 if processed else self._runtime.poll_interval_seconds
                self._wake_event.wait(timeout=wait_seconds)
                self._wake_event.clear()
        finally:
            if last_lease is not None:
                try:
                    with self._session_factory() as db:
                        OperationLeaseService(db).release(last_lease)
                except Exception:
                    logger.exception("Failed to release webhook dispatcher lease")

    def _dispatch_due(self) -> bool:
        now = utcnow()
        with self._session_factory() as db:
            ids = [
                int(delivery_id)
                for delivery_id in db.scalars(
                    select(WebhookDelivery.id)
                    .where(
                        WebhookDelivery.status.in_(("pending", "retrying")),
                        WebhookDelivery.next_attempt_at <= now,
                        # A live attempt reservation owns the delivery: skip
                        # it instead of spending a worker on a rejected claim.
                        or_(
                            WebhookDelivery.in_flight_token.is_(None),
                            WebhookDelivery.in_flight_until <= now,
                        ),
                    )
                    .order_by(WebhookDelivery.next_attempt_at.asc(), WebhookDelivery.id.asc())
                    .limit(self._runtime.workers)
                ).all()
            ]
        if not ids:
            return False
        if len(ids) == 1:
            self._deliver_one(ids[0])
            return True
        with ThreadPoolExecutor(
            max_workers=self._runtime.workers,
            thread_name_prefix="webhook-delivery",
        ) as executor:
            list(executor.map(self._deliver_one, ids))
        return True

    def _delivery_request(
        self,
        delivery: WebhookDelivery,
        endpoint: WebhookEndpoint,
    ) -> tuple[bytes, dict[str, str]]:
        body = serialize_webhook_payload(delivery.payload)
        timestamp = str(int(utcnow().timestamp()))
        signature = hmac.new(
            endpoint.signing_secret.encode("utf-8"),
            timestamp.encode("ascii") + b"." + body,
            hashlib.sha256,
        ).hexdigest()
        return body, {
            "Content-Type": "application/json",
            "User-Agent": "bucketreef-webhook/1.0",
            "X-BucketReef-Event": delivery.event_type,
            "X-BucketReef-Delivery": delivery.delivery_id,
            "X-BucketReef-Timestamp": timestamp,
            "X-BucketReef-Signature": f"v1={signature}",
        }

    def _apply_delivery_response(
        self,
        delivery: WebhookDelivery,
        response: object,
        *,
        now: datetime | None = None,
    ) -> None:
        persisted_at = now or utcnow()
        status_code = int(getattr(response, "status_code", 0) or 0)
        delivery.last_http_status = status_code or None
        if 200 <= status_code < 300:
            delivery.status = "delivered"
            delivery.attempt_count = int(delivery.attempt_count) + 1
            delivery.last_error = None
            delivery.delivered_at = persisted_at
            delivery.updated_at = persisted_at
            return

        if status_code in _RETRYABLE_HTTP or status_code == 503 or status_code >= 500:
            headers = getattr(response, "headers", {}) or {}
            retry_after = self._retry_after_seconds(headers.get("Retry-After"))
            self._retry_or_fail(
                delivery,
                error=f"HTTP {status_code}",
                retry_after_seconds=retry_after,
                now=persisted_at,
            )
            return

        delivery.attempt_count = int(delivery.attempt_count) + 1
        self._fail_terminal(delivery, f"HTTP {status_code}", now=persisted_at)

    def _deliver_one(self, delivery_id: int) -> None:
        with self._session_factory() as db:
            delivery = db.get(WebhookDelivery, delivery_id)
            if delivery is None or delivery.status not in {"pending", "retrying"}:
                return
            endpoint = db.get(WebhookEndpoint, delivery.endpoint_id)
            if endpoint is None:
                return
            if (not endpoint.enabled and not delivery.is_test) or not endpoint.signing_secret:
                self._persist_terminal_failure_in_session(
                    db,
                    delivery_id,
                    "Webhook endpoint is disabled or has no signing secret",
                )
                return

            try:
                validate_webhook_target_url(endpoint.url, self._settings)
            except ValueError as exc:
                self._persist_terminal_failure_in_session(db, delivery_id, exc)
                return

            body, headers = self._delivery_request(delivery, endpoint)
            endpoint_url = endpoint.url
            # Exiting this session scope releases the read snapshot before
            # external I/O. The response is persisted in a fresh session.

        token = self._claim_attempt(delivery_id)
        if token is None:
            # A live reservation from another (or an earlier) attempt owns the
            # delivery; sending a second copy would only duplicate work.
            return

        try:
            response = requests.post(
                endpoint_url,
                data=body,
                headers=headers,
                timeout=self._runtime.timeout_seconds,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            self._persist_delivery_result(
                delivery_id,
                token,
                lambda: self._persist_delivery_failure(delivery_id, exc, token),
            )
            return

        self._persist_delivery_result(
            delivery_id,
            token,
            lambda: self._persist_delivery_response(delivery_id, response, token),
        )

    def _claim_attempt(self, delivery_id: int) -> str | None:
        """Durably reserve the current attempt of a delivery before sending.

        Only one attempt can hold the live reservation: a claim fails while
        another attempt's reservation is unexpired, and an expired reservation
        (a crashed owner or an over-long send) is reclaimed by the next claim.
        Returns the attempt token when this caller owns the current attempt.
        """
        claimed_at = utcnow()
        reserved_until = claimed_at + timedelta(
            seconds=self._runtime.timeout_seconds + _IN_FLIGHT_GRACE_SECONDS
        )
        token = uuid.uuid4().hex

        def claim_once(write_db: Session) -> bool:
            updated = write_db.execute(
                update(WebhookDelivery)
                .where(
                    WebhookDelivery.id == delivery_id,
                    WebhookDelivery.status.in_(("pending", "retrying")),
                    or_(
                        WebhookDelivery.in_flight_token.is_(None),
                        WebhookDelivery.in_flight_until <= claimed_at,
                    ),
                )
                .values(
                    in_flight_token=token,
                    in_flight_until=reserved_until,
                    updated_at=claimed_at,
                )
                .execution_options(synchronize_session=False)
            ).rowcount
            return updated == 1

        with self._session_factory() as db:
            return token if run_replayable_db_unit(db, claim_once) else None

    def _persist_delivery_result(
        self,
        delivery_id: int,
        token: str,
        persist: Callable[[], None],
    ) -> None:
        """Persist one attempt result and release the reservation on failure.

        A failed result write must not strand the delivery behind a live
        reservation: the release restores the pending/retrying state for the
        next dispatch. If the release itself fails, the reservation expires by
        itself and the delivery is retried after the grace window.
        """
        try:
            persist()
        except BaseException:
            try:
                self._release_attempt(delivery_id, token)
            except Exception:
                logger.exception("Failed to release the webhook delivery attempt reservation")
            raise

    def _release_attempt(self, delivery_id: int, token: str) -> None:
        released_at = utcnow()

        def release_once(write_db: Session) -> None:
            write_db.execute(
                update(WebhookDelivery)
                .where(
                    WebhookDelivery.id == delivery_id,
                    WebhookDelivery.in_flight_token == token,
                )
                .values(
                    in_flight_token=None,
                    in_flight_until=None,
                    updated_at=released_at,
                )
                .execution_options(synchronize_session=False)
            )

        with self._session_factory() as db:
            run_replayable_db_unit(db, release_once)

    def _persist_terminal_failure_in_session(
        self,
        db: Session,
        delivery_id: int,
        error: object,
    ) -> None:
        persisted_at = utcnow()

        def persist(write_db: Session) -> None:
            delivery = write_db.get(WebhookDelivery, delivery_id, populate_existing=True)
            if delivery is None or delivery.status not in {"pending", "retrying"}:
                return
            self._fail_terminal(delivery, error, now=persisted_at)

        run_replayable_db_unit(db, persist)

    def _persist_delivery_failure(self, delivery_id: int, error: object, token: str) -> None:
        persisted_at = utcnow()
        with self._session_factory() as db:
            def persist(write_db: Session) -> None:
                delivery = write_db.get(WebhookDelivery, delivery_id)
                if not self._is_current_attempt(delivery, token):
                    return
                self._retry_or_fail(delivery, error=error, now=persisted_at)
                self._clear_reservation(delivery)

            run_replayable_db_unit(db, persist)

    def _persist_delivery_response(self, delivery_id: int, response: object, token: str) -> None:
        persisted_at = utcnow()
        with self._session_factory() as db:
            def persist(write_db: Session) -> None:
                delivery = write_db.get(WebhookDelivery, delivery_id)
                if not self._is_current_attempt(delivery, token):
                    return
                self._apply_delivery_response(delivery, response, now=persisted_at)
                self._clear_reservation(delivery)

            run_replayable_db_unit(db, persist)

    @staticmethod
    def _is_current_attempt(delivery: WebhookDelivery | None, token: str) -> bool:
        # Only the attempt holding the live reservation may write its result:
        # a late result from an expired or replaced attempt is dropped instead
        # of overwriting the newer outcome.
        return (
            delivery is not None
            and delivery.status in {"pending", "retrying"}
            and delivery.in_flight_token == token
        )

    @staticmethod
    def _clear_reservation(delivery: WebhookDelivery) -> None:
        delivery.in_flight_token = None
        delivery.in_flight_until = None

    def _retry_or_fail(
        self,
        delivery: WebhookDelivery,
        *,
        error: object,
        retry_after_seconds: int | None = None,
        now: datetime | None = None,
    ) -> None:
        persisted_at = now or utcnow()
        attempts = int(delivery.attempt_count) + 1
        delivery.attempt_count = attempts
        if attempts >= self._runtime.max_attempts:
            self._fail_terminal(delivery, error, now=persisted_at)
            return
        exponent = max(0, attempts - 1)
        delay = min(
            self._runtime.retry_initial_seconds * (2**exponent),
            self._runtime.retry_max_seconds,
        )
        if retry_after_seconds is not None:
            delay = min(max(delay, retry_after_seconds), self._runtime.retry_max_seconds)
        delivery.status = "retrying"
        delivery.next_attempt_at = persisted_at + timedelta(seconds=delay)
        delivery.last_error = self._safe_error(error)
        delivery.updated_at = persisted_at

    def _fail_terminal(
        self,
        delivery: WebhookDelivery,
        error: object,
        *,
        now: datetime | None = None,
    ) -> None:
        persisted_at = now or utcnow()
        delivery.status = "failed"
        delivery.last_error = self._safe_error(error)
        delivery.updated_at = persisted_at
        delivery.next_attempt_at = persisted_at

    def _purge_if_due(self) -> None:
        retention_days = self._runtime.retention_days
        if retention_days <= 0:
            return
        now = utcnow()
        if self._last_purge_at is not None and (now - self._last_purge_at).total_seconds() < 3600:
            return
        cutoff = now - timedelta(days=retention_days)
        with self._session_factory() as db:
            def purge(write_db: Session) -> None:
                write_db.execute(
                    delete(WebhookDelivery)
                    .where(
                        WebhookDelivery.status.in_(_TERMINAL_STATUSES),
                        WebhookDelivery.updated_at < cutoff,
                    )
                    .execution_options(synchronize_session=False)
                )

            run_replayable_db_unit(db, purge)
        self._last_purge_at = now

    def _retry_after_seconds(self, value: str | None) -> int | None:
        if not value:
            return None
        text = value.strip()
        try:
            return max(0, int(text))
        except ValueError:
            pass
        try:
            target = parsedate_to_datetime(text)
            now = utcnow()
            if target.tzinfo is None:
                target = target.replace(tzinfo=now.tzinfo)
            return max(0, int((target - now).total_seconds()))
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _safe_error(value: object) -> str:
        return sanitized_error_log_detail(value or "Webhook delivery failed")[:2048]


_worker_singleton: Optional[WebhookDeliveryWorker] = None
_worker_lock = threading.Lock()


def get_webhook_delivery_worker(session_factory: sessionmaker) -> WebhookDeliveryWorker:
    global _worker_singleton
    with _worker_lock:
        if _worker_singleton is None:
            _worker_singleton = WebhookDeliveryWorker(session_factory)
        return _worker_singleton


def reset_webhook_delivery_worker_for_tests(*, timeout: float = 0.5) -> None:
    global _worker_singleton
    with _worker_lock:
        worker = _worker_singleton
        _worker_singleton = None
    if worker is not None:
        worker.stop(timeout=timeout)
