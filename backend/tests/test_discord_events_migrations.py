import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.events import LocalEventBus
from app.services.notifier import DiscordNotifier, NotificationInfo

WEBHOOK = "https://discord.com/api/webhooks/123/abc"


def info(**over):
    base = dict(
        streamer_name="alice",
        platform="twitch",
        title="@everyone hello",
        stream_url="https://twitch.tv/alice",
        dashboard_url="http://dash",
        started_at=datetime(2026, 11, 16, 12, tzinfo=timezone.utc),
        duration_seconds=None,
    )
    base.update(over)
    return NotificationInfo(**base)


def notifier_with(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return DiscordNotifier(WEBHOOK, client=client)


def test_discord_message_blocks_mentions_and_includes_link():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(204)

    assert asyncio.run(notifier_with(handler).stream_started(info())) is True
    body = seen["body"]
    assert body["allowed_mentions"] == {"parse": []}
    text = json.dumps(body)
    assert "twitch.tv/alice" in text and "http://dash" in text


def test_discord_retries_once_on_429():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"retry_after": 0.01})
        return httpx.Response(204)

    assert asyncio.run(notifier_with(handler).stream_started(info())) is True
    assert len(calls) == 2


def test_discord_failure_returns_false_instead_of_raising():
    assert asyncio.run(notifier_with(lambda r: httpx.Response(500)).stream_started(info())) is False


def test_disabled_notifier_does_nothing():
    n = DiscordNotifier(None)
    assert n.enabled is False
    assert asyncio.run(n.stream_started(info())) is False


def test_webhook_url_must_be_a_discord_url():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            secret_key="x" * 40,
            admin_password="pw",
            discord_webhook_url="https://evil.example/hook",
        )


def test_secret_key_must_be_long_enough():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, secret_key="short", admin_password="pw")


def test_event_bus_fans_out_to_every_subscriber():
    async def run():
        bus = LocalEventBus()
        a, b = bus.subscribe(), bus.subscribe()
        ra = asyncio.ensure_future(a.__anext__())
        rb = asyncio.ensure_future(b.__anext__())
        await asyncio.sleep(0)
        await bus.publish("stream.started", {"x": 1})
        return await ra, await rb

    ra, rb = asyncio.run(run())
    assert ra == rb == {"type": "stream.started", "data": {"x": 1}}


def test_migrations_match_models(tmp_path: Path):
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from sqlalchemy import create_engine

    from app.db import Base

    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = Config(str(Path(__file__).parent.parent / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    engine = create_engine(url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_alembic_cli_finds_app_package_without_cwd_on_sys_path(tmp_path: Path):
    # The `alembic` console script (used in CI and in docker-compose) does not put the
    # current directory on sys.path; `python -I` reproduces that. env.py imports `app`.
    import os
    import subprocess
    import sys

    backend = Path(__file__).parent.parent
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(
        DATABASE_URL=f"sqlite:///{tmp_path / 'cli.db'}",
        SECRET_KEY="x" * 40,
        ADMIN_PASSWORD="pw-test-123456",
    )
    result = subprocess.run(
        [sys.executable, "-I", "-m", "alembic", "upgrade", "head"],
        cwd=backend,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
