"""Topics: keep the most watched live streams of each followed game/category up to date.

Only Twitch for now: Get Streams filtered by game_id returns streams by viewers, descending
(official docs, read 2026-11-17). One request per topic per check.

Never records anyone: auto_add only adds streamers for *monitoring* with permission UNKNOWN;
recording still needs permission GRANTED, given by the user (a click in the Topics page).
"""

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditLog, Streamer, Topic, utcnow

log = logging.getLogger("clipper.discovery")


def twitch_url(login: str) -> str:
    return f"https://twitch.tv/{login}"


def add_streamer_from_entry(session: Session, topic: Topic, entry: dict) -> Streamer:
    """The streamer for a top entry, created (monitoring only) if it is not tracked yet."""
    st = session.scalars(
        select(Streamer).where(Streamer.platform == topic.platform, Streamer.username == entry["login"])
    ).first()
    if st is None:
        st = Streamer(
            platform=topic.platform,
            username=entry["login"],
            display_name=entry.get("name") if (entry.get("name") or "").lower() != entry["login"] else None,
            platform_user_id=entry.get("user_id"),
            stream_url=twitch_url(entry["login"]),
            monitoring_enabled=True,
            discovered_via=topic.name,
        )
        session.add(st)
        session.flush()
    return st


async def refresh_topic(session: Session, topic: Topic, adapter, now: datetime | None = None) -> list[str]:
    """Fetch the topic's current top. Returns the logins added automatically (auto_add)."""
    now = now or utcnow()
    try:
        top = await adapter.top_streams(topic.category_id, first=topic.top_n, language=topic.language)
    except Exception as exc:  # a broken topic must not stop the others
        topic.error = (str(exc) or type(exc).__name__)[:300]
        topic.checked_at = now
        log.warning("topic refresh failed", extra={"topic": topic.name, "error": topic.error})
        return []
    topic.top = [e for e in top if e.get("login")]
    topic.checked_at = now
    topic.error = None
    added: list[str] = []
    if topic.auto_add:
        existing = set(session.scalars(
            select(Streamer.username).where(Streamer.platform == topic.platform,
                                            Streamer.username.in_([e["login"] for e in topic.top]))
        ))
        for entry in topic.top:
            if entry["login"] not in existing:
                st = add_streamer_from_entry(session, topic, entry)
                session.add(AuditLog(actor="system", action="topic.auto_added", entity_type="streamer",
                                     entity_id=str(st.id), details={"topic": topic.name, "username": st.username}))
                added.append(entry["login"])
    return added


class Discovery:
    def __init__(self, session_factory, adapter):
        self.session_factory = session_factory
        self.adapter = adapter

    async def tick(self, now: datetime | None = None) -> None:
        with self.session_factory() as session:
            topics = session.scalars(select(Topic).where(Topic.enabled.is_(True)).order_by(Topic.created_at)).all()
            for topic in topics:
                added = await refresh_topic(session, topic, self.adapter, now)
                if added:
                    log.info("topic streamers added", extra={"topic": topic.name, "added": added})
                session.commit()
