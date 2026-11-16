from datetime import datetime

from sqlalchemy import select

from app.models import SystemConfiguration
from app.platforms.base import (
    Capabilities,
    LiveStatus,
    PlatformUnavailable,
    RateLimited,
)

PLATFORM_KEY = "sim:_platform"


def sim_key(streamer_id) -> str:
    return f"sim:{streamer_id}"


class SimulatedAdapter:
    """Reads scripted state from the database so the API process can drive the worker."""

    platform = "simulated"
    capabilities = Capabilities(
        monitoring=True, recording=True, chat=False,
        note="Eventos simulados para desenvolvimento; a gravação usa um padrão de teste gerado pelo ffmpeg"
    )

    def __init__(self, session_factory):
        self._sf = session_factory

    async def fetch_status(self, refs):
        with self._sf() as s:
            rows = s.scalars(
                select(SystemConfiguration).where(SystemConfiguration.key.like("sim:%"))
            ).all()
        values = {r.key: r.value for r in rows}

        mode = (values.get(PLATFORM_KEY) or {}).get("mode", "ok")
        if mode == "error":
            raise PlatformUnavailable("simulated outage")
        if mode == "rate_limited":
            raise RateLimited(retry_after=60)

        out = {}
        for ref in refs:
            v = values.get(sim_key(ref.id)) or {}
            if v.get("live"):
                started = v.get("started_at")
                out[ref.id] = LiveStatus(
                    is_live=True,
                    title=v.get("title"),
                    stream_id=v.get("stream_id"),
                    started_at=datetime.fromisoformat(started) if started else None,
                    viewers=v.get("viewers"),
                )
            else:
                out[ref.id] = LiveStatus(is_live=False)
        return out
