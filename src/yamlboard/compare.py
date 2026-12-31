"""The rows of a report beside those of the question it replaces: what ``yamlboard compare`` says of them.

``read_file`` reads the old tool's CSV or Excel export as it was written; ``match`` pairs its columns with the report's;
``compare`` reads both sides' values by the type the report gives each column, and pairs the rows whatever their order.

Two rules hold everywhere. What can be read two ways (``1.234``, ``03/04/2026``) is asked, never guessed. What was not
compared is said: ``Result.reasons`` is why a result without a difference is not yet "the same".

The report's days, weeks and times are the board's (``board.yml``); ``Reading.zone`` is about the old file alone. See ``_clocks``.

No Streamlit, no database: ``compare_cmd`` runs the queries. openpyxl is imported for an Excel file only.
"""

from __future__ import annotations

import csv
import io
import itertools
import math
import re
import sys
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Context, Decimal, localcontext
from enum import Enum
from pathlib import Path
from typing import Any

from yamlboard import region, times

# Two numbers of which one is a floating-point one are the same to this share of the larger, and the result says so: their sum
# changes in its last digits with the order of the rows (``same_number``).
NOISE = 1e-12
_TRIES = 200  # rows of one key looked through for one within the tolerance: past that, it is said to differ


class CompareError(ValueError):
    """What stops a comparison. ``value``: the text that could not be read, or the names of the old file's columns (its first
    row of data, when it has no line of names); said only where values may be shown."""

    def __init__(self, message: str, value: object = None, then: str = ""):
        super().__init__(message)
        self.value, self.then = value, then

    def said(self, values: bool) -> str:
        found = self.value if isinstance(self.value, tuple) else (self.value,)
        shown = f": {', '.join(map(show, found))}" if values and self.value is not None else ""
        return f"{self}{shown}{'. ' + self.then if self.then else ''}"


class Kind(str, Enum):
    NUMBER = "number"
    DAY = "day"
    INSTANT = "time"
    BOOLEAN = "yes/no"
    TEXT = "text"


@dataclass(frozen=True)
class Column:
    """A column of the report's side. ``called``: the names an old column may have to be this one. ``grain``: the period its
    days start. ``adds_up``: its sum means something. ``local``: the zone whose clock its times are read on, for a field that holds
    those (``local_time``); None: instants in UTC."""

    name: str
    called: tuple[str, ...]
    kind: Kind | None = None  # None: what its values are
    key: bool = False
    grain: str | None = None
    adds_up: bool = True
    local: str | None = None


@dataclass
class Side:
    """Rows as they were read. ``cut``: why some may be missing, None when they are all there. ``file``: from a file, where
    no value and an empty text are written the same. ``lines``: each row's line in it."""

    columns: list[str]
    rows: list[tuple[Any, ...]]
    file: bool = False
    cut: str | None = None
    lines: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Reading:
    """How the old file writes its values. ``decimal`` None: found from the numbers, or asked. ``zone``: that of its times that
    name none, by its name; None: not said."""

    decimal: str | None = None
    date_format: str | None = None
    zone: str | None = None
    empty: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Total:
    column: str
    old: float
    new: float


@dataclass
class Result:
    columns: list[Column]
    old_names: list[str]  # what the old side calls each of ``columns``
    keys: list[int]
    by_key: bool  # the rows are told apart by a key, not by all their values
    old_rows: int
    new_rows: int
    changed: list[tuple[tuple, list[tuple[int, Any, Any]]]] = field(default_factory=list)  # a row's values, the cells that differ
    only_old: list[tuple] = field(default_factory=list)
    only_new: list[tuple] = field(default_factory=list)
    totals: list[Total] = field(default_factory=list)
    repeated: tuple[int, int] = (0, 0)  # keys with several rows, on each side
    tolerated: int = 0
    widest: Any = 0
    rounded: int = 0  # the same but for the last digits of a floating-point number
    rounding: Any = 0
    notes: list[str] = field(default_factory=list)
    unproved: list[str] = field(default_factory=list)
    alone_old: list[tuple[int, str]] = field(default_factory=list)  # the old side's columns without a match, by position
    alone_new: list[str] = field(default_factory=list)
    old_name: str = ""
    clocks: dict[int, str | None] = field(default_factory=dict)  # a column of times: the zone whose clock they are on, None for UTC
    certain: bool = False  # a difference that missing rows do not explain
    float_sums: Decimal | None = None  # every difference looks like that of a sum of floating-point numbers: the tolerance that covers them

    @property
    def differs(self) -> bool:
        return bool(self.changed or self.only_old or self.only_new)

    def reasons(self, names: bool = True) -> list[str]:
        """Why a result without a difference is not proved. ``names`` False: the old side's columns that match nothing by their
        letter, since a file without a line of names shows its first row of data in their place."""
        out = list(self.unproved)
        if self.alone_old and names:
            out.append(f"columns of {self.old_name} without a match in the report: {', '.join(show(n) for _, n in self.alone_old)}")
        elif self.alone_old:
            out.append(f"columns of {self.old_name} without a match in the report: {len(self.alone_old)}, at "
                       f"{', '.join(letter(at) for at, _ in self.alone_old)}. --show 1 prints their names")
        if self.alone_new:
            out.append(f"columns of the report without a match in {self.old_name}: {', '.join(self.alone_new)}")
        return out


def letter(at: int) -> str:
    """The position of a column as a spreadsheet names it: A, B... Z, AA."""
    out, at = "", at + 1
    while at:
        at, rest = divmod(at - 1, 26)
        out = chr(65 + rest) + out
    return out


