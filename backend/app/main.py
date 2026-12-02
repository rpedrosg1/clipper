from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.db import make_engine, make_session_factory
from app.logging_setup import setup_logging
from app.crypto import Vault
from app.platforms.tiktok_oauth import TikTokOAuth
from app.platforms.youtube_oauth import YouTubeOAuth
from app.platforms.registry import build_adapters
from app.platforms.twitch_user import TwitchUserAuth
from app.routers import auth, clips, integrations, moments, publications, settings as settings_router, streamers, system, topics
from app.security import Authenticator, FailureLimiter, csrf_guard
from app.clips.facecam import FacecamService
from app.services.api_errors import ApiErrorMiddleware, ApiErrors
from app.services.events import make_bus
from app.services.notifier import DiscordNotifier


def create_app(settings: Settings | None = None, *, session_factory=None, bus=None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    if session_factory is None:
        session_factory = make_session_factory(make_engine(settings.database_url))

    app = FastAPI(title="Clipper", docs_url=None, redoc_url=None, dependencies=[Depends(csrf_guard)])
    app.state.settings = settings
    app.state.api_errors = ApiErrors()
    app.state.facecam = FacecamService(settings.facecam_model_path)
    app.add_middleware(ApiErrorMiddleware, errors=app.state.api_errors)
    app.state.session_factory = session_factory
    app.state.bus = bus or make_bus(settings.redis_url)
    app.state.adapters = build_adapters(session_factory, settings)
    app.state.notifier = DiscordNotifier(settings.discord_webhook_url, moments_url=settings.discord_webhook_moments,
                                         clips_url=settings.discord_webhook_clips,
                                         alerts_url=settings.discord_webhook_alerts)
    app.state.vault = Vault(settings.secret_key)
    app.state.twitch_user_auth = (
        TwitchUserAuth(settings.twitch_client_id, settings.twitch_client_secret.get_secret_value())
        if settings.twitch_client_id and settings.twitch_client_secret
        else None
    )
    app.state.youtube_oauth = (
        YouTubeOAuth(settings.youtube_oauth_client_id, settings.youtube_oauth_client_secret.get_secret_value(),
                     settings.dashboard_url.rstrip("/") + "/api/integrations/youtube/callback")
        if settings.youtube_oauth_client_id and settings.youtube_oauth_client_secret
        else None
    )
    app.state.tiktok_oauth = (
        TikTokOAuth(settings.tiktok_client_key, settings.tiktok_client_secret.get_secret_value(), settings.tiktok_redirect_uri)
        if settings.tiktok_client_key and settings.tiktok_client_secret
        else None
    )
    app.state.authenticator = Authenticator(settings)
    app.state.login_limiter = FailureLimiter(limit=5, window=60)

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type"],
        )

    @app.get("/api/health", tags=["system"])
    def liveness():
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(streamers.router)
    app.include_router(system.router)
    app.include_router(moments.router)
    app.include_router(clips.router)
    app.include_router(integrations.router)
    app.include_router(settings_router.router)
    app.include_router(topics.router)
    app.include_router(publications.router)
    return app
