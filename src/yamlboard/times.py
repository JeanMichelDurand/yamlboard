"""Dates and times: ISO-8601 in, UTC inside, ISO-8601 out.

- In: a string must be ISO-8601, ``YYYY-MM-DD`` for a day or ``YYYY-MM-DDTHH:MM[:SS[.ffffff]]`` followed by
  ``Z`` or ``±HH:MM``. A time of day without a zone is rejected: it would mean the server's zone.
- Inside: every timestamp is converted to UTC and handed to the database as a naive UTC value, and every
  session runs with ``TimeZone = 'UTC'`` (``engine.engine_for``), so ``current_date``, ``date_trunc`` and
  ``timestamptz`` columns agree with the values bound. A naive ``datetime`` object is taken as UTC.
- A board may count its days in a zone (``time_zone`` of ``board.yml``): instants stay UTC, and ``wall`` and ``utc`` go from one
  to the clock there and back. A period of a day or longer is named by its first day there, at midnight and with no zone; a
  period of an hour or a minute, by the instant it starts.
- Out: result timestamps are UTC (``to_utc``) and exported as ISO-8601 with ``Z`` (``for_export``).
"""

from __future__ import annotations

import os
import re
import time
from calendar import monthrange
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache, wraps
from itertools import pairwise
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, available_timezones

if TYPE_CHECKING:
    import pandas as pd

from yamlboard.i18n import known, mark, tr

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_TIMESTAMP = re.compile(
    r"(?P<day>\d{4}-\d{2}-\d{2})T(?P<hm>\d{2}:\d{2})(?P<s>:\d{2})?(?:\.(?P<frac>\d{1,6}))?(?P<zone>Z|[+-]\d{2}:\d{2})"
)


class NotISO(ValueError):
    """A string that is not the ISO-8601 date or timestamp expected."""


TODAY_VAR = "YAMLBOARD_TODAY"


def frozen() -> date | None:
    """The day the clock is set to (``--today``, ``$YAMLBOARD_TODAY``), for data that stops on a known day, such
    as an export; None: the real clock. Read on every call, so a test or a run sets it in the environment."""
    raw = os.environ.get(TODAY_VAR, "").strip()
    if not raw:
        return None
    if not is_day(raw):
        raise NotISO(f"{TODAY_VAR}: {raw!r} is not a day (YYYY-MM-DD)")
    return parse_date(raw)


_HELD_DAY: ContextVar[datetime | None] = ContextVar("yamlboard_held_day", default=None)  # ``holding``, of an instant


def today(zone: str | None = None) -> date:
    """Today in UTC, whatever the server's zone, or in ``zone``; the day the clock is set to, if it is."""
    return frozen() or wall(_HELD_DAY.get() or datetime.now(timezone.utc).replace(tzinfo=None), zone).date()


# --- a zone's clock ---------------------------------------------------------

# The years whose clock changes are known one by one: outside them, the nearest offset. Python's list ends in 2037 for most
# zones and goes on by a rule; before 1970 it is not reliable.
FIRST, LAST = datetime(1970, 1, 1), datetime(2038, 1, 1)
# Nearer than this to Python's first and last instants, a time is the same on every clock: 0001-01-01 and 9999-12-31 stand for
# "no start" and "no end", and an hour more is an error.
ENDS = datetime(1, 1, 3), datetime(9999, 12, 30)  # the first is on the clock, the second is not


@lru_cache(maxsize=64)
def known_zone(name: str) -> str | None:
    """The zone of the IANA list that ``name`` names, whatever its case; None: no such one."""
    return next((z for z in available_timezones() if z.lower() == name.strip().lower()), None)


@lru_cache(maxsize=64)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


