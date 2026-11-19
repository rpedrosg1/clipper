"""M11: one switch that pauses every recording. Each streamer's own choices are never touched."""

from datetime import datetime

from sqlalchemy.orm import Session

from app.models import SystemConfiguration

PAUSE_KEY = "recording:paused"


def load_pause(session: Session) -> dict:
    row = session.get(SystemConfiguration, PAUSE_KEY)
    value = row.value if row else {}
    paused = bool(value.get("paused"))
    return {"paused": paused, "since": value.get("since") if paused else None}


def save_pause(session: Session, paused: bool, now: datetime) -> dict:
    value = {"paused": paused, "since": now.isoformat() if paused else None}
    row = session.get(SystemConfiguration, PAUSE_KEY)
    if row is None:
        session.add(SystemConfiguration(key=PAUSE_KEY, value=value))
    else:
        row.value = value
    return value
