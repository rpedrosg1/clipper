"""Per-second chat counts on disk, next to the video buffer: <media>/chat/<streamer_id>/<YYYYmmddTHHMM>.jsonl

One line per second per watched channel, silent seconds included, so "no line" means
"no chat data for that second" (reader not connected), never "nobody wrote anything".
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

_MINUTE = "%Y%m%dT%H%M"


def _minute(at: datetime) -> datetime:
    return at.replace(second=0, microsecond=0)


class ChatStore:
    def __init__(self, root: Path):
        self._root = Path(root)

    def _file(self, channel: str, minute: datetime) -> Path:
        return self._root / channel / f"{minute.astimezone(timezone.utc).strftime(_MINUTE)}.jsonl"

    def write(self, channel: str, rows: list[tuple[datetime, dict]]) -> None:
        by_file: dict[Path, list[str]] = {}
        for at, counts in rows:
            line = json.dumps({"t": int(at.timestamp()), **counts}, separators=(",", ":"))
            by_file.setdefault(self._file(channel, _minute(at)), []).append(line)
        for path, lines in by_file.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as f:
                f.write("\n".join(lines) + "\n")

    def read(self, channel: str, start: datetime, end: datetime) -> dict[datetime, dict]:
        out = {}
        directory = self._root / channel
        if not directory.is_dir():
            return out
        first = _minute(start)
        for path in sorted(directory.glob("*.jsonl")):  # only files that exist, whatever the range
            try:
                minute = datetime.strptime(path.stem, _MINUTE).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            if not (first <= minute < end):
                continue
            for line in path.read_text().splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # torn write
                at = datetime.fromtimestamp(row.pop("t"), timezone.utc)
                if start <= at < end:
                    out[at] = row
        return out

    def latest(self, channel: str) -> datetime | None:
        """The newest second written for this channel, if any."""
        directory = self._root / channel
        if not directory.is_dir():
            return None
        for path in sorted(directory.glob("*.jsonl"), reverse=True):
            for line in reversed(path.read_text().splitlines()):
                try:
                    return datetime.fromtimestamp(json.loads(line)["t"], timezone.utc)
                except (ValueError, KeyError):
                    continue  # torn write
        return None

    def prune(self, keep_seconds: int, now: datetime) -> None:
        cutoff = now - timedelta(seconds=keep_seconds)
        if not self._root.is_dir():
            return
        for d in self._root.iterdir():
            if not d.is_dir():
                continue
            for f in d.glob("*.jsonl"):
                try:
                    minute = datetime.strptime(f.stem, _MINUTE).replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
                if minute + timedelta(minutes=1) <= cutoff:
                    f.unlink(missing_ok=True)
            if not any(d.iterdir()):
                d.rmdir()
