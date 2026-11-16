from functools import lru_cache

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DISCORD_WEBHOOK_PREFIXES = (
    "https://discord.com/api/webhooks/",
    "https://discordapp.com/api/webhooks/",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Infrastructure
    database_url: str = "sqlite:///./dev.db"
    redis_url: str | None = None
    media_dir: str = "./media"
    log_level: str = "INFO"

    # Auth (single user)
    secret_key: str
    admin_username: str = "admin"
    admin_password: str | None = None
    admin_password_hash: str | None = None
    session_hours: int = 12
    cookie_secure: bool = False
    cors_origins: list[str] = []

    # Discord (outgoing webhook only)
    discord_webhook_url: str | None = None
    dashboard_url: str = "http://localhost:4200"

    # Monitoring
    monitor_interval_seconds: int = 60
    offline_grace_ticks: int = 2
    simulation_enabled: bool = False

    # Twitch (app access token via client credentials; https://dev.twitch.tv/console)
    twitch_client_id: str | None = None
    twitch_client_secret: SecretStr | None = None

    @field_validator("secret_key")
    @classmethod
    def _secret_long_enough(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("SECRET_KEY must have at least 32 characters")
        return v

    @field_validator("discord_webhook_url")
    @classmethod
    def _discord_url(cls, v: str | None) -> str | None:
        if not v:
            return None
        if not v.startswith(DISCORD_WEBHOOK_PREFIXES):
            raise ValueError("DISCORD_WEBHOOK_URL must be a discord.com webhook URL")
        return v

    @field_validator("monitor_interval_seconds")
    @classmethod
    def _interval(cls, v: int) -> int:
        if v < 15:
            raise ValueError("MONITOR_INTERVAL_SECONDS must be at least 15")
        return v

    @model_validator(mode="after")
    def _need_a_password(self):
        if not (self.admin_password or self.admin_password_hash):
            raise ValueError("Set ADMIN_PASSWORD or ADMIN_PASSWORD_HASH")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
