from app.platforms.simulated import SimulatedAdapter
from app.platforms.unsupported import UnsupportedAdapter

PHASE3 = "Integração real prevista na Fase 3; ainda não implementada"


def build_adapters(session_factory) -> dict:
    return {
        "simulated": SimulatedAdapter(session_factory),
        "twitch": UnsupportedAdapter("twitch", PHASE3),
        "kick": UnsupportedAdapter("kick", PHASE3),
        "youtube": UnsupportedAdapter("youtube", PHASE3),
    }
