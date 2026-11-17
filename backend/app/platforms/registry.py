from app.platforms.simulated import SimulatedAdapter
from app.platforms.twitch import TwitchAdapter
from app.platforms.unsupported import UnsupportedAdapter
from app.platforms.youtube import YouTubeAdapter

PHASE3 = "Integração real prevista na Fase 3; ainda não implementada"
YOUTUBE_MISSING = "Configura YOUTUBE_API_KEY no .env para ativar a monitorização"
TWITCH_MISSING = "Configura TWITCH_CLIENT_ID e TWITCH_CLIENT_SECRET no .env para ativar a monitorização"


def build_adapters(session_factory, settings=None) -> dict:
    twitch = UnsupportedAdapter("twitch", TWITCH_MISSING)
    if settings is not None and settings.twitch_client_id and settings.twitch_client_secret:
        twitch = TwitchAdapter(settings.twitch_client_id, settings.twitch_client_secret.get_secret_value())
    youtube = UnsupportedAdapter("youtube", YOUTUBE_MISSING)
    if settings is not None and settings.youtube_api_key:
        youtube = YouTubeAdapter(
            settings.youtube_api_key.get_secret_value(),
            poll_seconds=settings.youtube_poll_seconds,
            daily_quota=settings.youtube_daily_quota,
        )
    return {
        "simulated": SimulatedAdapter(session_factory),
        "twitch": twitch,
        "kick": UnsupportedAdapter("kick", PHASE3),
        "youtube": youtube,
    }