@lru_cache(maxsize=64)
def changes(zone: str) -> tuple[tuple[datetime, int], ...]:
    """The offsets of ``zone`` in seconds, each with the instant (naive UTC) it starts at, the newest first: what the SQL
    of a period is made of (``Dialect.bucket``), so that a database and Python cannot disagree."""
    def offset(at: datetime) -> int:
        return int(at.replace(tzinfo=timezone.utc).astimezone(_zone(zone)).utcoffset().total_seconds())  # type: ignore[union-attr]

    found, at = [(FIRST, offset(FIRST))], FIRST
    while at < LAST:
        later = at + timedelta(days=1)
        if offset(later) != found[-1][1]:
            before, after = at, later
            while after - before > timedelta(seconds=1):
                middle = before + timedelta(seconds=(after - before) // timedelta(seconds=2))
                before, after = (middle, after) if offset(middle) == found[-1][1] else (before, middle)
            found.append((after, offset(after)))
        at = later
    return tuple(reversed(found))


def _offset(at: datetime, zone: str) -> timedelta:
    return timedelta(seconds=next((s for start, s in changes(zone) if at >= start), changes(zone)[-1][1]))


def wall(at: datetime, zone: str | None) -> datetime:
    """What the clock of ``zone`` shows at an instant (naive UTC), without a zone."""
    return at + _offset(at, zone) if zone and ENDS[0] <= at < ENDS[1] else at


def utc(at: datetime, zone: str | None) -> datetime:
    """The instant (naive UTC) the clock of ``zone`` shows ``at``: the first of the two in the hour that happens twice, and
    the instant of the change when it skips that time, as on the first day of ``ENDS`` east of UTC."""
    if not zone or not ENDS[0] <= at < ENDS[1]:
        return at
    # The offsets that may hold around then; the smallest instant is the first.
    near = {_offset(at + timedelta(days=d), zone) for d in (-1, 0, 1)}
    if found := [at - o for o in near if wall(at - o, zone) == at]:
        return min(found)
    jumps = (ENDS[0], *(start for start, _ in reversed(changes(zone))), ENDS[1])  # at the ends, from one clock to another
    return next(start for start in jumps if wall(start, zone) > at)


def day_start(day: date, zone: str | None) -> datetime:
    """The first instant of a day (naive UTC)."""
    return utc(datetime(day.year, day.month, day.day), zone)


def day_end(day: date, zone: str | None) -> datetime:
    """The first instant after a day (naive UTC); of 9999-12-31, which has no day after, its own last one."""
    return day_start(day + timedelta(days=1), zone) if day < date.max else datetime(9999, 12, 31, 23, 59, 59, 999999)


def place(zone: str | None) -> str:
    """A zone as a label says it: ``New York``; ``UTC`` without one."""
    return zone.rsplit("/", 1)[-1].replace("_", " ") if zone else "UTC"


def on_clock(values: pd.Series, zone: str | None) -> pd.Series:
    """Instants as the clock of ``zone`` shows them, each with its offset; outside ``ENDS``, as they are, without one."""
    import pandas as pd

    ts = pd.to_datetime(values, utc=True)
    if not zone:
        return ts
    if (far := _far(ts)).any():
        return ts.where(~far).dt.tz_convert(_zone(zone)).astype(object).where(~far, ts.dt.tz_localize(None).astype(object))
    return ts.dt.tz_convert(_zone(zone))


def _far(ts: pd.Series) -> pd.Series:
    """Which of these instants are outside ``ENDS``."""
    import pandas as pd

    first, end = (pd.Timestamp(e, tz="UTC") for e in ENDS)
    return (ts < first) | (ts >= end)


def walls(values: pd.Series, zone: str | None) -> pd.Series:
    """``wall`` of a column: what the clock of ``zone`` shows at its instants, without a zone."""
    import pandas as pd

    ts = pd.to_datetime(values, utc=True)
    if not zone:
        return ts.dt.tz_localize(None)
    far = _far(ts)
    return ts.where(~far).dt.tz_convert(_zone(zone)).dt.tz_localize(None).where(~far, ts.dt.tz_localize(None))


def _again(ts: pd.Series, zone: str) -> pd.Series:
    """The offset of the instants whose time the clock of ``zone`` had shown before, an autumn's hour: ``+01:00``; empty for
    the others."""
    import pandas as pd

    out = pd.Series("", ts.index, dtype=object)
    known = ts.dropna()
    if known.empty:
        return out
    first, last = (t.tz_convert(None).to_pydatetime() for t in (known.min(), known.max()))
    found = changes(zone)
    for (start, seconds), (_, before) in pairwise(found):
        if before > seconds and first < start + timedelta(seconds=before - seconds) and start <= last:
            mine = (ts >= pd.Timestamp(start, tz="UTC")) & (ts < pd.Timestamp(start + timedelta(seconds=before - seconds), tz="UTC"))
            sign, minutes = "-" if seconds < 0 else "+", abs(seconds) // 60
            out[mine] = f" {sign}{minutes // 60:02d}:{minutes % 60:02d}"
    return out


def shifts(zone: str | None, grain: Any, first: datetime | None = None,
           last: datetime | None = None) -> tuple[tuple[datetime, int], ...]:
    """What to add to an instant, in seconds, to cut it into periods of ``grain`` as ``zone`` does: ``changes``; of an hour
    or a minute, only what an offset has beyond whole ones, which is nothing in most zones. Empty: nothing to add.
    ``first`` and ``last``: only what instants between them need, a bound left out being open. Nothing outside ``ENDS``: some
    databases stop at the year 9999, and Python at both."""
    if not zone:
        return ()
    size = {"minute": 60, "hour": 3600}.get(getattr(grain, "value", grain))
    known = changes(zone)
    out = [(datetime(1, 1, 1), 0)] if first is None or first < ENDS[0] else []
    ends = (LAST, *(start for start, _ in known))  # each one's, which is the start of the one before it in the list
    held = [c for c, end in zip(known, ends, strict=False)
            if (last is None or c[0] <= last) and (first is None or end > first or c is known[0])]
    for start, seconds in reversed(held or known[-1:]):
        s = seconds % size if size else seconds
        if not out or out[-1][1] != s:
            out.append((ENDS[0] if (start, seconds) == known[-1] else start, s))
    if not any(s for _, s in out):
        return ()
    if (last is None or last >= ENDS[1]) and out[-1][1]:
        out.append((ENDS[1], 0))
    return tuple(reversed(out))


def _shifted(at: datetime, zone: str | None, grain: Any) -> tuple[datetime, timedelta]:
    """An instant as its period is cut from, and what to take from that period's start."""
    found = shifts(zone, grain)
    s = timedelta(seconds=next((s for start, s in found if at >= start), found[-1][1]) if found else 0)
    return at + s, s if getattr(grain, "value", grain) in ("minute", "hour") else timedelta(0)


def is_day(value: Any) -> bool:
    """A calendar day with no time of day: a ``date``, or a ``YYYY-MM-DD`` string."""
    if isinstance(value, datetime):
        return False
    return isinstance(value, date) or (isinstance(value, str) and _DAY.fullmatch(value.strip()) is not None)


def parse_date(value: Any) -> date:
    """A UTC calendar day from a ``date``, a ``datetime`` (converted to UTC first) or ``YYYY-MM-DD``."""
    if isinstance(value, datetime):
        return _utc(value).date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not _DAY.fullmatch(text):
        raise NotISO(f"{value!r} is not an ISO-8601 date (YYYY-MM-DD)")
    return date.fromisoformat(text)


def parse_timestamp(value: Any) -> datetime:
    """A naive UTC ``datetime``: a day is its midnight UTC; a string with a time needs ``Z`` or an offset."""
    if isinstance(value, datetime):
        return _utc(value)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    if _DAY.fullmatch(text):
        return datetime.fromisoformat(text)
    m = _TIMESTAMP.fullmatch(text)
    if not m:
        raise NotISO(f"{value!r} is not an ISO-8601 timestamp with a zone (YYYY-MM-DDTHH:MM:SSZ or ±HH:MM)")
    zone = "+00:00" if m["zone"] == "Z" else m["zone"]
    frac = f".{m['frac'].ljust(6, '0')}" if m["frac"] else ""  # Python 3.10 reads 3 or 6 digits only
    return _utc(datetime.fromisoformat(f"{m['day']}T{m['hm']}{m['s'] or ':00'}{frac}{zone}"))


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def to_utc(df: pd.DataFrame) -> pd.DataFrame:
    """Timestamp columns as UTC: aware ones converted, naive ones (UTC by contract) labelled."""
    import pandas as pd

    out = {}
    for name, col in df.items():
        if isinstance(col.dtype, pd.DatetimeTZDtype):
            out[name] = col.dt.tz_convert("UTC")
        elif pd.api.types.is_datetime64_dtype(col.dtype):
            out[name] = col.dt.tz_localize("UTC")
    return df.assign(**out) if out else df


def iso(value: Any) -> Any:
    """``YYYY-MM-DD`` for a day, ``YYYY-MM-DDTHH:MM:SS[.ffffff]Z`` for a timestamp, anything else unchanged."""
    import pandas as pd

    if value is None or value is pd.NaT or (isinstance(value, float) and pd.isna(value)):
        return value
    if isinstance(value, datetime):
        return _utc(value).isoformat() + "Z"
    if isinstance(value, date):
        return value.isoformat()
    return value


def for_export(df: pd.DataFrame) -> pd.DataFrame:
    """Dates and timestamps as ISO-8601 strings, timestamps in UTC with ``Z``, for CSV and JSON files."""
    import pandas as pd

    out = {}
    for name, col in to_utc(df).items():
        if isinstance(col.dtype, pd.DatetimeTZDtype) or col.dtype == object:
            out[name] = col.map(iso).astype(object).where(col.notna(), None)
    return df.assign(**out) if out else df


_PERIOD_FORMATS = {"minute": "%Y-%m-%d %H:%M", "hour": "%Y-%m-%d %H:00", "day": "%Y-%m-%d", "month": "%Y-%m",
                   "year": "%Y"}


def period_label(values: pd.Series, grain: Any, first_day: int, zone: str | None) -> pd.Series:
    """Each value as the period of ``grain`` it starts (UTC): ``2026-03``, ``2026-W10`` (ISO), ``2026-Q1``… A week that
    starts on another day than Monday (``first_day``: 0) has no such name: its first day, ``2026-03-01``.

    The labels sort in time order as text, so a chart can put the periods on a band axis, one per bar.
    An empty value is ``(empty)``. ``zone``: an hour or a minute is written as the clock there shows it, the second of two
    with its offset, ``2026-10-25 02:00 +01:00``: it still comes after the first, and before 03:00. A day or longer is
    already named there (``period_start``). No default: a call that forgets it would write an hour of UTC, with no error.
    """
    import pandas as pd

    g = getattr(grain, "value", grain)
    ts = pd.to_datetime(values, utc=True)
    if zone and g in ("minute", "hour"):
        out = walls(ts, zone).dt.strftime(_PERIOD_FORMATS["minute"]) + _again(ts, zone)
    elif g == "week" and first_day:
        days, back = ts.dt.normalize(), pd.to_timedelta((ts.dt.weekday - first_day) % 7, unit="D")
        early = days < pd.Timestamp(datetime(1, 1, 1 + first_day), tz="UTC")  # in a week that starts before the year 1
        out = days.where(early, days - back).dt.strftime("%Y-%m-%d")
    elif g == "week":
        iso = ts.dt.isocalendar()
        out = iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)
    elif g == "quarter":
        year, quarter = (n.astype("Int64").astype(str) for n in (ts.dt.year, ts.dt.quarter))  # with an empty date, 2025.0
        out = year + "-Q" + quarter
    else:
        out = ts.dt.strftime(_PERIOD_FORMATS[g])
    return out.where(ts.notna(), "(empty)").astype(object)