# --- reading the old file -----------------------------------------------------------------------------------------------

def looks_cut(rows: int) -> bool:
    """Whether ``rows`` is a count that tools stop at: a round number (100, 1,000, 1,500, 10,000, 150,000...), or the last
    row of an Excel sheet. A whole result has one by chance about once in 500."""
    if rows in (65_535, 65_536, 1_048_575, 1_048_576):
        return True
    return rows >= 100 and rows % (100 if rows < 1_000 else 500) == 0


def read_file(path: Path, most: int, sheet: str | None = None) -> Side:
    """The export at ``path``, ``most`` rows at most."""
    kind = path.suffix.lower()
    if kind in (".xlsx", ".xlsm"):
        return _read_excel(path, most, sheet)
    if sheet is not None:
        raise CompareError("--sheet is for an Excel file")
    return _read_csv(path, most)


def _decoded(data: bytes, notes: list[str]) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        notes.append("not UTF-8: read as Windows-1252, check its accents")
        return data.decode("cp1252", "replace")


def _separator(text: str) -> str:
    """The one that cuts the first lines into the most columns, as many on each; else the first line alone."""
    best, found = (False, 0), ","
    for sep in ("\t", ";", "|", ","):
        first = [r for r in itertools.islice(csv.reader(io.StringIO(text, newline=""), delimiter=sep), 50) if r]
        width = len(first[0]) if first else 0
        score = (width > 1 and all(len(r) == width for r in first), width)
        if score > best:
            best, found = score, sep
    return found


def _read_csv(path: Path, most: int) -> Side:
    notes: list[str] = []
    try:
        text = _decoded(path.read_bytes(), notes)
    except (OSError, UnicodeDecodeError) as e:
        raise CompareError(f"{path}: cannot be read: {getattr(e, 'strerror', None) or type(e).__name__}") from None
    if "\0" in text:
        raise CompareError(f"{path}: not a CSV file")
    skipped = 0
    if m := re.match(r"sep=(.)\r?\n", text):  # Excel's own first line
        sep, text, skipped = m[1], text[m.end():], 1
    csv.field_size_limit(min(sys.maxsize, 2**31 - 1))
    try:
        sep = sep if m else _separator(text)
        return _side(path, _csv_rows(text, sep, skipped), most,
                     [f"separator {'tab' if sep == chr(9) else sep}", *notes])
    except csv.Error as e:
        raise CompareError(f"{path}: not a CSV file that can be read: {e}") from None


def _csv_rows(text: str, sep: str, skipped: int) -> Iterator[tuple[int, list[Any]]]:
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep)
    line = 1 + skipped
    for row in reader:
        yield line, row
        line = reader.line_num + 1 + skipped


def _read_excel(path: Path, most: int, sheet: str | None) -> Side:
    from yamlboard import xlsx

    try:
        names = xlsx.sheet_names(str(path))
    except xlsx.XlsxError as e:
        raise CompareError(f"{path}: {e}") from None
    except OSError as e:
        raise CompareError(f"{path}: cannot be read: {e.strerror or type(e).__name__}") from None
    if sheet is not None and sheet not in names:
        raise CompareError(f"{path}: no sheet {sheet!r}: they are {', '.join(names)}")
    import openpyxl

    notes = [f"sheet {sheet or names[0]}"]
    if sheet is None and len(names) > 1:
        notes.append(f"its other sheets were not read: {', '.join(names[1:])}")
    try:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 — openpyxl raises many types on a damaged file
        raise CompareError(f"{path}: not an Excel file that can be read ({type(e).__name__})") from None
    try:
        cells = book[sheet or names[0]]
        if not hasattr(cells, "iter_rows"):
            raise CompareError(f"{path}: the sheet {sheet or names[0]!r} is a chart")
        cells.reset_dimensions()  # some tools write a wrong size, and the rest would be left out
        rows = ((n, _unpadded(r)) for n, r in enumerate(cells.iter_rows(values_only=True), 1))
        return _side(path, rows, most, notes)
    finally:
        book.close()


def _unpadded(row: Sequence[Any]) -> list[Any]:
    """Without the empty cells at its end: a sheet's rows are read each at its own length."""
    out = list(row)
    while out and out[-1] in (None, ""):
        out.pop()
    return out


def _side(path: Path, rows: Iterator[tuple[int, list[Any]]], most: int, notes: list[str]) -> Side:
    excel = path.suffix.lower() in (".xlsx", ".xlsm")
    header = next((r for _, r in rows if any(c not in (None, "") for c in r)), None)
    if header is None:
        raise CompareError(f"{path}: empty, without even the names of its columns")
    names = [" ".join(str(c).split()) if c not in (None, "") else f"(column {i})" for i, c in enumerate(header, 1)]
    if twice := sorted(n for n, k in Counter(names).items() if k > 1):
        raise CompareError(f"{path}: two columns have the same name", twice[0], "Rename one in the file")
    out = Side(names, [], file=True, notes=notes)
    blank, waiting = 0, []
    # Only a line with nothing at all is no row: `,` is one, whose values are all empty. In a file of one column, an empty line may be
    # an empty value: it counts. In a sheet, so does an empty row with others below; those at the end are what a sheet has under it.
    for line, row in _with_gaps(rows, waiting) if excel else rows:
        if not row and not excel and len(names) > 1:
            blank += 1
            continue
        if len(row) < len(names) and (excel or not row):
            row = [*row, *[None] * (len(names) - len(row))]
        if len(row) != len(names):
            raise CompareError(f"{path}: line {line} has {len(row)} values for {len(names)} columns")
        if len(out.rows) == most:
            out.cut = f"only its first {most:,} rows were read"
            break
        out.rows.append(tuple(row))
        out.lines.append(line)
    # `a,b,`: a last separator with nothing after it is no column
    if nothing := [i for i, c in enumerate(header) if c in (None, "") and all(r[i] in (None, "") for r in out.rows)]:
        out.columns = [n for i, n in enumerate(names) if i not in nothing]
        out.rows = [tuple(v for i, v in enumerate(r) if i not in nothing) for r in out.rows]
    if blank:
        notes.append(f"empty lines left out: {blank}")
    if waiting and not out.cut:
        notes.append(f"empty rows at the end left out: {len(waiting)}")
    return out


