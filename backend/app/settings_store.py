"""Settings editable in the dashboard (stored in system_configuration), on top of the .env defaults.

Detection: threshold, signal weights and chat offset. The detector re-reads them every tick, so a
change applies within seconds without restarting anything.
"""

from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.models import SystemConfiguration

DETECTION_KEY = "settings:detection"
SIGNALS = ("chat_rate", "audio_loudness", "reaction_rate")


class Weights(BaseModel):
    chat_rate: float = Field(ge=0, le=1)
    audio_loudness: float = Field(ge=0, le=1)
    reaction_rate: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _not_all_zero(self):
        if self.chat_rate + self.audio_loudness + self.reaction_rate <= 0:
            raise ValueError("Pelo menos um sinal tem de ter peso maior que 0")
        return self


class DetectionSettings(BaseModel):
    engagement_threshold: float = Field(ge=0.05, le=0.95)
    weights: Weights
    chat_offset_seconds: int = Field(default=0, ge=-30, le=30)


def detection_defaults(settings) -> DetectionSettings:
    return DetectionSettings(
        engagement_threshold=settings.detection_engagement_threshold,
        weights=Weights(chat_rate=settings.detection_weight_chat, audio_loudness=settings.detection_weight_audio,
                        reaction_rate=settings.detection_weight_emotes),
        chat_offset_seconds=settings.detection_chat_offset_seconds,
    )


def load_detection(session: Session, settings=None) -> DetectionSettings | None:
    """Saved settings; falls back to the .env defaults when `settings` is given."""
    row = session.get(SystemConfiguration, DETECTION_KEY)
    if row:
        return DetectionSettings.model_validate(row.value)
    return detection_defaults(settings) if settings is not None else None


def save_detection(session: Session, value: DetectionSettings) -> None:
    row = session.get(SystemConfiguration, DETECTION_KEY)
    if row:
        row.value = value.model_dump()
    else:
        session.add(SystemConfiguration(key=DETECTION_KEY, value=value.model_dump()))
