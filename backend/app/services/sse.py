import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable


async def sse_stream(
    bus, is_disconnected: Callable[[], Awaitable[bool]], keepalive_seconds: float = 15
) -> AsyncIterator[str]:
    agen = bus.subscribe()
    pending = asyncio.ensure_future(agen.__anext__())
    try:
        yield ": connected\n\n"
        while True:
            done, _ = await asyncio.wait({pending}, timeout=keepalive_seconds)
            if await is_disconnected():
                break
            if not done:
                yield ": keepalive\n\n"
                continue
            event = pending.result()
            pending = asyncio.ensure_future(agen.__anext__())
            yield f"event: {event['type']}\ndata: {json.dumps(event['data'])}\n\n"
    finally:
        # The pending task is still driving the generator: stop it and let it finish
        # before closing, otherwise aclose() raises "already running".
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await agen.aclose()
