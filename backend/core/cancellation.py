"""Cancellation helpers shared by network and browser stages.

The crawler uses a thread-safe ``threading.Event`` because crawl workers may
run outside the FastAPI event-loop thread.  Async stages can still stop
promptly by racing their operation against an asyncio waiter for that event.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Awaitable, TypeVar


T = TypeVar("T")


class CancellationRequested(Exception):
    """Raised when a crawl is cancelled while a stage is awaiting I/O."""


def is_cancelled(event: threading.Event | None) -> bool:
    return event is not None and event.is_set()


def raise_if_cancelled(event: threading.Event | None) -> None:
    if is_cancelled(event):
        raise CancellationRequested()


async def _wait_for_event(event: threading.Event) -> None:
    while not event.is_set():
        await asyncio.sleep(0.05)


async def await_with_cancellation(
    awaitable: Awaitable[T],
    event: threading.Event | None,
) -> T:
    """Await an operation, cancelling its asyncio task when *event* is set.

    This is effective for async HTTP/browser clients because task cancellation
    unwinds their context managers and closes the client/page.  Synchronous
    work submitted to a thread remains subject to that library's own timeout;
    callers still receive cancellation immediately and must clean up the
    underlying resource where the library exposes a close method.
    """
    if event is None:
        return await awaitable

    if event.is_set():
        # The coroutine expression is created by the caller before this
        # helper is entered. Close it when cancellation is already set so it
        # does not produce an unawaited-coroutine warning.
        close = getattr(awaitable, "close", None)
        if callable(close):
            close()
        raise CancellationRequested()
    operation = asyncio.ensure_future(awaitable)
    cancellation_waiter = asyncio.create_task(_wait_for_event(event))
    try:
        done, _ = await asyncio.wait(
            {operation, cancellation_waiter},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if cancellation_waiter in done and event.is_set():
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
            raise CancellationRequested()
        return operation.result()
    finally:
        if not cancellation_waiter.done():
            cancellation_waiter.cancel()
        await asyncio.gather(cancellation_waiter, return_exceptions=True)


async def sleep_with_cancellation(
    seconds: float,
    event: threading.Event | None,
) -> None:
    """Sleep while allowing a cancellation event to wake the stage."""
    if event is None:
        await asyncio.sleep(seconds)
        return
    await await_with_cancellation(asyncio.sleep(seconds), event)