GRAINS = ("minute", "hour", "day", "week", "month", "quarter", "year")  # finest first, as ``schema.Grain``
# The most periods a default grain gives: a month by day, a year by week, five years by month.
AUTO_PERIODS = 60


def period_index(value: datetime, grain: Any, first_day: int = 0, zone: str | None = None) -> int:
    """The number of the ``grain`` period that holds ``value`` (naive UTC): consecutive periods differ by one.
    ``first_day``: the week's, 0 (Monday) to 6. ``zone``: whose days, as in every function here."""
    value, _ = _shifted(value, zone, grain)
    g = getattr(grain, "value", grain)
    if g in ("minute", "hour"):
        seconds = (value - datetime(1970, 1, 1)) // timedelta(seconds=1)
        return seconds // (60 if g == "minute" else 3600)
    day = value.toordinal()
    if g == "day":
        return day
    if g == "week":
        return (day - (value.weekday() - first_day) % 7) // 7
    if g == "month":
        return value.year * 12 + value.month - 1
    if g == "quarter":
        return value.year * 4 + (value.month - 1) // 3
    if g == "year":
        return value.year
    raise ValueError(f"unknown grain {g!r}")


def period_start(value: datetime, grain: Any, first_day: int = 0, zone: str | None = None) -> datetime:
    """The start of the ``grain`` period that holds ``value`` (naive UTC), as ``Dialect.bucket`` gives it: a week starts
    on ``first_day``, 0 (Monday, as ISO's and ``date_trunc``'s) to 6. In a ``zone``, that of a day or longer is its first day
    there, at midnight and without a zone; that of an hour or a minute stays an instant."""
    value, back = _shifted(value, zone, grain)
    return _period_start(value, grain, first_day) - back