def _with_gaps(rows: Iterator[tuple[int, list[Any]]], waiting: list[tuple[int, list[Any]]]) -> Iterator[tuple[int, list[Any]]]:
    """A sheet's rows, the empty ones once another follows; ``waiting`` ends with those at the end."""
    for line, row in rows:
        if row:
            yield from waiting
            waiting.clear()
            yield line, row
        else:
            waiting.append((line, row))


# --- values ---------------------------------------------------------------------------------------------------------------

_NUMBER = re.compile(r"([+-]?)([\d.,]*\d[\d.,]*)(e[+-]?\d+)?", re.IGNORECASE)
_GROUPS = re.compile(r"(?<=\d)[\s'’](?=\d{3}(?!\d))")  # 1 234, 1'234; \s holds the no-break spaces
_NOT_FINITE = {"nan": "NaN", "inf": math.inf, "+inf": math.inf, "-inf": -math.inf, "infinity": math.inf, "-infinity": -math.inf}


def _digits(text: str) -> tuple[str, str, str] | None:
    """The sign, digits with their marks, and exponent of a number as people write it: ``(1 234,50)``, ``€12``, ``5 %``."""
    s = "".join(c for c in text.strip().replace("\u2212", "-") if unicodedata.category(c) != "Sc").strip()
    negative = s.startswith("(") and s.endswith(")")
    s = _GROUPS.sub("", (s[1:-1] if negative else s).strip().removesuffix("%").strip())
    s = re.sub(r"^([+-])\s+", r"\1", s)
    m = _NUMBER.fullmatch(s)
    if not m or (negative and m[1]):
        return None
    return "-" if negative else m[1], m[2], m[3] or ""


def decimal_mark(text: str) -> str | None:
    """What a number's text says of the decimal mark: ``.``, ``,``, ``?`` when it can be read both ways, None when it has
    no mark."""
    parts = _digits(text)
    if parts is None:
        return None
    _, body, exponent = parts
    marks = [c for c in body if c in ".,"]
    if not marks:
        return None
    other = "," if marks[-1] == "." else "."
    if other in marks:
        return marks[-1]
    if len(marks) > 1:
        return other
    whole, _, rest = body.partition(marks[0])
    if exponent or len(rest) != 3 or not 1 <= len(whole) <= 3 or whole.startswith("0"):
        return marks[0]
    return "?"


def number(text: str, decimal: str) -> int | float | Decimal | str | None:
    """A number's text with this decimal mark; None when it is not one."""
    if (special := _NOT_FINITE.get(text.strip().lower())) is not None:
        return special
    parts = _digits(text)
    if parts is None:
        return None
    sign, body, exponent = parts
    group = "," if decimal == "." else "."
    whole, _, rest = body.partition(decimal)
    if group in rest or decimal in rest:
        return None
    if group in whole:
        if not re.fullmatch(rf"\d{{1,3}}(?:\{group}\d{{2,3}})*\{group}\d{{3}}", whole):
            return None
        whole = whole.replace(group, "")
    try:
        return _plain_number(Decimal(f"{sign}{whole or '0'}.{rest or '0'}{exponent}"))
    except ArithmeticError:  # an exponent past what a decimal holds
        return None


def _plain_number(v: Any) -> int | float | Decimal | str:
    """An int when it is whole, whatever type the driver gave: 3.0 and 3 are one value. A decimal stays one, exact. ``NaN`` is a
    text, equal to itself."""
    if isinstance(v, int):
        return int(v)
    if isinstance(v, Decimal):
        if v.is_nan():
            return "NaN"
        if v.is_infinite():
            return float(v)
        return int(v) if v.adjusted() < 400 and v == v.to_integral_value() else v
    v = float(v)
    if math.isnan(v):
        return "NaN"
    return int(v) if v.is_integer() else v


_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?\s*(Z|UTC|[+-]\d{2}(?::?\d{2})?)?)?",
                  re.IGNORECASE)
_PERIOD = re.compile(r"(\d{4})(?:-(\d{2})|-?W(\d{2})|[- ]?Q([1-4]))?|Q([1-4])[- ](\d{4})", re.IGNORECASE)


def _iso(text: str) -> date | datetime | None:
    m = _ISO.fullmatch(text)
    if not m:
        return None
    try:
        day = date(int(m[1]), int(m[2]), int(m[3]))
        if m[4] is None:
            return day
        at = datetime(day.year, day.month, day.day, int(m[4]), int(m[5]), int(m[6] or 0), int((m[7] or "0")[:6].ljust(6, "0")))
        if not (z := m[8]):
            return at
        if z.upper() in ("Z", "UTC"):
            return at.replace(tzinfo=timezone.utc)
        away = timedelta(hours=int(z[1:3]), minutes=int(z[-2:]) if len(z) > 3 else 0)
        return at.replace(tzinfo=timezone(-away if z[0] == "-" else away))
    except ValueError:
        return None


