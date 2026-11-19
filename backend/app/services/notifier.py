import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime

import httpx

log = logging.getLogger("clipper.discord")

COLOR_LIVE = 0xE5322D
COLOR_ENDED = 0x6B7280
COLOR_TEST = 0x2F4BFF
COLOR_RECORDING = 0x16A34A
COLOR_FAILED = 0xB91C1C
COLOR_MOMENT = 0xF59E0B
COLOR_CLIP = 0x7C3AED
MOMENT_LABEL = {"combined": "Vários sinais", "audio_spike": "Pico de áudio", "chat_spike": "Pico de chat",
                "reaction": "Reações no chat"}


@dataclass
class NotificationInfo:
    streamer_name: str
    platform: str
    title: str | None
    stream_url: str
    dashboard_url: str
    started_at: datetime
    duration_seconds: int | None = None


def _fmt_duration(seconds: int) -> str:
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m:02d}min" if h else f"{m}min {s:02d}s"


class DiscordNotifier:
    def __init__(self, webhook_url: str | None, client: httpx.AsyncClient | None = None,
                 moments_url: str | None = None, alerts_url: str | None = None, clips_url: str | None = None):
        self._url = webhook_url
        self._moments_url = moments_url
        self._clips_url = clips_url
        self._alerts_url = alerts_url or webhook_url
        self._alerts_own = bool(alerts_url)
        self._client = client or httpx.AsyncClient(timeout=10)

    @property
    def enabled(self) -> bool:
        return bool(self._url)

    @property
    def channels(self) -> dict[str, bool]:
        return {"general": bool(self._url), "moments": bool(self._moments_url), "clips": bool(self._clips_url),
                "alerts": self._alerts_own}

    async def _send(self, embed: dict, url: str | None = None) -> bool:
        url = url or self._url
        if not url:
            return False
        payload = {"embeds": [embed], "allowed_mentions": {"parse": []}}
        try:
            for attempt in range(2):
                r = await self._client.post(url, json=payload)
                if r.status_code == 429 and attempt == 0:
                    try:
                        wait = float(r.json().get("retry_after", 1))
                    except Exception:
                        wait = 1
                    await asyncio.sleep(min(wait, 10))
                    continue
                if r.status_code < 300:
                    return True
                # never log the URL: it contains the webhook secret
                log.warning("discord rejected message", extra={"status": r.status_code})
                return False
        except httpx.HTTPError as exc:
            log.warning("discord request failed", extra={"error": type(exc).__name__})
        return False

    async def stream_started(self, info: NotificationInfo) -> bool:
        return await self._send(
            {
                "title": f"{info.streamer_name} está em direto",
                "url": info.stream_url,
                "description": (info.title or "")[:300],
                "color": COLOR_LIVE,
                "fields": [
                    {"name": "Plataforma", "value": info.platform, "inline": True},
                    {"name": "Dashboard", "value": info.dashboard_url, "inline": True},
                ],
                "timestamp": info.started_at.isoformat(),
            }
        )

    async def stream_ended(self, info: NotificationInfo) -> bool:
        dur = _fmt_duration(info.duration_seconds) if info.duration_seconds is not None else "—"
        return await self._send(
            {
                "title": f"{info.streamer_name} terminou o direto",
                "url": info.stream_url,
                "color": COLOR_ENDED,
                "fields": [
                    {"name": "Plataforma", "value": info.platform, "inline": True},
                    {"name": "Duração", "value": dur, "inline": True},
                ],
            }
        )

    async def recording_started(self, *, streamer_name: str, platform: str, quality: str,
                                dashboard_url: str) -> bool:
        return await self._send(
            {
                "title": f"A gravar {streamer_name}",
                "color": COLOR_RECORDING,
                "fields": [
                    {"name": "Plataforma", "value": platform, "inline": True},
                    {"name": "Qualidade", "value": quality, "inline": True},
                    {"name": "Dashboard", "value": dashboard_url},
                ],
            }
        )

    async def recording_failed(self, *, streamer_name: str, platform: str, error: str | None,
                               dashboard_url: str) -> bool:
        return await self._send(
            {
                "title": f"A gravação de {streamer_name} falhou",
                "description": (error or "Sem imagens novas há demasiado tempo.")[:500],
                "color": COLOR_FAILED,
                "fields": [
                    {"name": "Plataforma", "value": platform, "inline": True},
                    {"name": "Dashboard", "value": dashboard_url, "inline": True},
                ],
            },
            url=self._alerts_url,
        )

    async def moment_detected(self, *, streamer_name: str, platform: str, event_type: str, engagement: float,
                              link: str) -> bool:
        """Only to the moments channel: never floods the general one."""
        if not self._moments_url:
            return False
        return await self._send(
            {
                "title": f"Momento em {streamer_name}",
                "url": link,
                "description": f"{MOMENT_LABEL.get(event_type, event_type)} · pontuação {round(engagement * 100)}%",
                "color": COLOR_MOMENT,
                "fields": [
                    {"name": "Plataforma", "value": platform, "inline": True},
                    {"name": "Ver e avaliar", "value": link, "inline": True},
                ],
            },
            url=self._moments_url,
        )

    async def clip_ready(self, *, streamer_name: str, platform: str, engagement: float, duration_seconds: float,
                         category: str | None, link: str) -> bool:
        """Only to the clips channel. Reviewing and approving stay in the dashboard."""
        if not self._clips_url:
            return False
        about = f"{category} · " if category else ""
        return await self._send(
            {
                "title": f"Clip pronto: {streamer_name}",
                "url": link,
                "description": f"{about}{round(duration_seconds)} s · pontuação {round(engagement * 100)}%",
                "color": COLOR_CLIP,
                "fields": [
                    {"name": "Plataforma", "value": platform, "inline": True},
                    {"name": "Ver e rever", "value": link, "inline": True},
                ],
            },
            url=self._clips_url,
        )

    async def test(self, dashboard_url: str) -> bool:
        return await self._send(
            {
                "title": "Ligação ao Discord a funcionar",
                "description": "Mensagem de teste enviada pelo Clipper.",
                "color": COLOR_TEST,
                "fields": [{"name": "Dashboard", "value": dashboard_url}],
            }
        )

    async def test_channels(self, dashboard_url: str) -> dict[str, bool]:
        """Send a test message to every configured channel; {channel: delivered}."""
        channels = {"general": (self._url, "geral (diretos e gravações)")}
        if self._moments_url:
            channels["moments"] = (self._moments_url, "momentos detetados")
        if self._clips_url:
            channels["clips"] = (self._clips_url, "clips prontos")
        if self._alerts_own:
            channels["alerts"] = (self._alerts_url, "alertas e falhas")
        result = {}
        for key, (url, label) in channels.items():
            result[key] = await self._send(
                {
                    "title": "Ligação ao Discord a funcionar",
                    "description": f"Mensagem de teste do Clipper para o canal de {label}.",
                    "color": COLOR_TEST,
                    "fields": [{"name": "Dashboard", "value": dashboard_url}],
                },
                url=url,
            )
        return result
