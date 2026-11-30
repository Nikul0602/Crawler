"""Runtime helpers for platform-specific asyncio event loops."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Coroutine
from typing import Any, TypeVar

T = TypeVar("T")


def event_loop_factory(use_subprocess: bool = False) -> asyncio.AbstractEventLoop:
    """Create the event loop required by the crawler runtime.

    Playwright on Windows requires subprocess support, which is provided by
    ProactorEventLoop.  A factory avoids the deprecated process-wide event-loop
    policy API and keeps loop selection in one place.
    """
    if sys.platform == "win32":
        return asyncio.ProactorEventLoop()
    return asyncio.new_event_loop()


def run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine with CrawlMaster's platform-appropriate event loop."""
    with asyncio.Runner(loop_factory=event_loop_factory) as runner:
        return runner.run(coro)