def _period(text: str, grain: str) -> date | None:
    """The first day of a period named as such, ``2026-03``, ``2026-W10``, ``Q1 2026``, ``2026``, when the report groups by it."""
    m = _PERIOD.fullmatch(text)
    if not m:
        return None
    year = int(m[1] or m[6])
    try:
        if m[2]:
            return date(year, int(m[2]), 1) if grain == "month" else None
        if m[3]:
            return date.fromisocalendar(year, int(m[3]), 1) if grain == "week" else None
        if quarter := m[4] or m[5]:
            return date(year, int(quarter) * 3 - 2, 1) if grain == "quarter" else None
        return date(year, 1, 1) if grain == "year" else None
    except ValueError:
        return None


_TRUE, _FALSE = {"true", "t", "yes", "y", "1"}, {"false", "f", "no", "n", "0"}


def value(kind: Kind, raw: Any, how: Reading, grain: str | None = None) -> Any:
    """``raw`` as it is compared; ``ValueError`` when it is not of that kind. Never called on an empty one."""
    if kind is Kind.NUMBER:
        if isinstance(raw, str):
            if (found := number(raw, how.decimal or ".")) is None:
                raise ValueError("a number")
            return found
        if isinstance(raw, bool | int | float | Decimal):
            return _plain_number(raw)
        raise ValueError("a number")
    if kind in (Kind.DAY, Kind.INSTANT):
        return _when(kind, raw, how, grain)
    if kind is Kind.BOOLEAN:
        if isinstance(raw, bytes):  # MySQL's bit(1)
            return any(raw)
        said = str(_plain_number(raw) if isinstance(raw, float | Decimal) else raw).strip().lower()
        if said not in _TRUE | _FALSE:
            raise ValueError("yes or no")
        return said in _TRUE
    if isinstance(raw, str):
        return raw
    if isinstance(raw, bool):
        return str(raw).lower()
    if isinstance(raw, int | float | Decimal):
        return str(_plain_number(raw))
    if isinstance(raw, date):  # a datetime too
        return raw.isoformat()
    return raw.hex() if isinstance(raw, bytes) else str(raw)


def _when(kind: Kind, raw: Any, how: Reading, grain: str | None) -> date | datetime:
    found = raw if isinstance(raw, date) else None
    if isinstance(raw, str):
        text = raw.strip()
        if how.date_format:
            try:
                found = datetime.strptime(text, how.date_format)  # noqa: DTZ007 — `how.zone` is its zone
            except ValueError:
                found = None
        found = found or _iso(text) or (_period(text, grain) if grain and kind is Kind.DAY else None)
    if found is None:
        raise ValueError("a date" if kind is Kind.DAY else "a time")
    if kind is Kind.DAY:
        if not isinstance(found, datetime):
            return found
        # The day as it is written: midnight in Paris is that day in Paris. Written in UTC, it takes --timezone to be one.
        for at in (found, times.wall(_utc(found), how.zone) if found.tzinfo else found):
            if at.time() == time.min:
                return at.date()
        return found.replace(tzinfo=None)  # with a time of day, it is no day: it differs from all of them
    if not isinstance(found, datetime):
        found = datetime(found.year, found.month, found.day)
    return found  # with its offset, if it has one: ``_clocks`` makes one clock of a column's


def _utc(at: datetime) -> datetime:
    """An instant as naive UTC; without an offset, as it is."""
    if at.tzinfo is None:
        return at
    try:
        return at.astimezone(timezone.utc).replace(tzinfo=None)
    except OverflowError:  # year 1 or 9999, as "no end"
        return at.replace(tzinfo=None)


def _clocks(columns: list[Column], a: list[tuple], b: list[tuple], file: bool, zone: str | None, out: Result) -> None:
    """The times of each column on one clock, on both sides; ``out.clocks`` says which.

    Instants in UTC, unless one side has only what a clock showed. An old file whose times name no zone, with ``--timezone``: the
    report's are put on that clock, since in the hour it repeats in autumn the file does not say which of the two it means. A
    ``local_time`` field: the file's are put on the board's clock, or compared as they are written when nothing says their zone."""
    for i, c in enumerate(columns):
        if c.kind is not Kind.INSTANT:
            continue
        named = file and any(r[i] is not None and r[i].tzinfo is not None for r in a)
        old, new, clock = _utc, _utc, c.local
        if named or (file and zone and (c.local or zone in region.UTC_NAMES)):
            old = lambda v, to=c.local: times.wall(_utc(v) if v.tzinfo else times.utc(v, zone), to)
        elif file and zone:
            new, clock = lambda v: times.wall(_utc(v), zone), zone
        for rows, on in ((a, old), (b, new)):
            rows[:] = [(*r[:i], None if r[i] is None else on(r[i]), *r[i + 1:]) for r in rows]
        out.clocks[i] = clock
        if clock:
            out.notes.append(f"{c.name}: times compared on the clock of {clock}; the hour it repeats in autumn is one hour there")
        if file and not named and not zone:
            out.notes.append(f"{c.name}: the times of the file name no zone: " + (
                "compared as they are written, with those of a `local_time` field. --timezone says another zone" if c.local else
                "read in UTC. --timezone says another zone"))


def _kind_of(values: Iterable[Any]) -> Kind:
    """What a column of texts holds: a draft types every column as text until someone says better."""
    kinds = {Kind.TEXT if isinstance(v, bool) else Kind.NUMBER if isinstance(v, int | float | Decimal) else
             Kind.INSTANT if isinstance(v, datetime) else Kind.DAY if isinstance(v, date) else Kind.TEXT for v in values}
    return kinds.pop() if len(kinds) == 1 else Kind.TEXT


