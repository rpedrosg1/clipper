import asyncio
import json

import pytest

from app.services.events import LocalEventBus
from app.services.sse import sse_stream


async def never_disconnected():
    return False


def test_sse_delivers_published_events_as_frames():
    async def run():
        bus = LocalEventBus()
        gen = sse_stream(bus, never_disconnected)
        assert await gen.__anext__() == ": connected\n\n"
        nxt = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0.05)
        await bus.publish("stream.started", {"username": "alice"})
        frame = await asyncio.wait_for(nxt, 1)
        await gen.aclose()
        return frame

    frame = asyncio.run(run())
    assert frame.startswith("event: stream.started\n")
    assert json.loads(frame.split("data: ", 1)[1]) == {"username": "alice"}


def test_sse_sends_keepalive_when_idle():
    async def run():
        gen = sse_stream(LocalEventBus(), never_disconnected, keepalive_seconds=0.05)
        await gen.__anext__()
        frame = await asyncio.wait_for(gen.__anext__(), 1)
        await gen.aclose()
        return frame

    assert asyncio.run(run()) == ": keepalive\n\n"


def test_sse_client_disconnect_cleans_up_without_errors():
    """Regression: closing while waiting for an event raised
    'aclose(): asynchronous generator is already running'."""

    async def run():
        gen = sse_stream(LocalEventBus(), never_disconnected)
        await gen.__anext__()
        waiting = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0.05)
        waiting.cancel()  # what the server does when the browser goes away
        with pytest.raises(asyncio.CancelledError):
            await waiting

    asyncio.run(run())
