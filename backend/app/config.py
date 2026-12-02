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
    discord_webhook_url: str | None = None      # general: streams started/ended, recordings started
    discord_webhook_moments: str | None = None  # optional channel for detected moments (nothing sent if unset)
    discord_webhook_clips: str | None = None    # optional channel for finished clips (nothing is sent if empty)
    discord_webhook_alerts: str | None = None   # optional channel for failures (falls back to the general one)
    dashboard_url: str = "http://localhost:4200"

    # Monitoring
    monitor_interval_seconds: int = 60
    discovery_interval_seconds: int = 300        # topics: 1 Twitch request per topic per check
    offline_grace_ticks: int = 2
    simulation_enabled: bool = False

    # Recording (rolling buffer; python -m app.recorder)
    recording_buffer_seconds: int = 300          # footage kept per streamer
    recording_max_total_gb: float = 20.0         # hard cap for the whole buffer
    recording_segment_seconds: int = 10
    recording_quality: str = "best"              # Streamlink stream name(s), e.g. "720p60,720p,best"
    recorder_interval_seconds: int = 5
    recording_stall_seconds: int = 60            # no new footage for this long -> restart the process
    recording_fail_after_seconds: int = 300      # no new footage for this long -> FAILED (notified)
    streamlink_path: str = "streamlink"
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"

    # Moment detection (python -m app.detector)
    detection_interval_seconds: int = 5
    detection_before_seconds: int = 40           # clip window before the peak
    detection_after_seconds: int = 15            # clip window after the peak
    detection_min_footage_seconds: int = 40      # a moment with less video than this is dropped (and reported)
    detection_engagement_threshold: float = 0.45
    detection_weight_chat: float = 0.35
    detection_weight_audio: float = 0.4
    detection_weight_emotes: float = 0.25
    detection_audio_lookback_seconds: int = 20   # an audio peak this recent still backs up a chat reaction
    detection_audio_low_db: float = 6.0          # dB above the streamer's usual level where audio starts to count
    detection_audio_high_db: float = 14.0        # ... and where it counts fully
    detection_merge_gap_seconds: int = 30
    detection_chat_wait_seconds: int = 150       # wait this long for chat counts (YouTube chat arrives in batches)
    moments_keep_days: int = 7                  # retention of moment videos
    moments_max_total_gb: float = 10.0
    detection_chat_offset_seconds: int = 0      # chat reacts this many seconds after the video moment

    # Clips (1080x1920 H.264/AAC, made on request from good moments)
    clip_crf: int = 20                           # lower = better quality and bigger files
    clip_preset: str = "medium"                  # x264 preset: slower = smaller files for the same quality
    clip_threads: int = 4
    clip_audio_bitrate: str = "192k"
    clip_background_blur: int = 12               # starting values of each new clip (4-40)
    clip_background_dim: int = 8                 # percent (0-70)
    clip_game_aliases: dict[str, list[str]] = {}  # more short game names for hashtags, as JSON
    facecam_model_path: str = "/srv/models/face_detection_yunet_2023mar.onnx"  # YuNet, MIT (OpenCV Zoo)
    clip_subtitles_enabled: bool = True          # local speech recognition (free; model downloaded once)
    clip_whisper_model: str = "small"
    clips_max_total_gb: float = 20.0             # no new clips above this
    clips_poll_seconds: int = 3
    publish_poll_seconds: int = 10  # publisher: how often it looks for publications the user queued

    # YouTube Data API v3 (API key, public data; https://console.cloud.google.com)
    youtube_api_key: SecretStr | None = None
    youtube_oauth_client_id: str | None = None  # publishing (M8): one Google OAuth client, each channel authorized
    youtube_oauth_client_secret: SecretStr | None = None  # in the dashboard (tokens encrypted in the database)
    tiktok_client_key: str | None = None  # publishing to TikTok drafts (M9): one app, each account authorized in the
    tiktok_client_secret: SecretStr | None = None  # dashboard (tokens encrypted in the database)
    # TikTok only accepts https redirects: a static page (site/tiktok/callback.html on GitHub Pages) passes the answer on
    tiktok_redirect_uri: str = "https://rpedrosg1.github.io/clipper/tiktok/callback.html"
    youtube_poll_seconds: int = 300              # quota: ~1 unit per channel per poll
    youtube_daily_quota: int = 5000              # monitoring; with the chat budget stays under Google's 10,000/day
    youtube_chat_daily_quota: int = 4500         # chat reads cost 5 units each
    youtube_chat_min_poll_seconds: int = 30
    youtube_chat_max_poll_seconds: int = 120

    # Twitch (app access token via client credentials; https://dev.twitch.tv/console)
    twitch_client_id: str | None = None
    twitch_client_secret: SecretStr | None = None

    @field_validator("secret_key")
    @classmethod
    def _secret_long_enough(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError("SECRET_KEY must have at least 32 characters")
        return v

    @field_validator("discord_webhook_url", "discord_webhook_moments", "discord_webhook_clips",
                     "discord_webhook_alerts")
    @classmethod
    def _discord_url(cls, v: str | None, info) -> str | None:
        if not v:
            return None
        if not v.startswith(DISCORD_WEBHOOK_PREFIXES):
            raise ValueError(f"{info.field_name.upper()} must be a discord.com webhook URL")
        return v

    @field_validator("monitor_interval_seconds")
    @classmethod
    def _interval(cls, v: int) -> int:
        if v < 15:
            raise ValueError("MONITOR_INTERVAL_SECONDS must be at least 15")
        return v

    @field_validator("discovery_interval_seconds")
    @classmethod
    def _discovery_interval(cls, v: int) -> int:
        if v < 60:
            raise ValueError("DISCOVERY_INTERVAL_SECONDS must be at least 60")
        return v

    @model_validator(mode="after")
    def _need_a_password(self):
        if not (self.admin_password or self.admin_password_hash):
            raise ValueError("Set ADMIN_PASSWORD or ADMIN_PASSWORD_HASH")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
