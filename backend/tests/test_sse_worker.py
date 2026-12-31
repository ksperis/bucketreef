# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import asyncio
from datetime import date
import json
import logging
import threading
from types import SimpleNamespace
import time

from fastapi import HTTPException

from app.models.base import ApiModel
from app.routers.sse_worker import (
    SSE_WORKER_QUEUE_MAXSIZE,
    build_sse_progress_callback,
    enqueue_sse_message,
    format_sse_event,
    stream_cancellable_worker,
    stream_status_operation,
)


class _Progress(ApiModel):
    request_id: str | None = None
    completed: int


class _OperationResult(ApiModel):
    status: str = "completed"


class _TestCancellation(Exception):
    pass


def test_format_sse_event_uses_sse_newline_delimiters():
    payload = {"request_id": "r1", "percent": 42}

    assert format_sse_event("progress", payload) == (
        'event: progress\ndata: {"request_id":"r1","percent":42}\n\n'
    )


def test_format_sse_event_preserves_unicode_and_serializes_typed_values():
    payload = {"label": "Café", "day": date(2026, 8, 3)}

    assert format_sse_event("result", payload) == (
        'event: result\ndata: {"label":"Café","day":"2026-08-03"}\n\n'
    )


def test_format_sse_event_can_include_event_id():
    assert format_sse_event("snapshot", {"status": "running"}, event_id=7) == (
        'id: 7\nevent: snapshot\ndata: {"status":"running"}\n\n'
    )


def test_progress_callback_injects_request_id_and_emits_progress_event():
    messages: list[str] = []
    callback = build_sse_progress_callback(messages.append, request_id="request-1")

    callback(_Progress(request_id="stale", completed=3))

    assert messages == [
        'event: progress\ndata: {"request_id":"request-1","completed":3}\n\n'
    ]


def test_enqueue_sse_message_drops_the_oldest_message_when_the_queue_is_full():
    async def _run() -> list[str | None]:
        queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=2)
        enqueue_sse_message(queue, "first")
        enqueue_sse_message(queue, "second")
        enqueue_sse_message(queue, "third")
        assert queue.full()
        drained: list[str | None] = []
        while not queue.empty():
            drained.append(queue.get_nowait())
        return drained

    assert asyncio.run(_run()) == ["second", "third"]


def test_stream_cancellable_worker_bounds_memory_when_the_reader_lags_behind():
    progress_count = SSE_WORKER_QUEUE_MAXSIZE + 20
    worker_finished = threading.Event()

    def run_worker(push_message, _cancel_event):
        for index in range(progress_count):
            push_message(format_sse_event("progress", {"index": index}))
        push_message(format_sse_event("done", {"status": "completed"}))
        worker_finished.set()

    async def _run() -> list[str]:
        async def is_disconnected() -> bool:
            return False

        response = stream_cancellable_worker(
            SimpleNamespace(is_disconnected=is_disconnected),
            worker=run_worker,
            logger=logging.getLogger("test-sse-worker-bound"),
            operation="test-bounded-stream",
            request_id="request-1",
        )
        iterator = response.body_iterator.__aiter__()
        first_chunk = asyncio.create_task(iterator.__anext__())
        deadline = time.monotonic() + 5
        while not worker_finished.is_set():
            if time.monotonic() > deadline:
                raise AssertionError("the SSE worker did not finish")
            await asyncio.sleep(0.01)
        chunks = [await first_chunk]
        async for chunk in iterator:
            chunks.append(chunk)
        return chunks

    chunks = asyncio.run(_run())

    progress_chunks = [chunk for chunk in chunks if chunk.startswith("event: progress")]
    assert len(progress_chunks) < progress_count
    assert chunks[-1].startswith("event: done")
    last_index = json.loads(progress_chunks[-1].split("data: ", 1)[1])["index"]
    assert last_index == progress_count - 1


def test_stream_cancellable_worker_stops_and_cancels_the_worker_on_disconnect():
    worker_cancelled = threading.Event()

    def run_worker(push_message, cancel_event):
        push_message(format_sse_event("progress", {"index": 0}))
        while not cancel_event.wait(0.01):
            push_message(format_sse_event("progress", {"index": 1}))
        worker_cancelled.set()

    async def _run() -> list[str]:
        checks = 0

        async def is_disconnected() -> bool:
            nonlocal checks
            checks += 1
            return checks > 1

        response = stream_cancellable_worker(
            SimpleNamespace(is_disconnected=is_disconnected),
            worker=run_worker,
            logger=logging.getLogger("test-sse-worker-cancel"),
            operation="test-cancel-stream",
            request_id="request-1",
        )
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(_run())

    assert len(chunks) == 1
    assert chunks[0].startswith("event: progress")
    assert worker_cancelled.is_set()


def test_stream_status_operation_renders_the_terminal_result_once():
    def run_operation(progress_callback, _cancel_check):
        progress_callback(_Progress(completed=1))
        progress_callback(_Progress(completed=2))
        return _OperationResult(status="completed")

    async def _run() -> list[str]:
        async def is_disconnected() -> bool:
            return False

        response = stream_status_operation(
            SimpleNamespace(is_disconnected=is_disconnected),
            run_operation=run_operation,
            cancelled_error=_TestCancellation,
            logger=logging.getLogger("test-sse-status-result"),
            operation="test-status-result",
            failure_message="Status stream failed",
        )
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(_run())

    events = [chunk.splitlines()[0] for chunk in chunks]
    assert events == ["event: progress", "event: progress", "event: result", "event: done"]
    assert '"status":"completed"' in chunks[-1]


def test_stream_status_operation_emits_a_single_error_and_failed_done():
    def run_operation(progress_callback, _cancel_check):
        progress_callback(_Progress(completed=1))
        raise HTTPException(status_code=502, detail="upstream unavailable")

    async def _run() -> list[str]:
        async def is_disconnected() -> bool:
            return False

        response = stream_status_operation(
            SimpleNamespace(is_disconnected=is_disconnected),
            run_operation=run_operation,
            cancelled_error=_TestCancellation,
            logger=logging.getLogger("test-sse-status-error"),
            operation="test-status-error",
            failure_message="Status stream failed",
        )
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(_run())

    events = [chunk.splitlines()[0] for chunk in chunks]
    assert events == ["event: progress", "event: error", "event: done"]
    assert "upstream unavailable" in chunks[1]
    assert '"status":"failed"' in chunks[-1]