def _find_decimal(old: Side, places: Sequence[int], how: Reading) -> str | None:
    """The decimal mark of the file, from every number it shows; None when none has one."""
    seen: dict[str, tuple[str, str]] = {}
    for at in places:
        for row in old.rows:
            text = row[at]
            if isinstance(text, str) and text.strip() not in how.empty and (mark := decimal_mark(text)):
                seen.setdefault(mark, (old.columns[at], text))
        if "." in seen and "," in seen:
            raise CompareError(f"the numbers of {seen['.'][0]} and {seen[','][0]} do not write decimals the same way",
                               f"{seen['.'][1]} and {seen[','][1]}", "Say which mark is the decimal one: --decimal . or --decimal ,")
    if "." in seen or "," in seen:
        return "." if "." in seen else ","
    if "?" in seen:
        raise CompareError(f"{seen['?'][0]} holds a number that can be read two ways, in thousands or with three decimals",
                           seen["?"][1], "Say which mark is the decimal one: --decimal . or --decimal ,")
    return None


def show(v: Any) -> str:
    """A value for the terminal: on one line, nothing in it that the terminal would obey."""
    if v is None:
        return "(empty)"
    text = str(v) if not isinstance(v, datetime) else v.isoformat(" ")
    if isinstance(v, str) and (text != text.strip() or not text):
        text = f'"{text}"'
    text = "".join(c if c.isprintable() else c.encode("unicode_escape", "backslashreplace").decode("ascii") for c in text)
    return text if len(text) <= 80 else text[:77] + "..."


# --- columns --------------------------------------------------------------------------------------------------------------

def plain(name: str) -> str:
    """A column's name without what tools change in it: capitals, spaces, underscores, punctuation."""
    return " ".join(re.sub(r"[\W_]+", " ", name.casefold()).split())


def match(old: Sequence[str], new: Sequence[Column], renamed: Mapping[str, str]) -> dict[int, int]:
    """The new column of each old one, by position. A name is taken only when one column on each side answers to it."""
    out: dict[int, int] = {}
    names = [c.name for c in new]
    for before, after in renamed.items():
        for name, there, where in ((before, old, "the old side"), (after, names, "the report's result")):
            if name not in there:
                raise CompareError(f"--column {before}={after}: no column {name!r} in {where}. Its columns", tuple(there))
        if names.index(after) in out.values():
            raise CompareError(f"--column: {after!r} is given twice")
        out[list(old).index(before)] = names.index(after)
    tests = (lambda o, c: o == c.name, lambda o, c: plain(o) == plain(c.name) != "",
             lambda o, c: plain(o) != "" and plain(o) in map(plain, c.called))
    for same in tests:
        found = [(i, j) for i, o in enumerate(old) for j, c in enumerate(new)
                 if i not in out and j not in out.values() and same(o, c)]
        olds, news = Counter(i for i, _ in found), Counter(j for _, j in found)
        out |= {i: j for i, j in found if olds[i] == news[j] == 1}
    return dict(sorted(out.items()))


# --- the comparison -------------------------------------------------------------------------------------------------------

def _typed(side: Side, name: str, places: Sequence[int], columns: Sequence[Column], how: Reading, loose: bool) -> list[tuple]:
    out = []
    for n, row in enumerate(side.rows):
        values = []
        for at, column in zip(places, columns, strict=True):
            raw = row[at]
            blank = raw is None or (isinstance(raw, str) and (
                raw.strip() in how.empty or (not raw.strip() if column.kind is not Kind.TEXT else loose and raw == "")))
            try:
                values.append(None if blank else value(column.kind or Kind.TEXT, raw, how, column.grain))
            except ValueError as e:
                line = f", line {side.lines[n]}" if side.lines else ""
                then = "" if not side.file else (
                    "Say how the file writes its dates, as --date-format '%d/%m/%Y'. " if column.kind in (Kind.DAY, Kind.INSTANT)
                    else "") + "--empty TEXT reads a text as no value; a line of totals is to be taken out of the file"
                raise CompareError(f"{name}{line}, column {side.columns[at]}: not {e}", raw, then) from None
        out.append(tuple(values))
    return out


def _exact(v: Any) -> Decimal:
    """A number as it is written: 0.1 is 0.1, not the binary fraction nearest to it."""
    return Decimal(repr(v)) if isinstance(v, float) else Decimal(v)


def gap(a: Any, b: Any) -> Decimal | None:
    """How far apart two numbers are, as people subtract; None when one is empty or not finite."""
    if any(v is None or isinstance(v, str) or (isinstance(v, float) and math.isinf(v)) for v in (a, b)):
        return None
    try:
        with localcontext(Context(prec=100)):
            return abs(_exact(a) - _exact(b))
    except ArithmeticError:  # 1e5000000
        return None


def difference(old: Any, new: Any) -> Any:
    """``new - old``, 10.1 - 10 = 0.1; None as ``gap``'s."""
    apart = gap(old, new)
    return None if apart is None else _plain_number(apart if new >= old else -apart)


def _figures(v: Any) -> int:
    """How many significant digits a number is written with."""
    return len(_exact(v).normalize(Context(prec=1000)).as_tuple().digits)


def _to_15(v: Any) -> Decimal:
    return _exact(v).normalize(Context(prec=15))


