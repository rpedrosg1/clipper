from app.platforms.simulated import SimulatedAdapter
from app.platforms.twitch import TwitchAdapter
from app.platforms.unsupported import UnsupportedAdapter

PHASE3 = "Integração real prevista na Fase 3; ainda não implementada"
TWITCH_MISSING = "Configura TWITCH_CLIENT_ID e TWITCH_CLIENT_SECRET no .env para ativar a monitorização"


def build_adapters(session_factory, settings=None) -> dict:
    twitch = UnsupportedAdapter("twitch", TWITCH_MISSING)
    if settings is not None and settings.twitch_client_id and settings.twitch_client_secret:
        twitch = TwitchAdapter(settings.twitch_client_id, settings.twitch_client_secret.get_secret_value())
    return {
        "simulated": SimulatedAdapter(session_factory),
        "twitch": twitch,
        "kick": UnsupportedAdapter("kick", PHASE3),
        "youtube": UnsupportedAdapter("youtube", PHASE3),
    }
