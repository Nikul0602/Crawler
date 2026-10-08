"""Cancellation helpers shared by network and browser stages."""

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


async def await_with_cancellation(awaitable: Awaitable[T], event: threading.Event | None) -> T:
    if event is None:
        return await awaitable
    if event.is_set():
        close = getattr(awaitable, "close", None)
        if callable(close):
            close()
        raise CancellationRequested()
    operation = asyncio.ensure_future(awaitable)
    cancellation_waiter = asyncio.create_task(_wait_for_event(event))
    try:
        done, _ = await asyncio.wait(
            {operation, cancellation_waiter}, return_when=asyncio.FIRST_COMPLETED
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


async def sleep_with_cancellation(seconds: float, event: threading.Event | None) -> None:
    if event is None:
        await asyncio.sleep(seconds)
        return
    await await_with_cancellation(asyncio.sleep(seconds), event)
