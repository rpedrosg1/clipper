from app.platforms.base import Capabilities, PlatformError


class UnsupportedAdapter:
    """Placeholder for platforms whose real integration is not built yet.

    It never pretends to work: the monitor reports the platform as unsupported.
    """

    def __init__(self, platform: str, reason: str):
        self.platform = platform
        self.capabilities = Capabilities(monitoring=False, recording=False, chat=False, note=reason)

    async def fetch_status(self, refs):
        raise PlatformError(f"{self.platform} monitoring is not implemented")