def _through_a_float(old: Any, new: Any) -> bool:
    """Whether ``old``, of a file, is what a program that counts in floating-point numbers writes for ``new``, an exact number.

    One of up to 15 digits comes back with a tail (12345.670000000002 for 12345.67); a longer one within a few steps of
    its nearest float (3426.0284248424843 for 3426.0284248424842484), or cut to 15 digits. Anything from a thousandth up is a difference: a cent of a large amount is one."""
    if not (apart := gap(old, new)) or apart >= Decimal("0.001"):
        return False
    if _figures(new) <= 15:
        return 16 <= _figures(old) <= 17 and _to_15(old) == _exact(new)
    near = float(new)
    return _exact(old) in (_to_15(new), Decimal(f"{near:.15g}")) or (16 <= _figures(old) <= 17 and apart <= 4 * Decimal(math.ulp(near)))


def same_number(a: Any, b: Any, tolerance: float = 0.0, file: bool = False) -> str | None:
    """How two numbers, the old one first, are the same: ``""``, as they are written; ``rounded``, but for the last digits of a floating-point number;
    ``tolerance``. None: they are not.

    A floating-point number holds 15 digits, and a sum of them is a little off. So two of them, or one beside a decimal, are the same
    to 15 digits, and to ``NOISE`` with a word on it. Two decimals or whole numbers are compared digit by digit, but for one of a
    ``file`` that passed through a floating-point number on its way there (``_through_a_float``)."""
    if a == b:
        return ""
    if (apart := gap(a, b)) is None:
        return None
    if isinstance(a, float) or isinstance(b, float):
        if _to_15(a) == _to_15(b):
            return "" if all(isinstance(v, float) or _figures(v) <= 15 for v in (a, b)) else "rounded"
        noise = Decimal(repr(NOISE)) * max(abs(_exact(a)), abs(_exact(b)))
        if apart <= noise:
            return "rounded"
    else:
        noise = Decimal(0)
        if file and _through_a_float(a, b):
            return "rounded"
    return "tolerance" if tolerance and apart <= Decimal(repr(tolerance)) + noise else None


def _equal(kind: Kind | None, a: Any, b: Any, tolerance: float, file: bool) -> bool:
    if a == b:
        return type(a) is type(b) or kind is Kind.NUMBER
    return kind is Kind.NUMBER and same_number(a, b, tolerance, file) is not None


def _as_floats(columns: Sequence[Column], a: list[tuple], b: list[tuple]) -> None:
    """In a column where either side has floating-point numbers, a decimal that one of them can write is that one."""
    def of(v: Any) -> Any:
        if not isinstance(v, Decimal) or _figures(v) > 17:
            return v
        near = float(v)
        return v if math.isinf(near) or not near else near

    for i, c in enumerate(columns):
        if c.kind is Kind.NUMBER and any(isinstance(r[i], float) and not math.isinf(r[i]) for rows in (a, b) for r in rows):
            for rows in (a, b):
                rows[:] = [(*r[:i], of(r[i]), *r[i + 1:]) for r in rows]


def _key_value(v: Any) -> Any:
    """What rows are put together by: near enough, since ``_Pairs`` then compares the key's columns too."""
    return float(f"{float(v):.12g}") if isinstance(v, float | Decimal) else v


def _order(row: tuple) -> tuple:
    """Rows of any types, the empty values last."""
    return tuple((v is None, isinstance(v, str), type(v).__name__ if not isinstance(v, int | float | Decimal) else "", v if v is not None else 0)
                 for v in row)


class _Pairs:
    """The rows of one key on each side, paired whatever their order."""

    def __init__(self, columns: Sequence[Column], tolerance: float, file: bool):
        self.kinds = [c.kind for c in columns]
        self.numbers = [i for i, k in enumerate(self.kinds) if k is Kind.NUMBER]
        self.tolerance, self.file = tolerance, file
        self.seen = {"rounded": [0, 0], "tolerance": [0, 0]}  # how many numbers, and by how much at most

    def differ(self, a: tuple, b: tuple) -> list[tuple[int, Any, Any]]:
        return [(i, x, y) for i, (k, x, y) in enumerate(zip(self.kinds, a, b, strict=True))
                if not _equal(k, x, y, self.tolerance, self.file)]

    def note(self, a: tuple, b: tuple) -> None:
        for i in self.numbers:
            if a[i] != b[i] and (how := same_number(a[i], b[i], self.tolerance, self.file)):
                self.seen[how] = [self.seen[how][0] + 1, max(self.seen[how][1], gap(a[i], b[i]))]  # type: ignore[type-var]

    def left(self, old: list[tuple], new: list[tuple]) -> tuple[list[tuple], list[tuple]]:
        """What finds no equal on the other side: the identical ones go first, then those within the tolerance."""
        both = Counter(old) & Counter(new)
        rest = []
        for rows in (old, new):
            taken, kept = Counter(both), []
            for r in rows:
                if taken[r]:
                    taken[r] -= 1
                else:
                    kept.append(r)
            rest.append(sorted(kept, key=_order))
        olds, news = rest
        if not self.numbers or not olds or not news:
            return olds, news
        out, start = [], 0
        # Sorted by the number that tells the most rows apart, a row's equals are near it: the rest is not looked through.
        full = [i for i in self.numbers if not any(r[i] is None or isinstance(r[i], str) for r in (*olds, *news))]
        lead = max(full, key=lambda i: len({r[i] for r in news}), default=None)
        if lead is not None:
            olds.sort(key=lambda r: r[lead])
            news.sort(key=lambda r: r[lead])
        for a in olds:
            while lead is not None and start < len(news) and news[start][lead] < a[lead] and \
                    not _equal(Kind.NUMBER, a[lead], news[start][lead], self.tolerance, self.file):
                start += 1
            for j in range(start, min(len(news), start + _TRIES)):
                if lead is not None and news[j][lead] > a[lead] and \
                        not _equal(Kind.NUMBER, a[lead], news[j][lead], self.tolerance, self.file):
                    out.append(a)
                    break
                if not self.differ(a, news[j]):
                    self.note(a, news.pop(j))
                    break
            else:
                out.append(a)
        return out, news


