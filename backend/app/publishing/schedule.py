"""Times for scheduled publications: spaced by an interval, only within the allowed hours of the day.

Works on the local clock of the given time zone (12:00 stays 12:00 across daylight saving changes).
"""

from datetime import datetime, time, timedelta


def _fit(t: datetime, window: tuple[time, time] | None) -> datetime:
    """The first moment at or after t that falls inside the allowed hours."""
    if window is None:
        return t
    start, end = window
    if t.time() < start:
        return datetime.combine(t.date(), start, tzinfo=t.tzinfo)
    if t.time() >= end:
        return datetime.combine(t.date() + timedelta(days=1), start, tzinfo=t.tzinfo)
    return t


def spaced_times(start: datetime, count: int, interval: timedelta,
                 window: tuple[time, time] | None = None) -> list[datetime]:
    """`count` times from `start` (aware, in the local zone), `interval` apart, moved into the window when needed."""
    if start.tzinfo is None:
        raise ValueError("start must carry its time zone")
    if window is not None and not window[0] < window[1]:
        raise ValueError("the allowed hours must start before they end")
    times: list[datetime] = []
    t = _fit(start, window)
    for _ in range(count):
        times.append(t)
        t = _fit(t + interval, window)
    return times
