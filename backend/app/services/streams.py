from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Livestream, Streamer


def end_stream(s: Session, st: Streamer, now: datetime, reason: str, actor: str = "monitor") -> None:
    """Close the open livestream (if any) and mark the streamer offline."""
    live = s.scalars(
        select(Livestream).where(Livestream.streamer_id == st.id, Livestream.ended_at.is_(None))
    ).first()
    if live is not None:
        live.ended_at = now
        live.ended_reason = reason
    st.is_live = False
    s.add(
        AuditLog(
            actor=actor,
            action="stream.ended",
            entity_type="streamer",
            entity_id=str(st.id),
            details={"username": st.username, "platform": st.platform, "reason": reason},
        )
    )