class _Seen(_Pairs):
    """Pairs that are kept."""

    def __init__(self, columns: Sequence[Column], tolerance: float, file: bool):
        super().__init__(columns, tolerance, file)
        self.pairs: list[tuple[tuple, tuple]] = []

    def note(self, a: tuple, b: tuple) -> None:
        self.pairs.append((a, b))


def _of_a_sum(columns: Sequence[Column], cells: Iterable[tuple[int, Any, Any]], file: bool) -> Decimal | None:
    """The widest gap of cells that differ, when each looks like a sum of floating-point numbers beside the exact one: a long tail, off by
    less than a thousandth and a billionth of the value; or almost 0 beside 0. None: one of them does not."""
    widest = Decimal(0)
    for i, x, y in cells:
        apart = gap(x, y) if columns[i].kind is Kind.NUMBER else None
        if not apart or apart >= Decimal("0.001"):
            return None
        tails = [v for v, of_file in ((x, file), (y, False)) if isinstance(v, float) or (of_file and isinstance(v, Decimal))]
        if x == 0 or y == 0:
            if apart >= Decimal("1e-9") or not any(tails):
                return None
        elif apart > Decimal("1e-9") * max(abs(_exact(x)), abs(_exact(y))) or not any(_figures(v) >= 15 for v in tails):
            return None
        widest = max(widest, apart)
    return widest


def _float_sums(columns: Sequence[Column], changed: list[tuple[tuple, list[tuple[int, Any, Any]]]],
                left: list[tuple[list[tuple], list[tuple]]], file: bool) -> Decimal | None:
    """The tolerance, a power of ten, that makes everything that differs the same, when all of it looks like sums of floating-point
    numbers (``_of_a_sum``). ``left``: the rows of each key with several that found no equal. It is said, never applied."""
    if not (changed or left) or any(len(before) != len(after) for before, after in left):
        return None
    widest = Decimal(0)
    exact = _Pairs(columns, 0.0, file)
    for _, cells in changed:
        if (apart := _of_a_sum(columns, cells, file)) is None:
            return None
        widest = max(widest, apart)
    for before, after in left:
        near = _Seen(columns, 0.001, file)
        if near.left(before, after) != ([], []):
            return None
        for a, b in near.pairs:
            if (apart := _of_a_sum(columns, exact.differ(a, b), file)) is None:
                return None
            widest = max(widest, apart)
    if not widest:
        return None
    power = widest.adjusted()
    enough = Decimal(1).scaleb(power if widest == Decimal(1).scaleb(power) else power + 1)
    again = _Pairs(columns, float(enough), file)
    return enough if all(again.left(before, after) == ([], []) for before, after in left) else None


def compare(old: Side, new: Side, columns: Sequence[Column], *, renamed: Mapping[str, str] | None = None,
            ignored: Iterable[str] = (), key: Sequence[str] = (), whole: bool = False, tolerance: float = 0.0,
            how: Reading | None = None, old_name: str = "the old file", first_day: int = 0) -> Result:
    """``old`` and ``new``, the report's result, whose columns ``columns`` describe in their order.

    ``key``: the columns that name a row, by either side's names; none: those that are ``Column.key``. ``whole``: without a
    ``key``, no column names a row; those alike but for their numbers are paired, and counted. ``first_day``: that of the
    report's weeks, 0 (Monday) to 6."""
    how = how or Reading()
    ignored = list(ignored)
    if unknown := [n for n in ignored if n not in old.columns and n not in new.columns]:
        raise CompareError(f"--ignore {unknown[0]}: no such column on either side")
    kept = [c for c in columns if c.name not in ignored]
    olds = [n for n in old.columns if n not in ignored]
    pairs = match(olds, kept, renamed or {})
    if not pairs:
        raise CompareError(f"no column in common between the report ({', '.join(c.name for c in kept) or 'none'}) and {old_name}", tuple(olds),
                           "Pair them with --column OLD=NEW, and check that the file has a line of names")
    at_old = [old.columns.index(olds[i]) for i in pairs]
    at_new = [new.columns.index(kept[j].name) for j in pairs.values()]
    paired = [kept[j] for j in pairs.values()]
    paired = [c if c.kind and c.kind is not Kind.TEXT else
              replace(c, kind=_kind_of(r[at] for r in new.rows if r[at] is not None))
              for c, at in zip(paired, at_new, strict=True)]
    if old.file and how.decimal is None:
        how = replace(how, decimal=_find_decimal(old, [a for a, c in zip(at_old, paired, strict=True) if c.kind is Kind.NUMBER], how))

    keys = []
    for name in key:
        at = next((i for i, c in enumerate(paired) if name in (c.name, old.columns[at_old[i]])), None)
        if at is None:
            raise CompareError(f"--key {name}: not a column paired on both sides: they are {', '.join(c.name for c in paired)}")
        keys.append(at)
    by_key = bool(keys) or not whole
    if not keys:
        keys = [i for i, c in enumerate(paired) if (c.key if by_key else c.kind is not Kind.NUMBER)]

    a = _typed(old, old_name, at_old, paired, how, old.file)
    b = _typed(new, "the report", at_new, paired, Reading(), old.file)
    out = Result(paired, [old.columns[at] for at in at_old], keys, by_key, len(a), len(b))
    _clocks(paired, a, b, old.file, how.zone, out)
    _precision(paired, a, b, out)
    _as_floats(paired, a, b)
    grouped: dict[tuple, tuple[list[tuple], list[tuple]]] = {}
    for side, rows in enumerate((a, b)):
        for r in rows:
            grouped.setdefault(tuple(_key_value(r[i]) for i in keys), ([], []))[side].append(r)
    match_ = _Pairs(paired, tolerance, old.file)
    out.repeated = (sum(len(o) > 1 for o, _ in grouped.values()), sum(len(n) > 1 for _, n in grouped.values()))
    left = []
    for before, after in grouped.values():
        if len(before) > 1 or len(after) > 1:
            before, after = match_.left(before, after)
        if len(before) == len(after) == 1:
            if cells := match_.differ(before[0], after[0]):
                out.changed.append((after[0], cells))
            else:
                match_.note(before[0], after[0])
        else:
            out.only_old += before
            out.only_new += after
            if before or after:
                left.append((before, after))
    out.float_sums = _float_sums(paired, out.changed, left, old.file)
    out.tolerated, out.widest = match_.seen["tolerance"]
    out.rounded, out.rounding = match_.seen["rounded"]
    order = [*keys, *(i for i in range(len(paired)) if i not in keys)]
    out.changed.sort(key=lambda c: _order(tuple(c[0][i] for i in order)))
    for rows in (out.only_old, out.only_new):
        rows.sort(key=lambda r: _order(tuple(r[i] for i in order)))

    out.totals = [Total(c.name, _total(a, i), _total(b, i)) for i, c in enumerate(paired)
                  if c.kind is Kind.NUMBER and c.adds_up and i not in keys]
    out.old_name = old_name
    out.alone_old = [(old.columns.index(n), n) for i, n in enumerate(olds) if i not in pairs]
    out.alone_new = [c.name for c in kept if c.name not in {p.name for p in paired}]
    _say_what_is_not_proved(out, old, new)
    _notes(out, a, old, new, how, at_old, at_new, first_day)
    # Rows missing on a side that is cut prove nothing; nor, without a key, does a row paired with the nearest of what is left.
    out.certain = bool((out.changed and (by_key or not (old.cut or new.cut))) or (out.only_old and not new.cut)
                       or (out.only_new and not old.cut))
    return out