def _period_start(value: datetime, grain: Any, first_day: int) -> datetime:
    g = getattr(grain, "value", grain)
    if g == "minute":
        return value.replace(second=0, microsecond=0)
    if g == "hour":
        return value.replace(minute=0, second=0, microsecond=0)
    day = datetime(value.year, value.month, value.day)
    if g == "day":
        return day
    if g == "week":
        if day < datetime(1, 1, 1 + first_day):
            return datetime(1, 1, 1)  # in a week that starts before the year 1: as ``Dialect.bucket``
        return day - timedelta(days=(value.weekday() - first_day) % 7)
    if g == "month":
        return day.replace(day=1)
    if g == "quarter":
        return day.replace(month=(value.month - 1) // 3 * 3 + 1, day=1)
    if g == "year":
        return day.replace(month=1, day=1)
    raise ValueError(f"unknown grain {g!r}")


_FREQ = {"minute": "min", "hour": "h", "day": "D", "week": "7D", "month": "MS", "quarter": "QS", "year": "YS"}


def period_starts(first: datetime, last: datetime, grain: Any, first_day: int = 0, zone: str | None = None) -> list[datetime]:
    """The start of every ``grain`` period the instants from ``first`` to ``last`` (naive UTC) touch, in order."""
    import pandas as pd

    g = getattr(grain, "value", grain)
    if last < first:
        return []
    start = period_start(first, g, first_day, zone)
    if g == "hour" and shifts(zone, g):  # an offset of half an hour, which may change by half an hour: Lord Howe's
        steps = pd.date_range(start, last, freq="15min")
        return list(dict.fromkeys(period_start(t.to_pydatetime(), g, first_day, zone) for t in steps))
    until = last if g in ("minute", "hour") else wall(last, zone)
    return [t.to_pydatetime() for t in pd.date_range(start, until, freq=_FREQ[g])]


def period_count(first: datetime, last: datetime, grain: Any, first_day: int = 0, zone: str | None = None) -> int:
    """How many ``grain`` periods the instants from ``first`` to ``last`` (both included) touch."""
    return period_index(last, grain, first_day, zone) - period_index(first, grain, first_day, zone) + 1


def auto_grain(first: datetime, last: datetime, grains: Iterable[Any], first_day: int = 0, zone: str | None = None) -> Any:
    """The finest of ``grains`` that cuts ``first``..``last`` into at most ``AUTO_PERIODS`` periods, else the
    coarsest. Returns the item of ``grains`` itself (a ``Grain`` or its name)."""
    ordered = sorted(grains, key=lambda g: GRAINS.index(getattr(g, "value", g)))
    if not ordered:
        raise ValueError("no grain to choose from")
    return next((g for g in ordered if period_count(first, last, g, first_day, zone) <= AUTO_PERIODS), ordered[-1])


# Periods of now: the UI keeps the name and resolves it on every run (``period_bounds``), so a period
# picked an hour ago still ends now. Two dates would go stale.
PERIODS: dict[str, tuple[str, dict[str, int]]] = {  # its label, and how long it is (a pandas DateOffset)
    "last_hour": (mark("Last hour"), {"hours": 1}),
    "yesterday": (mark("Yesterday"), {}),
    "last_day": (mark("Since yesterday"), {"days": 1}),
    "last_7_days": (mark("Last 7 days"), {"days": 7}),
    "this_month": (mark("This month"), {}),
    "last_month": (mark("One month to today"), {"months": 1}),
    "last_3_months": (mark("Last 3 months"), {"months": 3}),
    "this_year": (mark("This year"), {}),
    "last_year": (mark("Last 12 months"), {"years": 1}),
}
# Those of the calendar, whole, from their first day to their last one, today over or not: a number of this month is then
# compared with the same part of the month before (``kpi``). The others end now.
CALENDAR = ("yesterday", "this_month", "this_year")
DAY_PERIODS = tuple(p for p in PERIODS if p != "last_hour")  # a date parameter has no hour


def period_name(name: str) -> str:
    """``Last 7 days``."""
    return known(PERIODS[name][0])


def now(zone: str | None = None) -> datetime:
    """Now in UTC, naive, to the minute: the queries of one minute share their binds, and their cache. With the
    clock set to a day, that day's last minute, ``zone``'s, the same all day: every period ends then."""
    if day := frozen():
        return utc(datetime(day.year, day.month, day.day, 23, 59), zone)
    return datetime.now(timezone.utc).replace(tzinfo=None, second=0, microsecond=0)


_HELD: ContextVar[Callable[[], datetime | None] | None] = ContextVar("yamlboard_held_now", default=None)


@contextmanager
def holding(at: Callable[[], datetime | None] | datetime | None) -> Iterator[None]:
    """In the block, in this thread, the periods that end now end at ``at``, naive UTC: a page of a report with a version, whose
    statement would else change every minute. A function is asked only if a period needs it. None, its answer too: the real clock.
    Of an instant, the day is today too: a page that stays as it was asked for does past midnight."""
    token, of_day = _HELD.set(at if callable(at) else lambda: at), _HELD_DAY.set(None if callable(at) else at)
    try:
        yield
    finally:
        _HELD.reset(token)
        _HELD_DAY.reset(of_day)


def held() -> datetime | None:
    """The instant that ``holding`` gave; None: the real clock."""
    at = None if frozen() else _HELD.get()
    return at() if at else None


def still(fn: Callable[..., Any]) -> Callable[..., Any]:
    """``fn``, which runs later and in another thread, with the periods as they are here: a download has those of its page."""
    at = held()

    @wraps(fn)
    def run(*args: Any, **more: Any) -> Any:
        with holding(at):
            return fn(*args, **more)

    return run


def since_the_minute() -> timedelta:
    """What ``now`` leaves out: the seconds since its minute began, rounded up. None when the clock is set."""
    if frozen() or held():
        return timedelta()
    late = datetime.now(timezone.utc).replace(tzinfo=None) - now()
    whole = timedelta(seconds=late // timedelta(seconds=1) + 1)
    return whole if timedelta() < whole <= timedelta(minutes=1) else timedelta()


def period_now(zone: str | None = None) -> datetime:
    """``now``, or the instant that stands for it (``holding``): where a period ends."""
    return held() or now(zone)


def as_of(when: float | None, zone: str | None = None) -> str:
    """``as of 14:32 UTC``, with its day when that is not today: when a result was read from the database, in seconds
    since the epoch. Empty without one. The real clock's, whatever day the board's is set to. ``zone``: the board's,
    ``as of 09:32 New York``."""
    if not when:
        return ""
    at, current = (datetime.fromtimestamp(t, _zone(zone) if zone else timezone.utc) for t in (when, time.time()))
    return tr("as of {time} {zone}", zone=place(zone), time=f"{at:%H:%M}" if at.date() == current.date() else f"{at:%Y-%m-%d %H:%M}")


def checked(read: float | None, data_at: date | datetime | None, until: float | None, zone: str | None = None) -> str:
    """``as_of``, and until when the board knows that there was no newer data (``until``; None: there is some). ``data_at``: the age
    that the data says of itself, a day or an instant, in place of when it was read."""
    if not read:
        return ""
    tz = _zone(zone) if zone else timezone.utc
    today = datetime.fromtimestamp(time.time(), tz).date()

    def said(at: datetime) -> str:
        return f"{at:%H:%M}" if at.date() == today else f"{at:%Y-%m-%d %H:%M}"

    first = as_of(read, zone)
    if isinstance(data_at, datetime):
        at = (data_at if data_at.tzinfo else data_at.replace(tzinfo=timezone.utc)).astimezone(tz)
        first = tr("data of {time} {zone}", zone=place(zone), time=said(at))
    elif data_at is not None:
        first = tr("data of {day}", day=data_at.isoformat())
    if until is None:
        return tr("{read}, newer data is there", read=first)
    return tr("{read}, no newer data at {time}", read=first, time=said(datetime.fromtimestamp(until, tz)))


def oldest(ages: Iterable[date | datetime], zone: str | None = None) -> date | datetime:
    """Of the ages that data says of itself, days and instants: a day counts from its first instant."""
    def began(at: date | datetime) -> datetime:
        at = at if isinstance(at, datetime) else day_start(at, zone)
        return at if at.tzinfo else at.replace(tzinfo=timezone.utc)

    return min(ages, key=began)


_TICK = timedelta(microseconds=1)  # what the last instant of a period is before the next one


def _calendar(name: str, today: date) -> tuple[date, date]:
    """The first and the last day of a period of ``CALENDAR``."""
    if name == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    if name == "this_year":
        return date(today.year, 1, 1), date(today.year, 12, 31)
    return today.replace(day=1), today.replace(day=monthrange(today.year, today.month)[1])


def period_bounds(name: str, days: bool, at: datetime | None = None, zone: str | None = None,
                  local: bool = False) -> tuple[Any, Any]:
    """The start and end of a period ending ``at`` (default: ``period_now()``), or of one of ``CALENDAR`` around it.

    ``days``: for date parameters, the start's day to today; else two naive UTC instants. In a ``zone``, days are counted
    there: *last 7 days* starts at the same time of its clock. ``local``: two times of that clock in place of instants, for a
    column that holds them.
    """
    import pandas as pd

    end = at or period_now(zone)
    if not days and not local and name == "last_hour":
        return end - timedelta(hours=1), end
    there = wall(end, zone)
    if name in CALENDAR:
        first, last = _calendar(name, there.date())
        if days:
            return first, last
        start, after = (datetime(d.year, d.month, d.day) for d in (first, last + timedelta(days=1)))
        return (start, after - _TICK) if local else (utc(start, zone), utc(after, zone) - _TICK)
    start = (pd.Timestamp(there) - pd.DateOffset(**PERIODS[name][1])).to_pydatetime()
    if days:
        return start.date(), there.date()
    return (start, there) if local else (utc(start, zone), end)
