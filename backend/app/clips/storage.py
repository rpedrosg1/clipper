"""Where clip files live, and removing them."""

import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Clip


def clips_dir(media_root) -> Path:
    return Path(media_root) / "clips"


def stored_file(media_root, stored: str | None) -> Path | None:
    """The file a database path points to, only if it really is inside the media folder."""
    if not stored:
        return None
    path = Path(stored).resolve()
    return path if path.is_relative_to(Path(media_root).resolve()) and path.is_file() else None


def remove_clip(session: Session, media_root, clip: Clip) -> None:
    path = stored_file(media_root, clip.video_path)
    if path is not None:
        path.unlink(missing_ok=True)
    session.delete(clip)


def remove_streamer_clips(session: Session, media_root, streamer_id: uuid.UUID) -> None:
    for clip in session.scalars(select(Clip).where(Clip.streamer_id == streamer_id)):
        remove_clip(session, media_root, clip)
