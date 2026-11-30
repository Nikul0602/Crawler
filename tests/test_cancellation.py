"""Regression tests for cancellation-aware async stages."""

import asyncio
import threading

import pytest

from backend.core.cancellation_utils import CancellationRequested, await_with_cancellation
from backend.core.config import PipelineConfig
from backend.core.models import CrawlAttempt, CrawlResponse, StageResult
from backend.core.pipeline import CrawlPipeline


def test_async_operation_is_cancelled_when_event_is_set():
    async def scenario():
        event = threading.Event()

        async def slow_operation():
            await asyncio.sleep(10)
            return "finished"

        async def cancel_soon():
            await asyncio.sleep(0.05)
            event.set()

        asyncio.create_task(cancel_soon())
        with pytest.raises(CancellationRequested):
            await await_with_cancellation(slow_operation(), event)

    asyncio.run(scenario())


def test_pipeline_does_not_fall_through_after_cancellation():
    async def scenario():
        event = threading.Event()
        pipeline = CrawlPipeline(PipelineConfig(cancellation_event=event))
        called = []

        async def first_stage(url, config):
            called.append("first")
            event.set()
            return CrawlResponse(
                success=True,
                text="content",
                stage_name="first",
                url=url,
                attempts=[CrawlAttempt("first", StageResult.SUCCESS)],
            )

        async def second_stage(url, config):
            called.append("second")
            raise AssertionError("cancelled pipeline entered a later stage")

        pipeline.stages = [("first", first_stage), ("second", second_stage)]
        response = await pipeline.crawl("https://example.com")
        return response, called

    response, called = asyncio.run(scenario())
    assert response.stage_name == "cancelled"
    assert called == ["first"]