def _total(rows: list[tuple], at: int) -> Any:
    found = [r[at] for r in rows if r[at] is not None and not isinstance(r[at], str)]
    if all(isinstance(v, int) for v in found):
        return sum(found)
    try:
        if any(isinstance(v, float) for v in found):
            return _plain_number(math.fsum(found))
        with localcontext(Context(prec=100)):
            return _plain_number(sum(map(Decimal, found), Decimal(0)))
    except (ArithmeticError, ValueError):
        return math.nan


def _precision(columns: Sequence[Column], a: list[tuple], b: list[tuple], out: Result) -> None:
    """Times to the second when the old side has no fraction of one: exports leave it out."""
    for i, c in enumerate(columns):
        if c.kind is not Kind.INSTANT or not a or any(r[i] is not None and r[i].microsecond // 1000 for r in a):
            continue
        if not any(r[i] is not None and r[i].microsecond for r in (*a, *b)):
            continue
        for rows in (a, b):
            rows[:] = [(*r[:i], r[i] and r[i].replace(microsecond=0), *r[i + 1:]) for r in rows]
        out.notes.append(f"{c.name}: compared to the second, as the old side has no fraction of one")


def _say_what_is_not_proved(out: Result, old: Side, new: Side) -> None:
    if old.cut:
        out.unproved.append(f"{out.old_name}: {old.cut}")
    if new.cut:
        out.unproved.append(f"the report: {new.cut}")
    if not old.rows and not new.rows:
        out.unproved.append("no rows on either side")


def _notes(out: Result, a: list[tuple], old: Side, new: Side, how: Reading, at_old: list[int], at_new: list[int], first_day: int) -> None:
    for i, c in enumerate(out.columns):
        if c.grain == "week":
            days = {r[i].weekday() for r in a if isinstance(r[i], date)}
            if len(days) == 1 and first_day not in days:
                out.notes.append(f"{c.name}: each old week is named by a {region.day_name(*days)}, and the board's start on "
                                 f"{region.day_name(first_day)}: compare by day, or see `first_day` in {region.BOARD_FILE}")
    numbers = [at for at, c in zip(at_old, out.columns, strict=True) if c.kind is Kind.NUMBER] if old.file else []
    if any(isinstance(r[at], str) and r[at].rstrip().endswith("%") for at in numbers for r in old.rows):
        out.notes.append("12.5% in the file is read as 12.5")
    if how.decimal and numbers:
        out.notes.append(f"the decimal mark of the file is {how.decimal}")
    if out.by_key and any(out.repeated):
        out.notes.append(f"the key does not name one row: keys with several rows: {out.repeated[0]:,} on the old side, "
                         f"{out.repeated[1]:,} in the report. Those rows were compared as a set")
    if out.tolerated:
        out.notes.append(f"values that differ within the tolerance: {out.tolerated:,}, by {_plain_number(out.widest)} at most")
    if out.rounded:
        out.notes.append(f"numbers that differ in the last digits of a floating-point number, taken as the same: {out.rounded:,}, by "
                         f"{_plain_number(out.rounding)} at most")
    if old.file and any(r[at] == "" for c, at in zip(out.columns, at_new, strict=True) if c.kind is Kind.TEXT for r in new.rows):
        out.notes.append("an empty text and no value count as the same: the file does not tell them apart")
