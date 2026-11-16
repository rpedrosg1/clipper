import asyncio
import json
from collections.abc import AsyncIterator
from typing import Protocol

CHANNEL = "clipper:events"


class EventBus(Protocol):
    async def publish(self, type: str, data: dict) -> None: ...
    def subscribe(self) -> AsyncIterator[dict]: ...


class LocalEventBus:
    """In-process bus, used in tests and when Redis is not configured."""

    def __init__(self):
        self._queues: set[asyncio.Queue] = set()

    async def publish(self, type: str, data: dict) -> None:
        for q in list(self._queues):
            q.put_nowait({"type": type, "data": data})

    async def subscribe(self) -> AsyncIterator[dict]:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._queues.add(q)
        try:
            while True:
                yield await q.get()
        finally:
            self._queues.discard(q)


class RedisEventBus:
    """Lets the worker process push events to SSE clients held by the API process."""

    def __init__(self, url: str):
        import redis.asyncio as redis

        self._redis = redis.from_url(url, decode_responses=True)

    async def publish(self, type: str, data: dict) -> None:
        await self._redis.publish(CHANNEL, json.dumps({"type": type, "data": data}))

    async def subscribe(self) -> AsyncIterator[dict]:
        pubsub = self._redis.pubsub()
        await pubsub.subscribe(CHANNEL)
        try:
            async for message in pubsub.listen():
                if message.get("type") == "message":
                    yield json.loads(message["data"])
        finally:
            await pubsub.unsubscribe(CHANNEL)
            await pubsub.aclose()

    async def ping(self) -> bool:
        try:
            return bool(await self._redis.ping())
        except Exception:
            return False


def make_bus(redis_url: str | None) -> EventBus:
    return RedisEventBus(redis_url) if redis_url else LocalEventBus()
