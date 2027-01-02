"""Report definitions: the YAML schema.

Canonical keys are English. The legacy French keys (``mapping``, ``filtrage``,
``agregationLigne``, ``customParameters``, ``slice``, ...) are accepted as aliases,
so existing report files load unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    PrivateAttr,
    StrictFloat,
    ValidationError,
    ValidationInfo,
    field_serializer,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic import Field as F
from pydantic_core import CoreSchema, core_schema

from yamlboard import region, rest, times, yaml_text
from yamlboard import snippets as sn
from yamlboard.formats import DateStyle, MoneyStyle, NumberStyle
from yamlboard.i18n import LANGUAGES, mark, tr
from yamlboard.names import ACCESS_FILE, CHANNELS_FILE, DATASOURCES_FILE, THEME_FILES
from yamlboard.said import Said, joined, refused, under
from yamlboard.said import of as said_of


class ReportError(ValueError):
    """A report file that cannot be loaded."""


class SharedSourcesError(ReportError):
    """The folder's ``snippets/sources.yml`` is wrong: one mistake, of that file, for every report that reads it."""


class FieldType(str, Enum):
    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    DATE = "date"
    TIMESTAMP = "timestamp"

    @property
    def temporal(self) -> bool:
        return self in (FieldType.DATE, FieldType.TIMESTAMP)

    @property
    def numeric(self) -> bool:
        return self in (FieldType.INTEGER, FieldType.NUMBER)


class Grain(str, Enum):
    MINUTE = "minute"
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


class Aggregation(str, Enum):
    COUNT = "count"
    COUNT_DISTINCT = "count_distinct"
    SUM = "sum"
    AVG = "avg"
    MIN = "min"
    MAX = "max"
    MEDIAN = "median"
    P90 = "p90"
    P95 = "p95"


# The percentiles, with their share of the rows; between two rows, a value in proportion. Exact, or not offered: a
# database without a median (``Dialect.has_median``) has none of them.
QUANTILES = {Aggregation.MEDIAN: 0.5, Aggregation.P90: 0.9, Aggregation.P95: 0.95}
# count and count_distinct work on any field; every other aggregation needs a number.
NUMERIC_ONLY = frozenset({Aggregation.SUM, Aggregation.AVG, Aggregation.MIN, Aggregation.MAX, *QUANTILES})
# Only where a field lists them: a report written before they came offers what it did (docs/reference/compatibility.md).
LISTED_ONLY = frozenset({Aggregation.P90, Aggregation.P95})


def default_measures(ftype: FieldType) -> tuple[Aggregation, ...]:
    """What readers may pick on a shown field that lists no ``measures``: all its type allows, but
    ``LISTED_ONLY``."""
    return tuple(a for a in Aggregation if a not in LISTED_ONLY and (ftype.numeric or a not in NUMERIC_ONLY))


AGG_LABELS = {
    Aggregation.COUNT: mark("Count"), Aggregation.COUNT_DISTINCT: mark("Distinct count"), Aggregation.SUM: mark("Sum"),
    Aggregation.AVG: mark("Average"), Aggregation.MIN: mark("Min"), Aggregation.MAX: mark("Max"), Aggregation.MEDIAN: mark("Median"),
    Aggregation.P90: mark("90th percentile"), Aggregation.P95: mark("95th percentile"),
}
_AGGREGATION_NAME = re.compile(r"[a-z][a-z0-9_]{0,29}")


class CustomAggregation(str):
    """The name of an aggregation the report declares under ``aggregations``: a function of its database. It reads as an
    ``Aggregation`` does (``value``); what it runs is only ever ``Report.aggregations``' entry of that name."""

    __slots__ = ()

    @property
    def value(self) -> str:
        return str(self)

    @classmethod
    def __get_pydantic_core_schema__(cls, _source: Any, _handler: Any) -> CoreSchema:
        return core_schema.no_info_after_validator_function(
            cls, core_schema.str_schema(pattern=f"^{_AGGREGATION_NAME.pattern}$"))


# A standard aggregation, else the name of a declared one, which ``Report`` checks. Left to right: "sum" is the enum's.
AnyAggregation = Annotated[Aggregation | CustomAggregation, F(union_mode="left_to_right")]


class ChartType(str, Enum):
    COLUMN = "column"
    COLUMN_STACKED = "column-stacked"
    BAR = "bar"
    BAR_STACKED = "bar-stacked"
    COLUMN_PERCENT = "column-percent"
    BAR_PERCENT = "bar-percent"
    LINE = "line"
    AREA = "area"
    PIE = "pie"
    DONUT = "donut"
    KPI = "kpi"

    @property
    def cards(self) -> bool:
        """Draws numbers over the whole period (``kpi``): no row group, no split."""
        return self is ChartType.KPI

    @property
    def one_dimension(self) -> bool:
        """Draws one dimension only: its slices are the row groups, never split by a column field."""
        return self in (ChartType.PIE, ChartType.DONUT)

    @property
    def stacked(self) -> bool:
        """Stacks the split's values in one column or bar per row group (to 100% for a percent chart)."""
        return self in (ChartType.COLUMN_STACKED, ChartType.BAR_STACKED, ChartType.COLUMN_PERCENT,
                        ChartType.BAR_PERCENT)


# The charts a measure can have of its own in a combo, beside the view's: one family each, drawn over the same axis.
SERIES_CHARTS = (ChartType.COLUMN, ChartType.LINE, ChartType.AREA)


class Compare(str, Enum):
    """What the KPI cards compare their numbers with."""

    PREVIOUS = "previous"  # the period before the one shown
    NONE = "none"


class Good(str, Enum):
    """The way a measure's change is good: what a KPI card's colour says."""

    UP = "up"
    DOWN = "down"


class Empty(str, Enum):
    """How a chart shows an empty cell: a period with no rows, a split value missing at a row group (Excel's
    *Hidden and empty cells*)."""

    GAPS = "gaps"  # nothing drawn, a line breaks
    ZERO = "zero"  # a count or a sum reads 0 (no rows: nothing counted); an average, a min, a max, a median stays a gap
    CONNECT = "connect"  # a line joins the points either side


class AxisSide(str, Enum):
    PRIMARY = "primary"
    SECONDARY = "secondary"


class Units(str, Enum):
    """How a value axis labels its values (Excel's *Display units*): as they are, in thousands (``12.5 k``),
    millions, billions, or as a percentage of 1 (``0.125`` reads ``12.5%``)."""

    NONE = "none"
    THOUSANDS = "thousands"
    MILLIONS = "millions"
    BILLIONS = "billions"
    PERCENT = "percent"


MAX_DECIMALS = 6  # an axis's or the detail's decimals, at most


class Rule(str, Enum):
    MIN = "min"
    MAX = "max"
    MIN_LENGTH = "min_length"
    MAX_LENGTH = "max_length"
    PATTERN = "pattern"
    MAX_DAYS = "max_days"
    MAX_HOURS = "max_hours"


_TYPE_ALIASES = {
    "mnemo": "string", "uuid": "string", "varchar": "string", "text": "string",
    "int": "integer", "float": "number", "double": "number", "decimal": "number",
    "datetime": "timestamp", "bool": "boolean",
}
_GRAIN_ALIASES = {
    "minutes": "minute", "hours": "hour", "heures": "hour", "days": "day", "jour": "day",
    "weeks": "week", "semaine": "week", "months": "month", "mois": "month",
    "quarters": "quarter", "trimestre": "quarter", "years": "year", "annee": "year", "année": "year",
}
_AGG_ALIASES = {"distinctcount": "count_distinct", "average": "avg", "mean": "avg"}
_CHART_ALIASES = {
    "stacked_column": "column-stacked", "stacked-column": "column-stacked",
    "bar_h": "bar", "stacked_bar": "bar-stacked", "stacked-bar": "bar-stacked",
    "column-100": "column-percent", "column_percent": "column-percent", "bar-100": "bar-percent",
    "bar_percent": "bar-percent",
}
_RULE_ALIASES = {"day_between": "max_days", "hour_between": "max_hours"}


def _normalise(value: Any, aliases: dict[str, str]) -> Any:
    if isinstance(value, str):
        key = value.strip().lower()
        return aliases.get(key, key)
    return value


_HEX = re.compile(r"#[0-9a-f]{6}")
EMPTY = "(empty)"  # how a NULL value shows in a legend, a pivot header, a filter: and the key of its colour


def color_hex(value: Any) -> str:
    """``#rrggbb`` in lower case from ``#rrggbb`` or ``#rgb``; a ValueError otherwise."""
    text = str(value).strip().lower()
    if re.fullmatch(r"#[0-9a-f]{3}", text):
        text = "#" + "".join(c * 2 for c in text[1:])
    if not _HEX.fullmatch(text):
        raise ValueError(f"{value!r} is not a #rrggbb colour")
    return text


def value_key(value: Any) -> str:
    """A value as text: the key of its colour (a YAML key ``true`` and a result's True are both "True")."""
    return EMPTY if value is None else str(value)


def _colors(v: Any) -> dict[str, str]:
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise ValueError(f"colors: expected 'value: \"#rrggbb\"' pairs, got {type(v).__name__}")  # noqa: TRY004
    out = {}
    for k, c in v.items():
        try:
            out[value_key(k)] = color_hex(c)
        except ValueError as e:
            raise ValueError(Said(str(e), (k,))) from None
    return out


def _names(items: Any) -> Any:
    """``[x, {field: y}, {uniqueName: z}]`` -> ``[x, y, z]``."""
    if not isinstance(items, list):
        return items
    return [i.get("field", i.get("uniqueName")) if isinstance(i, dict) else i for i in items]


def _mapping(value: Any, key: str) -> dict:
    """A legacy section that must be a mapping; empty when absent."""
    if value is None:
        return {}
    if not isinstance(value, dict):  # a ValueError: pydantic reports it, a TypeError would escape
        raise ValueError(f"{key}: expected a mapping, got {type(value).__name__}")  # noqa: TRY004
    return value


MAX_CACHE = 86400  # a day: the longest a query result is reused
CACHE_TTL = 600  # seconds a query result is reused on the board, unless --cache-ttl says otherwise
_CACHE = re.compile(r"^\s*(\d+)\s*([smhd]?)\s*$")
_CACHE_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


def cache_seconds(value: Any) -> int | None:
    """A ``cache`` setting in seconds: ``10m``, ``90s``, ``2h``, ``1d`` or a bare number of seconds; ``0``, ``off``
    or ``false``: never from the cache. None: not set."""
    return _duration("cache", value, "the longest a result is reused")


def timeout_seconds(value: Any) -> int | None:
    """A database datasource's ``timeout``, the time one statement may take, written as a ``cache`` is; None: no limit
    (not set, ``0``, ``off``)."""
    return _duration("timeout", value, "the longest limit a statement can have") or None


def _duration(key: str, value: Any, longest: str) -> int | None:
    if value is None:
        return None
    if value is False or (isinstance(value, str) and value.strip().lower() in ("off", "false", "no")):
        return 0
    m = None if isinstance(value, bool) else _CACHE.match(str(value))
    if not m:
        raise ValueError(f"{key}: not a duration: {value!r} (write 90s, 10m, 2h or off)")
    seconds = int(m.group(1)) * _CACHE_UNITS[m.group(2)]
    if seconds > MAX_CACHE:
        raise ValueError(f"{key}: {value!r} is over a day, {longest}")
    return seconds


VERSION_EVERY = 10  # seconds between two looks at a version


LONGEST_SPAN = 366 * 86400  # a year: past it, the bars of `explore` would be more than a page shows


def span_seconds(value: Any) -> int:
    """The length of a period, in seconds: ``15m``, ``24h``, ``7d``."""
    m = None if isinstance(value, bool) else re.fullmatch(r"\s*(\d{1,9})\s*([mhd])\s*", str(value))
    if not m or not int(m[1]):
        raise ValueError(f"not the length of a period: {value!r} (write 15m, 24h or 7d)")
    if (seconds := int(m[1]) * _CACHE_UNITS[m[2]]) > LONGEST_SPAN:
        raise ValueError(f"{value!r} is over 366 days, the longest a page explores")
    return seconds


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, frozen=True)


class LinkDef(BaseModel):
    """A link from a field's values to another report, filtered on them. The target applies its own rights: a reader who
    may not open it sees no link."""

    model_config = ConfigDict(extra="forbid", frozen=True, json_schema_extra={"anyOf": [
        {"required": [k], "properties": {k: {"minProperties": 1}}} for k in ("filters", "parameters")]})  # ``_some``

    report: str = F(min_length=1, description="The `id` of the report it opens")
    filters: dict[str, str] = F({}, description="The target's filterable fields, each with the field of this report whose "
                                                "value on the row it is filtered on: `{customer_id: customer_id}`")
    parameters: dict[str, str] = F({}, description="The target's parameters, each with the field of this report that gives "
                                                   "its value")
    label: str = F("", max_length=60, description="What the link says when pointed at; default: `Open` and the target's title")

    @model_validator(mode="after")
    def _some(self) -> LinkDef:
        if not self.filters and not self.parameters:
            raise ValueError("give `filters` or `parameters`: what the target is filtered on")
        return self


class _Clocked(_Model):
    """A field or a parameter, whose timestamps are instants, or times of the board's clock (``local_time``)."""

    _board: str | None = PrivateAttr(None)  # the board's zone (``region``): set by the report, never written in a file

    @property
    def zone(self) -> str | None:
        """The zone its instants are cut into days in. None: nothing to convert, its values are days, or times of the board's
        clock already, or the board counts in UTC."""
        return None if self.type is not FieldType.TIMESTAMP or self.local_time else self._board  # type: ignore[attr-defined]

    def now(self) -> datetime:
        """Now, as its values are written: where its periods end (``times.period_now``)."""
        now = times.period_now(self._board)
        return now if self.zone else times.wall(now, self._board)

    def period(self, name: str, days: bool) -> tuple[Any, Any]:
        """The two ends of a period (``times.period_bounds``), as its values are written."""
        return times.period_bounds(name, days, zone=self._board, local=not self.zone)

    def clock(self, value: Any) -> Any:
        """One of its values as the clock of the board shows it; a day stays."""
        return times.wall(value, self.zone) if isinstance(value, datetime) else value

    def typed(self, instant: Any) -> Any:
        """An instant (naive UTC) as its values are written; a day, or nothing, stays."""
        return instant if self.zone or not isinstance(instant, datetime) else times.wall(instant, self._board)

    def instant(self, value: Any) -> Any:
        """``typed`` backwards."""
        return value if self.zone or not isinstance(value, datetime) else times.utc(value, self._board)


class Match(str, Enum):
    """Where what a reader types is looked for in a searched column. Case is ignored."""

    START = "start"
    ANYWHERE = "anywhere"


class RunWhen(str, Enum):
    """When the board runs a report."""

    ON_OPEN = "on_open"
    ON_REQUEST = "on_request"


class ChoicesDef(BaseModel):
    """What a reader picks from, searched in the database as they type: for a list too long to load. The reader sees every
    column that is searched."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sql: str | None = F(None, description=(
        "The list: one row per value, in the SQL of its datasource. `:reader_<name>` binds the signed-in reader's values, and must be "
        "there for each one the report uses; nothing else is bound: see `narrowed_by`. `{{ snippet('name') }}` inserts a snippet. "
        "Without it, on a field only, the values are searched in the report's own rows"))
    datasource: str | None = F(None, description="A database of `datasources.yml`, if not the report's: a small copy of the list, for instance. "
                                                 "A report with `sources` has to name one")
    value: str | None = F(None, description="The column whose value is kept and bound. Needed with `sql`")
    label: str | None = F(None, description="The column read first. Default: `value`")
    show: tuple[str, ...] = F((), description="More columns shown beside each choice")
    search: dict[str, Match] = F({}, description=(
        "The columns searched, each `start` or `anywhere`, among `value`, `label` and `show`: `{description: anywhere, id: start}`. "
        "Without `sql`, the field's own name only, and `anywhere` by default"))
    narrowed_by: dict[str, str] = F({}, description=(
        "Columns of the list, each with what narrows it once chosen: another parameter for a parameter's choices, another filterable field "
        "for a field's. `{area: area}`. Only values chosen narrow it: not a filter that excludes, nor one on a part of a text, on a period or between two bounds"))
    min_length: int = F(3, ge=0, le=20, strict=True, description="The characters typed before a search starts; `0`: the first choices show at once")
    limit: int = F(20, ge=1, le=200, strict=True, description="The most choices listed at a time")

    @classmethod
    def read(cls, v: Any) -> Any:
        """``v``, or None when it is not about a list to search: before 1.18, the key was ignored, whatever it held."""
        return v if isinstance(v, ChoicesDef) or (isinstance(v, dict) and (not v or cls.model_fields.keys() & v.keys())) else None

    @property
    def shown(self) -> tuple[str, ...]:
        """The columns a reader sees of ``sql``'s, once each, the value first."""
        return tuple(dict.fromkeys(c for c in (self.value, self.label, *self.show) if c))

    @property
    def reader_values(self) -> list[str]:
        return reader_binds(self.sql or "")


EXPLORE_SECONDS = 10  # what a query of ``explore`` may take: measured in docs/design/explore.md


class ExploreDef(BaseModel):
    """Lets readers look for rows: a stretch of time, a text, a value kept or left out, the newest rows first. Every visible column
    of `result_columns` can be filtered there, in any combination, unless it says `filterable: false`. The report's other pages do not change."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    time: str = F(description="The timestamp column that puts the rows in order")
    key: str = F(description="The column that tells apart two rows of the same instant: a text or an integer, never empty, and never twice in "
                        "the same millisecond, or rows are missed from one page to the next: an id that comes once is best")
    search: tuple[str, ...] = F((), description="The text columns of the search box. None: no box")
    longest: int = F(description="The longest period a reader may ask for: `24h`, `7d`; 366 days at most. The report's `sql` must limit its rows to "
                                 "that period itself, with the two parameters of its range. A `max_days` or `max_hours` of `rules` still applies: the shorter wins")
    longest_for: dict[str, int] = F({}, description=(
        "Columns that allow a longer period to a query that keeps one value of the column: `{order_id: 30d}`. For a column that has an index in the "
        "database, which yamlboard cannot check"))
    opens_on: str = F("last_hour", description="The period it opens on, by its name: `last_hour`, `last_day`, `last_7_days`…")
    timeout: int = F(EXPLORE_SECONDS, description="A query is stopped after this time, `10s` by default. Never more than the datasource's `timeout`")

    @classmethod
    def read(cls, v: Any) -> Any:
        """``v``, or None when it is not about this: before 1.19, the key was ignored, whatever it held."""
        return v if isinstance(v, ExploreDef) or (isinstance(v, dict) and v.keys() & {"time", "key", "longest"}) else None

    @field_validator("longest", mode="before")
    @classmethod
    def _longest(cls, v: Any) -> int:
        return span_seconds(v)

    @field_validator("longest_for", mode="before")
    @classmethod
    def _longest_for(cls, v: Any) -> Any:
        return {k: span_seconds(x) for k, x in v.items()} if isinstance(v, dict) else v

    @field_validator("timeout", mode="before")
    @classmethod
    def _timeout(cls, v: Any) -> int:
        if not (seconds := _duration("timeout", v, "the longest limit a query can have")):
            raise ValueError("explore always has a limit: write the seconds, as 10s")
        return seconds

    @field_validator("opens_on")
    @classmethod
    def _opens_on(cls, v: str) -> str:
        if v not in times.PERIODS:
            raise ValueError(f"{v!r} is not a period: {', '.join(times.PERIODS)}")
        return v

    @field_serializer("longest", "timeout")
    def _written(self, v: int) -> str:
        return span_text(v)

    @field_serializer("longest_for")
    def _written_of(self, v: dict[str, int]) -> dict[str, str]:
        return {k: span_text(x) for k, x in v.items()}


def span_text(length: int | timedelta) -> str:
    """Seconds as an author writes them: ``7d``."""
    seconds = int(length.total_seconds()) if isinstance(length, timedelta) else length
    return next(f"{seconds // n}{unit}" for unit, n in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)) if seconds % n == 0)


class FieldDef(_Clocked):
    """A column of the report's SQL result, and what users may do with it."""

    name: str = F(validation_alias=AliasChoices("name", "mapping"),
                  description="The SQL column, matched ignoring case; output keys use it exactly as written")
    type: FieldType = F(FieldType.STRING, description="The value type: dates and timestamps are ISO-8601, UTC")
    label: str | None = F(None, description="What the board shows; default: the name")
    visible: bool = F(True, validation_alias=AliasChoices("visible", "affichageDefaut"),
                      description="Shown in the detail table")
    filterable: bool = F(False, validation_alias=AliasChoices("filterable", "filtrage"),
                         description="Readers may filter on it")
    groupable_rows: bool = F(False, validation_alias=AliasChoices("groupable_rows", "agregationLigne"),
                             description="Readers may group rows by it")
    groupable_columns: bool = F(
        False, validation_alias=AliasChoices("groupable_columns", "agregationColone", "agregationColonne"),
        description="Readers may split columns by it. `groupable: true` sets both groupable keys",
    )
    grains: tuple[Grain, ...] = F((), validation_alias=AliasChoices("grains", "availableGroupingDateType"),
                                  description="The time buckets a date or timestamp is grouped by; `all`: every "
                                              "grain the type allows (minute to year, day to year on a date)")
    measures: tuple[AnyAggregation, ...] = F((), description=(
        "The aggregations readers may pick, the report's own `aggregations` among them; sum, avg, min, max, median, "
        "p90 and p95 need an integer or number field. Not given: all the type allows but p90 and p95, except on a "
        "`visible: false` field, which gets none. `[]`: none"))
    exclude: bool = F(False, description="Left out of the report: the board neither shows nor uses it")
    colors: dict[str, str] = F({}, description='A value\'s colour in a chart, by the value as text: '
                                               '`{CPU: "#00cc00"}`, `"(empty)"` for NULL')
    currency: str | None = F(None, pattern=r"^[A-Za-z]{3}$", description=(
        "The currency of its amounts, by its code: `EUR`, `USD`, `CAD`. Its sign goes with them, and with their sum, average, minimum, "
        "maximum, median, p90 and p95. An integer or number field only; the board converts nothing"))
    local_time: bool = F(False, description=(
        "A timestamp whose column already holds the time of the board's `time_zone`, not UTC: a `DATETIME` or a `DATE` filled by "
        "a server on local time. It is then read as it is. Without a `time_zone`, no effect"))
    choices: ChoicesDef | None = F(None, description="Its filter's values searched as the reader types, not listed. Needs `filterable`")
    link: LinkDef | None = F(None, description="Makes its values links to another report, filtered on them")

    @model_serializer(mode="wrap")
    def _as_written(self, write: Callable[[Any], dict[str, Any]]) -> dict[str, Any]:
        """Without a ``filterable`` that its file does not have: read again, it would say no to ``explore`` (``explorable``)."""
        return {k: v for k, v in write(self).items() if k != "filterable" or k in self.model_fields_set}

    @field_validator("currency")
    @classmethod
    def _code(cls, v: str | None) -> str | None:
        return v and v.upper()

    @model_validator(mode="before")
    @classmethod
    def _groupable_shortcut(cls, data: Any) -> Any:
        if isinstance(data, dict) and "groupable" in data:
            data = dict(data)
            flag = data.pop("groupable")
            data.setdefault("groupable_rows", flag)
            data.setdefault("groupable_columns", flag)
        return data

    @model_validator(mode="before")
    @classmethod
    def _empty_measures(cls, data: Any) -> Any:
        """``measures:`` with nothing after it is not a list: the same as no key."""
        if isinstance(data, dict) and "measures" in data and data["measures"] is None:
            return {k: v for k, v in data.items() if k != "measures"}
        return data

    @model_validator(mode="before")
    @classmethod
    def _all_grains(cls, data: Any) -> Any:
        """``grains: all``: minute to year on a timestamp, day to year on a date."""
        if not isinstance(data, dict):
            return data
        key = next((k for k in ("grains", "availableGroupingDateType") if k in data), None)
        if key is None or _normalise(data[key], {}) != "all":
            return data
        ftype = _normalise(data.get("type", "string"), _TYPE_ALIASES)
        return {**data, key: [g.value for g in Grain if ftype != "date" or g not in (Grain.MINUTE, Grain.HOUR)]}

    @field_validator("type", mode="before")
    @classmethod
    def _type(cls, v: Any) -> Any:
        return _normalise(v, _TYPE_ALIASES)

    @field_validator("grains", mode="before")
    @classmethod
    def _grains(cls, v: Any) -> Any:
        return [_normalise(g, _GRAIN_ALIASES) for g in v] if isinstance(v, list | tuple) else v or ()

    @field_validator("measures", mode="before")
    @classmethod
    def _measures(cls, v: Any) -> Any:
        return [_normalise(a, _AGG_ALIASES) for a in v] if isinstance(v, list | tuple) else v or ()

    @field_validator("colors", mode="before")
    @classmethod
    def _colors(cls, v: Any) -> Any:
        return _colors(v)

    @field_validator("choices", mode="before")
    @classmethod
    def _choices(cls, v: Any) -> Any:
        return ChoicesDef.read(v)

    @model_validator(mode="after")
    def _consistent(self) -> FieldDef:
        if self.choices and not self.choices.model_fields_set and (not self.filterable or self.type not in (FieldType.STRING, FieldType.INTEGER)):
            self.__dict__["choices"] = None  # an empty one: nothing says that it was written for a list
        if self.grains and not self.type.temporal:
            raise ValueError(Said(f"field {self.name!r}: grains need a date or timestamp field, not {self.type.value}", ("grains",)))
        numeric_only = NUMERIC_ONLY.intersection(self.measures)
        if numeric_only and not self.type.numeric:
            names = ", ".join(sorted(a.value for a in numeric_only))
            raise ValueError(Said(f"field {self.name!r}: {names} need a numeric field, not {self.type.value}", ("measures",),
                                  [a.value for a in Aggregation if a not in NUMERIC_ONLY]))
        if self.currency and not self.type.numeric:
            raise ValueError(Said(f"field {self.name!r}: `currency` needs an integer or number field, not {self.type.value}", ("currency",)))
        if self.local_time and self.type is not FieldType.TIMESTAMP:
            raise ValueError(Said(f"field {self.name!r}: `local_time` needs a timestamp field, not {self.type.value}", ("local_time",)))
        if "measures" not in self.model_fields_set and self.visible:  # not marked as set: ``dialects.as_offered``
            self.__dict__["measures"] = default_measures(self.type)
        return self

    @property
    def title(self) -> str:
        return self.label or self.name


class Parameter(_Clocked):
    """A value bound into the report's SQL as ``:name``."""

    name: str = F(validation_alias=AliasChoices("name", "mapping"), description="Bound in the SQL as `:name`")
    type: FieldType = F(FieldType.STRING, description="The value type the board asks for and binds")
    label: str | None = F(None, description="What the board shows; default: the name")
    required: bool = F(False, description="The report does not run without a value")
    default: Any = F(None, description="The value the board opens with")
    local_time: bool = F(False, description=(
        "A timestamp the SQL compares with a column that already holds the time of the board's `time_zone`, not UTC. "
        "Without a `time_zone`, no effect"))
    choices: ChoicesDef | None = F(None, description="A list to pick its value from, searched as the reader types. Needs a `sql` of its own")
    multiple: bool = F(False, description=(
        "Several values of its `choices` may be picked, 1,000 at most. The SQL takes them as `IN (:name)` or `NOT IN (:name)`, and the parameter "
        "is `required`. Without `choices`, no effect"))

    @field_validator("type", mode="before")
    @classmethod
    def _type(cls, v: Any) -> Any:
        return _normalise(v, _TYPE_ALIASES)

    @field_validator("choices", mode="before")
    @classmethod
    def _choices(cls, v: Any) -> Any:
        return ChoicesDef.read(v) or None  # an empty one has no `sql`

    @field_validator("multiple", mode="before")
    @classmethod
    def _multiple(cls, v: Any) -> Any:
        return v is True  # before 1.18, the key was ignored, whatever it held

    @model_validator(mode="after")
    def _timed(self) -> Parameter:
        if self.local_time and self.type is not FieldType.TIMESTAMP:
            raise ValueError(Said(f"parameter {self.name!r}: `local_time` needs a timestamp, not {self.type.value}", ("local_time",)))
        if self.multiple and not self.choices:
            self.__dict__["multiple"] = False
        return self

    @property
    def title(self) -> str:
        return self.label or self.name


class ParamRange(_Model):
    """Two parameters entered together as one range (start, end).

    With ``field``, yamlboard applies the range to that date or timestamp field itself
    (``field BETWEEN start AND end``, keeping the whole end day of a timestamp), so the
    SQL does not mention the two parameters.
    """

    start: str = F(validation_alias=AliasChoices("start", "paramsId"), description="The start's parameter")
    end: str = F(validation_alias=AliasChoices("end", "optionalParamsId"), description="The end's parameter")
    field: str | None = F(None, description="A date or timestamp field yamlboard applies the range to, around the "
                                            "SQL, which then does not mention the two parameters")


class ParamRule(_Model):
    """A check on a parameter value, or on the span between two parameters."""

    param: str = F(validation_alias=AliasChoices("param", "paramsId"), description="The parameter checked")
    other: str | None = F(None, validation_alias=AliasChoices("other", "optionalParamsId"),
                          description="The span's other end, for `max_days` and `max_hours`")
    rule: Rule = F(validation_alias=AliasChoices("rule", "type"),
                   description="The check; `max_days` and `max_hours` bound the span from `param` to `other`")
    value: Any = F(description="The bound: a number, a length, or a regular expression for `pattern`")

    @field_validator("rule", mode="before")
    @classmethod
    def _rule(cls, v: Any) -> Any:
        return _normalise(v, _RULE_ALIASES)


class RowCount(_Model):
    """The bounds of a result's row count."""

    min: int | None = F(None, ge=0, description="At least this many rows")
    max: int | None = F(None, ge=0, description="At most this many rows")

    @model_validator(mode="after")
    def _bounded(self) -> RowCount:
        if self.min is None and self.max is None:
            raise ValueError("row_count needs min, max or both")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"row_count: min {self.min} is above max {self.max}")
        return self


READER_EMAIL = r"\s*[^\s@]+@[^\s@]+\s*"
READER_DOMAIN = r"\s*@?[^\s@]+\s*"


class AsReader(_Model):
    """The signed-in reader a data test runs as: an account, whose rights and values `access.yml` gives, or the values
    themselves (`values`), as `yamlboard sql -r` takes them. What is written of an account is taken as vouched for by
    its provider."""

    model_config = ConfigDict(extra="forbid")  # a misspelt key would test another reader than the one meant

    email: str | None = F(None, description="The account's email address, any case")
    domain: str | None = F(None, description="The account's domain; default: the email's")
    groups: tuple[str, ...] = F((), description="The group object ids of the account")
    roles: tuple[str, ...] = F((), description="The Entra ID app roles of the account")
    values: dict[str, tuple[str | int | float, ...]] | None = F(
        None, description="In place of an account: each reader value the report binds, by name without `reader_`; "
                          "`[]` for none. `access.yml` is not read")

    @field_validator("email", "domain")
    @classmethod
    def _case(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is not None and not re.fullmatch(READER_EMAIL if info.field_name == "email" else READER_DOMAIN, v):
            raise ValueError(f"reader: {v!r} is not {'an email address' if info.field_name == 'email' else 'a domain'}")
        return v.strip().lower().removeprefix("@") if v else None

    @field_validator("values", mode="before")
    @classmethod
    def _scalars(cls, v: Any) -> Any:
        given = v.values() if isinstance(v, dict) else ()
        if any(isinstance(x, (bool, dict, list)) or x is None for xs in given if isinstance(xs, (list, tuple)) for x in xs):
            raise ValueError("a reader's values are texts or numbers")
        return v

    @model_validator(mode="after")
    def _someone(self) -> AsReader:
        account = bool(self.email or self.domain or self.groups or self.roles)
        if account == bool(self.values):
            raise ValueError("reader: name an account (email, domain, groups, roles) or give its `values`, not both"
                             if account else "reader: name an account (email, domain, groups, roles) or give its `values`")
        return self

    @property
    def label(self) -> str:
        """How the test's output names the reader: as the file does, and never the values of ``values``."""
        if self.values:
            return f"a reader with {', '.join(self.values)}"
        return ", ".join(p for p in (self.email, f"domain {self.domain}" if self.domain else "",
                                     f"groups {' '.join(self.groups)}" if self.groups else "",
                                     f"roles {' '.join(self.roles)}" if self.roles else "") if p)


DATA_TEST_KINDS = ("not_null", "unique", "accepted_values", "sees", "row_count", "expression")


class DataTest(_Model):
    """An assertion on the report's SQL result, run by `yamlboard test`. Write one kind per item."""

    name: str | None = F(None, description="What the test is called in the output; default: its kind and columns")
    not_null: tuple[str, ...] = F((), description="Columns that hold no NULL: each is a test; it fails on a NULL row")
    unique: tuple[str, ...] = F((), description="Columns that together identify a row: fails on a value that "
                                                "appears more than once (NULLs are not compared)")
    accepted_values: dict[str, tuple[Any, ...]] = F(
        {}, description="Per column, the values it may hold: fails on any other value. A NULL is not checked "
                        "here, use `not_null`")
    sees: dict[str, tuple[Any, ...]] = F(
        {}, description="Per column, exactly the values it holds: fails on any other value, and on a value listed "
                        "that no row has. A NULL is another value, unless the list has `null`")
    row_count: RowCount | None = F(None, description="The least and the most rows the result has")
    expression: str | None = F(None, description="A SQL condition true for every row, written on the report's "
                                                 "columns (it may use `:parameters`): a NULL or false row fails")
    reader: AsReader | None = F(None, description="Run the test as this signed-in reader; without it, a report binding "
                                                  "`:reader_` values skips the test")

    @model_validator(mode="after")
    def _one_kind(self) -> DataTest:
        given = [k for k in DATA_TEST_KINDS if getattr(self, k)]
        if len(given) != 1:
            raise ValueError(Said("a test has exactly one of " + ", ".join(DATA_TEST_KINDS)
                                  + (f" (found {', '.join(given)})" if given else ""), allowed=DATA_TEST_KINDS))
        if self.accepted_values and not all(self.accepted_values.values()):
            raise ValueError("accepted_values: every column needs at least one value")
        if any(v is None for values in self.accepted_values.values() for v in values):
            raise ValueError("accepted_values: a NULL is not a value to accept, use not_null to refuse it")
        if self.sees and not all(self.sees.values()):
            raise ValueError("sees: every column needs at least one value; for a reader who sees nothing, write "
                             "row_count: {max: 0}")
        if self.expression is not None and not self.expression.strip():
            raise ValueError("expression is empty")
        return self

    @property
    def kind(self) -> str:
        return next(k for k in DATA_TEST_KINDS if getattr(self, k))


class MeasureDef(_Model):
    """A measure of the view; ``chart`` and ``axis`` place it in a chart of several measures (a combo)."""

    field: str = F("*", validation_alias=AliasChoices("field", "uniqueName"),
                   description="The field aggregated; `*`: the row count")
    aggregation: AnyAggregation = F(Aggregation.COUNT, description="One of the field's `measures`")
    chart: ChartType | None = F(None, description="Its own chart in a combo: column, line or area; none: the view's")
    axis: AxisSide = F(AxisSide.PRIMARY, description="The value axis it is drawn on")
    good: Good | None = F(None, description="On a KPI card, the way that is good, `up` or `down`: its change is green that "
                                           "way, red the other; none: grey")

    @field_validator("good", mode="before")
    @classmethod
    def _good(cls, v: Any) -> Any:
        return _normalise(v, {})

    @field_validator("aggregation", mode="before")
    @classmethod
    def _agg(cls, v: Any) -> Any:
        return _normalise(v, _AGG_ALIASES)

    @field_validator("chart", mode="before")
    @classmethod
    def _chart(cls, v: Any) -> Any:
        return _normalise(v, _CHART_ALIASES)

    @field_validator("chart")
    @classmethod
    def _series_chart(cls, v: ChartType | None) -> ChartType | None:
        if v is not None and v not in SERIES_CHARTS:
            raise ValueError(f"a measure's own chart is one of {', '.join(c.value for c in SERIES_CHARTS)}, not {v.value}")
        return v

    @field_validator("axis", mode="before")
    @classmethod
    def _axis(cls, v: Any) -> Any:
        return _normalise(v, {}) or AxisSide.PRIMARY


class AxisDef(_Model):
    """A value axis's format (Excel's *Format axis*): its bounds (raw values; none: from the data), a log scale, its
    labels' units, decimals (none: as the axis picks), and a text before and after them (``$``, `` €``)."""

    min: float | None = F(None, description="The lowest value shown (raw); none: from the data")
    max: float | None = F(None, description="The highest value shown (raw), above `min`; none: from the data")
    log: bool = F(False, description="A log scale: zero and negative values are left out. Not for stacked charts and areas, which stay linear")
    units: Units = F(Units.NONE, description="How the labels read the values")
    decimals: int | None = F(None, ge=0, le=MAX_DECIMALS, description="0 to 6; none: as the axis picks")
    prefix: str = F("", max_length=8, description="A text before each label, 8 characters at most")
    suffix: str = F("", max_length=8, description="A text after each label, 8 characters at most")

    @field_validator("units", mode="before")
    @classmethod
    def _units(cls, v: Any) -> Any:
        return _normalise(v, {}) or Units.NONE

    @model_validator(mode="after")
    def _bounds(self) -> AxisDef:
        if self.min is not None and self.max is not None and self.min >= self.max:
            raise ValueError(f"the axis's min ({self.min:g}) is not below its max ({self.max:g})")
        if self.log and ((self.min is not None and self.min <= 0) or (self.max is not None and self.max <= 0)):
            raise ValueError("a log scale's bounds are above zero")
        return self


# The complete periods an alert can check: each ends before the running hour or day.
ALERT_PERIODS = ("last_hour", "yesterday", "last_7_days", "last_week", "last_month", "last_quarter", "last_year")


class _Strict(_Model):
    """An alert's mappings refuse unknown keys: a misspelt ``remind`` would otherwise be silently dropped."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)


# A part of a function's name: plain, folded to the database's case, or in double quotes, kept as written. Neither can
# hold what a statement's text would read as something else: a quote, a bind's colon, a backslash, a percent sign.
_FUNCTION_PART = r"""(?:[A-Za-z_][A-Za-z0-9_$#]{0,127}|"[^":%\\\x00-\x1f\x7f]{1,128}")"""
_FUNCTION = re.compile(rf"{_FUNCTION_PART}(?:\.{_FUNCTION_PART})?")


def function_parts(name: str) -> list[tuple[str, bool]]:
    """``schema.name`` or ``name`` as its parts, each with whether it was quoted (its case is then kept).
    ``ValueError``: not an identifier."""
    if not _FUNCTION.fullmatch(name):
        raise ValueError(f"{name!r} is not a function's name: write name or schema.name, in letters, digits and _, "
                         "or a part in double quotes to keep its case")
    return [(p.strip('"'), p.startswith('"')) for p in re.findall(_FUNCTION_PART, name)]


class AggregationDef(_Strict):
    """An aggregate function of the report's database that readers may pick beside sum and avg, by its name here. It takes
    one argument, the field's values, and returns one number. PostgreSQL, Oracle and DuckDB."""

    function: str = F(description="Its name in the database: `name` or `schema.name`. A part in double quotes keeps its "
                                  "case; another is folded as the database does")
    label: str | None = F(None, min_length=1, max_length=60,
                          description="What the board shows, as in `Weighted margin of Amount`; default: its name here")
    returns: FieldType = F(FieldType.NUMBER, description="The type of its result: `number` or `integer`")
    additive: bool = F(False, description=(
        "The results of the parts add up to the whole's, as a sum's do: it may then be drawn where parts are added (pie, "
        "percent, stacked, share line, map), and is 0 where there is no row"))
    fields: tuple[str, ...] = F((), description="The fields it applies to. One that lists its `measures` must list it too")
    types: tuple[FieldType, ...] = F((), description="The field types it applies to: every shown field of the type that "
                                                     "lists no `measures`, or lists it")

    @field_validator("function")
    @classmethod
    def _function(cls, v: str) -> str:
        function_parts(v)
        return v

    @field_validator("returns", mode="before")
    @classmethod
    def _returns(cls, v: Any) -> Any:
        return _normalise(v, _TYPE_ALIASES)

    @field_validator("returns")
    @classmethod
    def _number(cls, v: FieldType) -> FieldType:
        if not v.numeric:
            raise ValueError(f"a measure is a number: returns number or integer, not {v.value}")
        return v

    @field_validator("types", mode="before")
    @classmethod
    def _types(cls, v: Any) -> Any:
        return [_normalise(t, _TYPE_ALIASES) for t in v] if isinstance(v, list | tuple) else v

    @model_validator(mode="after")
    def _applies(self) -> AggregationDef:
        if not self.fields and not self.types:
            raise ValueError("name the `fields` or the `types` it applies to")
        return self


def custom_measures(declared: Mapping[str, AggregationDef], field: FieldDef) -> tuple[CustomAggregation, ...]:
    """The declared aggregations offered on a field that lists no ``measures``."""
    return tuple(CustomAggregation(n) for n, d in declared.items()
                 if field.name in d.fields or (field.visible and field.type in d.types))


def unknown_aggregation(name: str) -> str:
    return (f"{name!r} is not an aggregation (one of {', '.join(a.value for a in Aggregation)}, or one declared under "
            "`aggregations`)")


def _known(declared: Iterable[str]) -> list[str]:
    """The names a measure may have."""
    return [*(a.value for a in Aggregation), *declared]


def _aggregation_problems(declared: Mapping[str, AggregationDef], fields: Mapping[str, FieldDef],
                          places: Mapping[str, tuple[Any, ...]]) -> list[str]:
    """What the declared aggregations and the fields' ``measures`` do not agree on. ``places``: where each field is."""
    problems: list[str] = []
    labels = {v.lower(): k.value for k, v in AGG_LABELS.items()}
    for name, d in declared.items():
        where, at = f"aggregations.{name}", ("aggregations", name)
        if not _AGGREGATION_NAME.fullmatch(name):
            problems.append(Said(f"aggregations: {name!r} is not a name (lower-case letters, digits and _, a letter first, "
                                 "30 at most)", at))
        elif name in _AGG_ALIASES or name in {a.value for a in Aggregation}:
            problems.append(Said(f"{where}: this name is a standard aggregation's", at))
        if unknown := [f for f in d.fields if f not in fields]:
            problems.append(Said(f"{where}: not a field: {', '.join(unknown)}", (*at, "fields"), fields))
        label = (d.label or name).lower()
        if label in labels:  # the board's address names a measure by its label
            problems.append(Said(f"{where}: its label is already the one of {labels[label]}", (*at, "label") if d.label else at))
        labels.setdefault(label, name)
        for f in d.fields:
            if f in fields and "measures" in fields[f].model_fields_set and name not in fields[f].measures:
                problems.append(Said(f"{where}: the field {f!r} lists its measures without it: add {name} to them", (*at, "fields")))
        if not unknown and not any(name in f.measures for f in fields.values()):
            problems.append(Said(f"{where}: no field offers it", at))
    taken = {f.lower(): f"the field {f!r}" for f in fields} | {"count": "the row count"}
    for f in fields.values():
        for agg in f.measures:
            custom = isinstance(agg, CustomAggregation)
            if custom and agg not in declared:
                problems.append(Said(f"field {f.name!r}: {unknown_aggregation(agg)}", (*places[f.name], "measures"), _known(declared)))
                continue
            if custom and f.name not in declared[agg].fields and f.type not in declared[agg].types:
                problems.append(Said(f"field {f.name!r}: aggregations.{agg.value} applies neither to it nor to its type, "
                                     f"{f.type.value}", (*places[f.name], "measures")))
            alias, this = f"{agg.value}_{f.name}".lower(), f"{agg.value} of {f.name!r}"
            if alias in taken and (custom or " of " in taken[alias] and taken[alias].split(" of ")[0] in declared):
                problems.append(Said(f"aggregations: {this} would have the name of {taken[alias]} ({alias}): rename it",
                                     ("aggregations", agg.value) if custom else places[f.name]))
            taken.setdefault(alias, this)
    return problems


class Change(_Strict):
    """A change against the previous period, in percent."""

    above: float | None = F(None, ge=0, strict=True, description="Rose by more than this percentage")
    below: float | None = F(None, ge=0, strict=True, description="Fell by more than this percentage")

    @model_validator(mode="after")
    def _bounded(self) -> Change:
        if self.above is None and self.below is None:
            raise ValueError("change needs above, below or both")
        return self


class Condition(_Strict):
    """When an alert is on: exactly one of the keys."""

    above: float | None = F(None, strict=True, description="The value is above this")
    below: float | None = F(None, strict=True, description="The value is below this")
    outside: tuple[StrictFloat, StrictFloat] | None = F(None, description="The value is outside `[low, high]`")
    change: Change | None = F(None, description="It changed against the previous period")
    no_data: bool = F(False, description="The period has no row")

    @model_validator(mode="after")
    def _one(self) -> Condition:
        given = [k for k in ("above", "below", "outside", "change") if getattr(self, k) is not None]
        if not given and not self.no_data:
            raise ValueError("`when` needs one of above, below, outside, change, no_data: true")
        if len(given) + self.no_data > 1:
            raise ValueError("`when` takes only one condition")
        if self.outside and self.outside[0] > self.outside[1]:
            raise ValueError(f"outside: {self.outside[0]:g} is above {self.outside[1]:g}")
        return self


_REMIND = re.compile(r"^\s*([1-9]\d*)\s*([mhd])\s*$")


class Alert(_Strict):
    """A limit on a number of the report, checked by ``yamlboard alert``."""

    name: str = F(min_length=1, description="Its name in messages, unique in the report")
    measure: MeasureDef = F(MeasureDef(), description="The number checked; default: the row count")
    by: str | None = F(None, description="A groupable field: one alert per value")
    send_to: str | None = F(None, description="A groupable text field holding an email address: each person is written "
                                              "to about their own rows, through a channel with `domains`")
    date: str | None = F(None, description="The date field `period` applies to; needed when the report has several")
    period: str | None = F(None, description="The complete period checked, such as `yesterday`; none: the whole result")
    parameters: dict[str, Any] = F({}, description="Values of the report's parameters; others keep their default")
    when: Condition = F(description="When the alert is on")
    notify: tuple[str, ...] = F(min_length=1, description="Channels of `channels.yml`")
    remind: int | None = F(None, description="Say it again while it lasts: `30m`, `12h`, `1d`")
    max_reminders: int | None = F(None, ge=0, strict=True, description="With `send_to`: the reminders a person gets at "
                                                                       "most in a period; default 3")
    message: str = F("", description="A line added to each message")

    @field_validator("period")
    @classmethod
    def _period(cls, v: str | None) -> str | None:
        if v is not None and v not in ALERT_PERIODS:
            raise ValueError(f"unknown period {v!r} (one of {', '.join(ALERT_PERIODS)})")
        return v

    @field_validator("notify", mode="before")
    @classmethod
    def _notify(cls, v: Any) -> Any:
        return (v,) if isinstance(v, str) else v

    @field_validator("remind", mode="before")
    @classmethod
    def _remind(cls, v: Any) -> Any:
        if v is None:
            return None
        m = _REMIND.match(v) if isinstance(v, str) else None
        if not m:
            raise ValueError(f"remind: not a duration: {v!r} (write 30m, 12h or 1d)")
        return int(m.group(1)) * _CACHE_UNITS[m.group(2)]

    @field_serializer("remind", when_used="json-unless-none")
    def _remind_text(self, v: int) -> str:
        """As the YAML writes it: the board hands a report over as JSON, and reads it again."""
        return f"{v // 60}m"


class ViewFilter(_Model):
    """A filter the view opens with: ``{field: region, op: in, values: [North]}``. The operators are
    ``query.OPS``; dates as ISO text or YAML dates."""

    field: str = F(description="A filterable field")
    op: str = F("in", description="The operator: in, not_in, between, not_between, is_null, not_null, contains, "
                                  "not_contains, period")
    values: tuple[Any, ...] = F((), description="Its values; dates as ISO text or YAML dates. For `period`, one name: "
                                                "last_hour (a timestamp only), last_day, last_7_days, last_month, "
                                                "last_3_months or last_year (12 months), ending now; or yesterday, "
                                                "this_month or this_year, whole")

    @field_validator("values", mode="before")
    @classmethod
    def _values(cls, v: Any) -> Any:
        return () if v is None else v if isinstance(v, list | tuple) else (v,)


class ShareDef(_Strict):
    """A line over the chart's columns: at each row group, the share in percent of the listed ``values`` of the split
    field in the chart's measure. Its axis is the secondary one, 0 to 100%."""

    values: tuple[str | int | float | bool | None, ...] = F(
        min_length=1, description="Values of the first `view.columns` field, added up; `null` for the empty ones")
    label: str = F("", max_length=60, description="The line's name; default: `Share of A, B`")

    @field_validator("values", mode="before")
    @classmethod
    def _values(cls, v: Any) -> Any:
        return () if v is None else v if isinstance(v, list | tuple) else (v,)


class KpiDef(_Model):
    """How the KPI cards of a view compare their numbers (`chart: kpi`)."""

    compare: Compare = F(Compare.PREVIOUS, description="`previous`: the change since the period before; `none`: the "
                                                       "numbers alone")

    @field_validator("compare", mode="before")
    @classmethod
    def _compare(cls, v: Any) -> Any:
        return _normalise(v, {})


class View(_Model):
    """The view a report opens on."""

    rows: tuple[str, ...] = F((), description="The fields rows are grouped by (`groupable_rows`); the board opens "
                                              "on the first")
    columns: tuple[str, ...] = F((), description="The fields columns are split by (`groupable_columns`); the board "
                                                 "opens on the first")
    measures: tuple[MeasureDef, ...] = F((MeasureDef(),), description="The measures shown; several: not split, unless `split_first`")
    split_first: bool = F(False, description="With several measures and a field in `columns`: the first measure is split by "
                                             "it, and each other one is a line over it, of the row group's own value")
    chart: ChartType = F(ChartType.COLUMN, description="The chart type")
    grains: dict[str, Grain] = F({}, description="A grain per date field, by field name; none: picked from the "
                                                 "period shown")
    color: str | None = F(None, description="The colour of a chart with one series (no split), `#rrggbb` or `#rgb`")
    filters: tuple[ViewFilter, ...] = F((), description="The filters the board opens with; readers can remove them")
    hide_partial: bool = F(False, description="Leave out the periods the result holds only part of")
    empty: Empty = F(Empty.GAPS, description="How the chart shows an empty cell")
    trim_empty: bool = F(False, description="The time axis runs from the first period with data to the last, not "
                                            "over the whole range")
    sort_by_value: bool = F(False, description="A bar or column chart on a field that is no date: its bars from the "
                                               "highest first measure to the lowest, not in the field's order")
    axes: dict[AxisSide, AxisDef] = F({}, description="The format of each value axis, by side")
    share: ShareDef | None = F(None, description="A line over the columns: the share of some values of the split field")
    kpi: KpiDef = F(KpiDef(), description="How KPI cards compare (`chart: kpi`)")
    parts_add_up: bool = F(False, description="The parts of this view's chart do add up, for a measure that does not in "
                                              "general (`count_distinct` of things that are in one part each): its pie "
                                              "and its stack have no warning, and it can have a share line, over any period a reader picks. Divided by a date: at its "
                                              "grain in `grains` and coarser ones. Never for `median`, `p90` or `p95`")

    @property
    def charted(self) -> bool:
        """Whether it opens on a chart: a row group to draw, or cards, which need none."""
        return bool(self.rows) or self.chart.cards

    @field_validator("rows", "columns", mode="before")
    @classmethod
    def _names(cls, v: Any) -> Any:
        return _names(v)

    @field_validator("chart", mode="before")
    @classmethod
    def _chart(cls, v: Any) -> Any:
        return _normalise(v, _CHART_ALIASES)

    @field_validator("grains", mode="before")
    @classmethod
    def _grains(cls, v: Any) -> Any:
        return {k: _normalise(g, _GRAIN_ALIASES) for k, g in v.items()} if isinstance(v, dict) else v or {}

    @field_validator("color", mode="before")
    @classmethod
    def _color(cls, v: Any) -> Any:
        return None if v is None else color_hex(v)

    @field_validator("empty", mode="before")
    @classmethod
    def _empty(cls, v: Any) -> Any:
        return _normalise(v, {}) or Empty.GAPS

    @field_validator("axes", mode="before")
    @classmethod
    def _axes(cls, v: Any) -> Any:
        return {_normalise(k, {}): a for k, a in v.items()} if isinstance(v, dict) else v or {}

    def chart_format(self) -> ChartFormat:
        """The format the view's chart opens with."""
        from yamlboard.query import Measure  # query imports this module

        share = Share(self.columns[0], self.share.values, self.share.label) if self.share and self.columns else None
        return ChartFormat(self.empty, {Measure(m.field, m.aggregation).alias: Series(m.chart, m.axis)
                                        for m in self.measures}, dict(self.axes), self.trim_empty, share, self.sort_by_value)


class MapMode(str, Enum):
    """What a circle of the map is: ``auto`` picks by how many rows have a place of their own."""

    AUTO = "auto"
    POINTS = "points"
    AGGREGATE = "aggregate"


class MapDef(_Model):
    """Where a row is, for the Map view: its ``lat`` and ``lon`` fields (WGS84 degrees), and a ``label`` field a
    single point shows. ``tiles``: the background's raster tiles (``{z}/{x}/{y}``), with their ``attribution``.

    The default, OpenStreetMap's own tiles, is for light use (its tile usage policy): a board many people read sets
    a tile service of its own. CARTO's free basemaps now need an API key."""

    lat: str = F(description="The latitude's number field, WGS84 degrees")
    lon: str = F(description="The longitude's number field, WGS84 degrees")
    label: str | None = F(None, description="A field a single point shows on hover")
    mode: MapMode = F(MapMode.AUTO, description=(
        "`points`: each row a point. `aggregate`: the rows gathered by place, then by zoom. `auto`: points when nearly "
        "every row has a place of its own, else aggregate. Past 50,000 rows, always aggregate"))
    tiles: str = F("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                   description="The background's raster tiles: an http(s) URL with `{z}`, `{x}` and `{y}`")
    attribution: str = F("© OpenStreetMap contributors", description="The tiles' credit line")

    @field_validator("mode", mode="before")
    @classmethod
    def _mode(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("tiles")
    @classmethod
    def _tiles(cls, v: str) -> str:
        if not re.match(r"https?://", v) or not all(p in v for p in ("{z}", "{x}", "{y}")):
            raise ValueError(f"tiles: an http(s) URL with {{z}}, {{x}} and {{y}}, not {v!r}")
        return v


class GraphDef(_Model):
    """The edges of the Graph view: each row links its ``source`` node to its ``target`` node, and the rows of one
    pair are one edge, weighed by the measure picked. ``source_kind`` and ``target_kind``: fields whose value colours
    a node (by the field's ``colors``, else the palette); ``label``: a field an edge of a single row shows.
    ``direction``: ``LR`` (left to right, the default) or ``TB`` (top to bottom). ``wrap``: the steps a line holds
    before the next one starts under it (beside it, top to bottom), for a long chain; ``auto``: as many as fill the
    card best; none: one line. The reader can change it in the view."""

    source: str = F(description="The field of the node a row starts from")
    target: str = F(description="The field of the node a row goes to")
    source_kind: str | None = F(None, description="A field whose value colours the source node")
    target_kind: str | None = F(None, description="A field whose value colours the target node")
    label: str | None = F(None, description="A field an edge of a single row shows")
    direction: str = F("LR", description="`LR` (left to right) or `TB` (top to bottom)")
    wrap: int | str | None = F(None, description="Steps per line for a long chain, from 2, or `auto`; none: one "
                                                 "line")

    @field_validator("wrap")
    @classmethod
    def _wrap(cls, v: int | str | None) -> int | str | None:
        if v is not None and v != "auto" and (isinstance(v, str) or v < 2):
            raise ValueError(f"wrap: auto or a number of steps from 2, not {v!r}")
        return v

    @field_validator("direction")
    @classmethod
    def _direction(cls, v: str) -> str:
        if v not in ("LR", "TB"):
            raise ValueError(f"direction: LR or TB, not {v!r}")
        return v


class GanttDef(_Model):
    """The bars of the Gantt view: each row is a bar from its ``start`` to its ``end``, on the line its ``label``
    names; rows with one label share a line. ``color``: a field whose value colours the bar (by its ``colors``, else
    the palette). ``planned_start`` and ``planned_end``: what was planned, a bar behind."""

    start: str = F(description="The date or timestamp field a bar starts at")
    end: str = F(description="The date or timestamp field it ends at: a date is included, to its last hour. Empty, or in "
                             "the year 9999: no end yet, the bar stops now")
    label: str = F(description="The field that names the bar's line; rows with the same value share it")
    color: str | None = F(None, description="A field whose value colours the bar")
    planned_start: str | None = F(None, description="The field of the planned start; with `planned_end`, draws the plan "
                                                    "behind the bar")
    planned_end: str | None = F(None, description="The field of the planned end")


@dataclass(frozen=True)
class Series:
    """A measure in a chart of several: its own chart (column, line or area; None: the chart's) and its axis."""

    chart: ChartType | None = None
    axis: AxisSide = AxisSide.PRIMARY


@dataclass(frozen=True)
class Share:
    """The share line of a chart split by ``field``: its ``values`` added up (None: the empty ones), over them all."""

    field: str
    values: tuple[Any, ...]
    label: str = ""


@dataclass(frozen=True)
class ChartFormat:
    """A chart's format (Excel's *Format* pane): how it shows ``empty`` cells; in a chart of several measures, each
    one's ``series`` (by measure alias); each value axis's ``axes`` format; ``trim_empty``: the time axis runs over
    the data's periods only, without the empty ones before the first and after the last; ``share``: the share line over
    its columns; ``sort_by_value``: bars by their first measure, highest first. What is not given is the default: gaps,
    the chart's own mark, the primary axis, axes from the data, the whole range, no line, the field's order."""

    empty: Empty = Empty.GAPS
    series: Mapping[str, Series] = dc_field(default_factory=dict)
    axes: Mapping[AxisSide, AxisDef] = dc_field(default_factory=dict)
    trim_empty: bool = False
    share: Share | None = None
    sort_by_value: bool = False

    def chart_of(self, alias: str) -> ChartType | None:
        s = self.series.get(alias)
        return s.chart if s else None

    def axis_of(self, alias: str) -> AxisSide:
        s = self.series.get(alias)
        return s.axis if s else AxisSide.PRIMARY

    def axis(self, side: AxisSide) -> AxisDef:
        return self.axes.get(side) or AxisDef()


# A ``:name`` bind, as SQLAlchemy reads it: not a ``::type`` cast, and not ``:name::type`` either
# (write ``cast(:name as type)``). String literals and comments are blanked first.
_BIND = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)(?![:\w])")
_LITERALS = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", re.DOTALL)


def sql_binds(sql: str) -> set[str]:
    return set(_BIND.findall(_LITERALS.sub(" ", sn.scanned(sql))))


# Row-level security: ``:reader_<name>`` binds the signed-in reader's values (access.yml ``reader``), a list, and
# only as ``IN (:reader_x)`` or ``NOT IN (:reader_x)``: the query builder expands it into one bind per value.
READER_PREFIX = "reader_"
_LIST_IN = re.compile(r"\bIN\s*\(\s*:(\w+)\s*\)", re.IGNORECASE)


# What each database calls its clock, on the SQL without its texts and comments.
_CLOCK = re.compile(r"\b(now|today|getdate|getutcdate|sysdatetime|sysutcdatetime|sysdatetimeoffset|curdate|curtime|utc_date|utc_timestamp|"
                    r"utc_time|clock_timestamp|statement_timestamp|transaction_timestamp|unix_timestamp|now64|yesterday|get_current_timestamp)\s*\(|"
                    r"\b(current_date|current_timestamp|current_time|current_datetime|localtimestamp|localtime|sysdate|systimestamp)\b",
                    re.IGNORECASE)


def reads_clock(sql: str) -> bool:
    """Whether its result can change with the time alone. A view of the database can read it unseen."""
    return bool(_CLOCK.search(_LITERALS.sub(" ", sn.scanned(sql))))


def reader_binds(sql: str) -> list[str]:
    """The reader value names (without ``reader_``) ``sql`` binds, once each, in order."""
    code = _LITERALS.sub(" ", sn.scanned(sql))
    return list(dict.fromkeys(b.removeprefix(READER_PREFIX) for b in _BIND.findall(code)
                              if b.startswith(READER_PREFIX)))


def _outside_in(sql: str) -> list[str]:
    """The binds ``sql`` uses other than as ``IN (:x)``."""
    code = _LITERALS.sub(" ", sn.scanned(sql))
    used, inside = _BIND.findall(code), _LIST_IN.findall(code)
    return sorted({b for b in used if used.count(b) > inside.count(b)})


def _reader_outside_in(sql: str) -> list[str]:
    return [b for b in _outside_in(sql) if b.startswith(READER_PREFIX)]


def _explore_problems(report: Report) -> list[str]:
    """What is wrong in ``explore``."""
    fields, e, out = report.field_map, report.explore, []
    if e is None:
        return []

    def wrong(said: str, *at: Any, allowed: Iterable[Any] | None = None) -> None:
        out.append(Said(f"{'.'.join(map(str, ('explore', *at)))}: {said}", ("explore", *at), allowed))

    if report.sources:
        wrong("not in a report with `sources`, which loads their rows before it filters them")
    stamps = [f.name for f in fields.values() if f.type is FieldType.TIMESTAMP and f.visible]
    texts = [f.name for f in fields.values() if f.type is FieldType.STRING and f.visible]
    plain = [f.name for f in fields.values() if f.type in (FieldType.STRING, FieldType.INTEGER) and f.visible]
    if e.time not in stamps:
        wrong(f"{e.time!r} is not a timestamp field that readers see", "time", allowed=stamps)
    if e.key not in plain:
        wrong(f"{e.key!r} is not a text or integer field that readers see", "key", allowed=plain)
    for name in e.search:
        if name not in texts:  # one that is not shown could be learnt letter by letter
            wrong(f"{name!r} is not a text field that readers see", "search", allowed=texts)
    for name, longest in e.longest_for.items():
        if name not in plain or not explorable(fields[name]):
            wrong(f"{name!r} is not a text or integer field that readers may filter on", "longest_for", name,
                  allowed=[n for n in plain if explorable(fields[n])])
        elif longest <= e.longest:
            wrong(f"{span_text(longest)} is not longer than `longest`, {span_text(e.longest)}", "longest_for", name)
    if (opens := longest_of_period(e.opens_on)) > e.longest:
        wrong(f"{e.opens_on} can be {span_text(opens)} long, more than `longest`, {span_text(e.longest)}", "opens_on",
              allowed=[n for n in times.PERIODS if longest_of_period(n) <= e.longest])
    own = [r for r in report.ranges if r.field is None]
    ranged = {n for r in report.ranges for n in (r.start, r.end)}
    for p in report.parameters:
        if p.name not in ranged:  # its page would not show it, and its default would leave rows out unsaid
            out.append(Said(f"explore: parameter {p.name!r} is not an end of its period. Take it out of the `sql`: readers filter on a column instead",
                            (*report.place_of(p), "name")))
    if len(own) != 1:
        out.append(Said("explore: it needs one range without a `field`, whose two parameters the `sql` itself uses to limit its rows: "
                        "`ranges: [{start: since, end: until}]`, and `where at >= :since and at < :until` in the `sql`", ("ranges",)))
    for name in (n for r in own for n in (r.start, r.end)):
        if (p := report.param_map.get(name)) and p.type is not FieldType.TIMESTAMP:
            out.append(Said(f"explore: parameter {name!r} is an end of its period, and needs `type: timestamp`", (*report.place_of(p), "type")))
    return out


def explorable(field: FieldDef) -> bool:
    """Whether a reader of ``explore`` may filter on the field: one they see, unless it says ``filterable: false``."""
    return field.visible and (field.filterable or "filterable" not in field.model_fields_set)


def longest_of_period(name: str) -> int:
    """The seconds a period by name lasts at most."""
    length = times.PERIODS[name][1] or {"yesterday": {"days": 1}, "this_month": {"months": 1}, "this_year": {"years": 1}}[name]
    return sum(n * {"hours": 3600, "days": 86400, "months": 31 * 86400, "years": 366 * 86400}[unit] for unit, n in length.items())


def unused(report: Report, data: Any) -> list[Said]:
    """What to say of the keys of ``data``, the file of ``report``, that were ignored before they had a meaning, and still are for what
    they hold: a ``choices`` that is not about a list to search, a ``run`` that says neither of the two."""
    out = []
    if isinstance(data, dict) and data.get("run") is not None and data["run"] not in list(RunWhen):
        out.append(Said("run is not used: write `on_request` or `on_open`", ("run",), [r.value for r in RunWhen]))
    if isinstance(data, dict) and data.get("explore") is not None and report.explore is None:
        out.append(Said("explore is not used: it says none of `time`, `key` and `longest`", ("explore",)))
    for keys, items, kind in ((("parameters", "customParameters"), report.parameters, "parameter"), (("result_columns", "fields"), report.fields, "field")):
        key = next((k for k in keys if isinstance(data, dict) and k in data), None)
        for i, (raw, item) in enumerate(zip(data[key] or (), items, strict=False) if key else ()):
            if item.choices is None and isinstance(raw, dict) and raw.get("choices") is not None:
                out.append(Said(f"{kind} {item.name!r}: choices is not used: it is not a list to search", (key, i, "choices")))
            if kind == "parameter" and isinstance(raw, dict) and raw.get("multiple") and not item.multiple:
                out.append(Said(f"{kind} {item.name!r}: multiple is not used: it is `true`, on a parameter that has `choices`", (key, i, "multiple")))
    return out


def _choices_problems(report: Report) -> list[str]:
    """What is wrong in the ``choices`` of the report's parameters and fields."""
    out: list[str] = []
    fields, params = report.field_map, report.param_map
    ranged = {n for r in report.ranges for n in (r.start, r.end)}
    for item in report.searched:
        c, on_field = item.choices, isinstance(item, FieldDef)
        whose = f"{'field' if on_field else 'parameter'} {item.name!r}: choices"
        at = (*report.place_of(item), "choices")

        def wrong(said: str, *key: Any, allowed: Iterable[Any] | None = None, where: str = whose, path: tuple[Any, ...] = at) -> None:
            out.append(Said(f"{where}{'.' + str(key[0]) if key else ''}: {said}", (*path, *key), allowed))

        if item.type.temporal or item.type is FieldType.BOOLEAN:
            wrong(f"not for a {item.type.value}: a date has its own box, and true or false needs no search")
            continue
        if on_field and item.type is FieldType.NUMBER:
            wrong("not for a number: its filter is a range. Whole numbers (`integer`) are chosen from a list")
            continue
        if on_field and not item.filterable:
            wrong("the field is not `filterable`, so its values are never chosen")
        if not on_field and item.name in ranged:
            wrong("the parameter is the end of a range, which is entered as a period")
        if c.sql is None:
            if not on_field:
                wrong("a parameter's list needs a `sql` of its own: nothing else says its values")
                continue
            for key in ("datasource", "value", "label", "show", "narrowed_by"):
                if getattr(c, key):
                    wrong("only with a `sql`: without one, the values are the field's own, in the report's rows", key)
            for name in c.search:
                if name != item.name:
                    wrong(f"{name!r} is not {item.name!r}: without a `sql`, only the field itself is searched", "search", allowed=[item.name])
            continue
        if not c.value:
            wrong("say which column of its `sql` is the `value`")
            continue
        if not c.search:
            wrong("say which columns are searched: `search: {" + (c.label or c.value) + ": anywhere}`")
        for name in c.search:
            if name not in c.shown:  # a column that is not shown could be learnt letter by letter
                wrong(f"{name!r} is searched but not shown: a reader could guess what it holds. Add it to `show`", "search", allowed=c.shown)
        if report.sources and c.datasource is None:
            wrong("the report joins several `sources`: name the `datasource` of this `sql`", "sql")
        others = [f.name for f in fields.values() if f.filterable and f.name != item.name] if on_field else [
            n for n in params if n != item.name and n not in ranged]
        for column, name in c.narrowed_by.items():
            if name not in others:
                wrong(f"{name!r} is not another {'filterable field' if on_field else 'parameter'} of the report" + (", or is the end of a range" if name in ranged else ""), "narrowed_by", allowed=others)
            elif column == c.value:
                wrong(f"{column!r} is the value to choose: another column narrows the list", "narrowed_by")
        if stray := sorted(b for b in sql_binds(c.sql) if not b.startswith(READER_PREFIX)):
            wrong(f"it binds :{stray[0]}, and takes only the signed-in reader's values. To narrow the list by what is chosen, write `narrowed_by`", "sql")
        if outside := _reader_outside_in(c.sql):
            wrong(f"reader values are lists, used only as IN (:{outside[0]}) or NOT IN (…)", "sql")
        if missing := [v for v in report.reader_values if v not in c.reader_values]:
            wrong(f"the report shows each reader their own rows, by {', '.join(f':{READER_PREFIX}{v}' for v in missing)}, and this list does not: "
                  "it would show what they may not see", "sql")
        if more := [v for v in c.reader_values if v not in report.reader_values]:
            wrong(f"it uses :{READER_PREFIX}{more[0]}, and the report does not: whoever has a value's address would see its rows. Limit the "
                  "report's rows too", "sql")
    return out


# The most rows a source loads unless it sets ``max_rows``. The bytes have a limit of their own, which ``max_rows``
# does not move (``sources.MAX_BYTES``, where both are measured).
SOURCE_ROWS = 200_000
_SOURCE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,62}")


class VersionDef(_Strict):
    """A small query whose answer changes when the data does: a result is then kept for as long as the answer is the same."""

    sql: str = F(description="One query that gives one row, cheap to run: all of its columns are the version. Name each column; one "
                             "named `data_at`, a date or a time, is the age of the data that the page shows. No parameter, no "
                             "reader value, no snippet")
    every: int = F(VERSION_EVERY, description="Time between two looks: `10s`, `5m`, from a second to a day")

    @field_validator("every", mode="before")
    @classmethod
    def _every(cls, value: Any) -> int:
        seconds = _duration("every", VERSION_EVERY if value is None else value, "the longest time between two looks")
        if not seconds:
            raise ValueError("every: a second at least (to have no version, write `version: off`)")
        return seconds

    @field_validator("sql")
    @classmethod
    def _sql(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("write a query")
        if binds := sorted(sql_binds(value)):
            raise ValueError(f"it takes no parameter (:{binds[0]}): one answer is for everybody")
        if "{{" in value:
            raise ValueError("a snippet is not inserted here: write the query")
        return value


NO_VERSION = VersionDef.model_construct(sql="", every=0)  # `version: off`


def version_of(value: Any) -> Any:
    """``version`` as it is written, ``NO_VERSION`` for `off`. None: nothing that says one, such as the number, or the mapping with
    no ``sql``, that a report may have had there before 1.18, when the key meant nothing."""
    if value is False or (isinstance(value, str) and value.strip().lower() in ("off", "false", "no")):
        return NO_VERSION
    return value if isinstance(value, VersionDef) or (isinstance(value, dict) and "sql" in value) else None


class SourceDef(_Strict):
    """A table of a report with ``sources``: a query on a database, or a ``request`` to an API, one of them. Its rows
    are loaded into the in-memory DuckDB where the report's ``sql`` reads them. Aggregate and filter here, not after:
    every row it returns is loaded."""

    datasource: str = F(description="A connection's name in `datasources.yml`")
    sql: str | None = F(None, description="The query, in that database's SQL; `:name` binds a parameter of the report, "
                                          "`:reader_<name>` the signed-in reader's values, `{{ snippet('name') }}` "
                                          "inserts a snippet")
    request: rest.Request | None = F(None, description="What to ask of a REST or GraphQL API, of InfluxDB, of Neo4j or of "
                                                     "ArangoDB, in place of `sql`")
    types: dict[str, FieldType] = F({}, description="The type of a column its datasource does not say, by column name: "
                                                    "a date SQLite keeps as text, a column that can be all empty")
    max_rows: int = F(SOURCE_ROWS, gt=0, strict=True,
                      description="The most rows it may return: past it, the report fails, it is never cut")
    version: VersionDef | None = F(None, description=(
        "A small query whose answer changes when the rows of this source do, on its datasource. Added to the datasource's `version`, never in "
        "place of it; `off`: neither. Not with `request`"))

    @field_validator("version", mode="before")
    @classmethod
    def _version(cls, value: Any) -> Any:
        if value is not None and version_of(value) is None:
            raise ValueError("write `sql:` under it, the query that says the version, or `off`")
        return version_of(value)

    @field_serializer("version")
    def _version_written(self, value: VersionDef | None) -> Any:
        return False if value is NO_VERSION else value  # as it is read

    @field_validator("types", mode="before")
    @classmethod
    def _types(cls, v: Any) -> Any:
        return ({k: _normalise(t, _TYPE_ALIASES) for k, t in v.items()} if isinstance(v, dict)
                else {} if v is None else v)

    @model_validator(mode="after")
    def _one_kind(self) -> SourceDef:
        if (self.sql is None) == (self.request is None):
            raise ValueError("write `sql` for a database, or `request` for an API: one of them")
        if self.request is None:
            return self
        if self.version not in (None, NO_VERSION):
            raise ValueError("version: an API has none: its rows are reused for `cache`")
        if listed := sorted(b for b in self.request.in_path if b.startswith(READER_PREFIX)):
            raise ValueError(f"request.path: :{listed[0]} is a list, the signed-in reader's values: use it in `query`, "
                             "`body` or `variables`")
        if (columns := self.request.columns) is not None:
            if unknown := sorted(set(self.types) - set(columns)):
                raise ValueError(f"types: not in the request's `fields`: {', '.join(unknown)}")
            if twice := sorted(n for n in self.types if columns[n]):
                raise ValueError(f"types: already typed in the request's `fields`: {', '.join(twice)}")
        return self

    @property
    def binds(self) -> set[str]:
        """The names of the parameters and reader values it takes."""
        return set(self.request.parameters) if self.request is not None else sql_binds(self.sql or "")

    @property
    def reader_values(self) -> list[str]:
        """The signed-in reader's values it takes, without ``reader_``."""
        if self.request is None:
            return reader_binds(self.sql or "")
        return sorted(b.removeprefix(READER_PREFIX) for b in self.binds if b.startswith(READER_PREFIX))


class LinkTexts(_Strict):
    """A link's text in another language."""

    label: str | None = F(None, min_length=1, max_length=60, description="What the link says when pointed at")


class FieldTexts(_Strict):
    """A field's texts in another language."""

    label: str | None = F(None, min_length=1, description="What the board shows")
    link: LinkTexts = F(LinkTexts(), description="Its link's text")


class ParameterTexts(_Strict):
    """A parameter's text in another language."""

    label: str | None = F(None, min_length=1, description="What the board shows")


class AggregationTexts(_Strict):
    """The text of one of the report's own aggregations in another language."""

    label: str | None = F(None, min_length=1, max_length=60, description="What the board shows")


class ViewTexts(_Strict):
    """The view's text in another language."""

    share: LinkTexts = F(LinkTexts(), description="`label`: the share line's name")


class Translation(_Strict):
    """The report's texts in one language. A text left out is the report's own. Nothing else can be said here: names, SQL and
    settings are the same in every language."""

    title: str | None = F(None, min_length=1, description="The report's `title`")
    description: str | None = F(None, min_length=1, description="Its `description`")
    deprecated: str | None = F(None, min_length=1, description="Its `deprecated` text")
    readme: str | None = F(None, min_length=1, description="Its `readme`")
    fields: dict[str, FieldTexts] = F({}, description="Each field's texts, by the field's name")
    parameters: dict[str, ParameterTexts] = F({}, description="Each parameter's text, by the parameter's name")
    aggregations: dict[str, AggregationTexts] = F({}, description="The text of each of the report's `aggregations`, by its name")
    view: ViewTexts = F(ViewTexts(), description="The view's text")


class Report(_Model):
    id: str = F(description="The report's identifier: dashboards and saved views name it")
    title: str = F(description="Its name in the sidebar and on its page")
    description: str = F("", description="A line under the title")
    owner: str = F("", description="Who answers for the report, shown under its title to every reader who sees it")
    tags: tuple[str, ...] = F((), description="Words to find it by: the sidebar filters the reports on them, any case")
    deprecated: bool | str = F(False, description="`true`, or a text saying what to use instead: the report shows a "
                                                  "warning and goes last in the list. It still opens")
    folder: str = ""  # the sub-directory of the reports directory it was read from, set by load_reports
    path: str = ""  # the file it was read from, as load_reports found it: CI annotations point there
    first_day: int = 0  # of its board's week, 0 (Monday) to 6: board.yml's (region.py), set by parse_report, never the report's
    time_zone: str | None = None  # where its board counts days, None for UTC: the same
    active: bool = F(True, validation_alias=AliasChoices("active", "actif"), description="`false` hides the report")
    datasource: str = F("default", description="A connection's name in `datasources.yml`; not with `sources`")
    sources: dict[str, SourceDef] = F({}, description="Queries on several datasources, or requests to APIs, by table "
                                                      "name: `sql` then runs in an in-memory DuckDB that holds each "
                                                      "one's rows as a table. Or the word `shared`: all those of "
                                                      "`snippets/sources.yml` in the reports folder")
    sql: str = F(description="The query: its columns are the result columns; `:name` binds a parameter "
                             "(write `cast(:name as date)`, not `:name::date`), "
                             "`{{ snippet('name') }}` inserts a snippet")
    snippets: dict[str, str] = F({}, description="SQL to reuse in `sql`, by name: `{{ snippet('name', arg='…') }}` "
                                                 "inserts it, `{{ arg }}` in its text is an argument. Those shared by "
                                                 "every report are files, `snippets/<name>.sql` in the reports folder")
    parameters: tuple[Parameter, ...] = F((), validation_alias=AliasChoices("parameters", "customParameters"),
                                          description="The values bound into the SQL")
    ranges: tuple[ParamRange, ...] = F((), description="Two date parameters entered as one period")
    rules: tuple[ParamRule, ...] = F((), description="Checks on parameter values, run in the board and again "
                                                     "before any SQL")
    # The columns of the SQL result and what users may do with each. ``fields`` is the older name.
    fields: tuple[FieldDef, ...] = F(validation_alias=AliasChoices("result_columns", "fields"),
                                     description="The columns of the SQL result, and what readers may do with each")
    aggregations: dict[str, AggregationDef] = F({}, description=(
        "Aggregate functions of the database readers may pick beside the standard ones, by the name `measures`, "
        "`view.measures` and saved views use; not with `sources`"))
    tests: tuple[DataTest, ...] = F((), description="Assertions on the SQL result, run by `yamlboard test`")
    alerts: tuple[Alert, ...] = F((), description="Limits on the report's numbers, checked by `yamlboard alert`")
    view: View = F(View(), description="What the report opens on")
    map: MapDef | None = F(None, description="The fields that place a row on a map: offers the Map view")
    graph: GraphDef | None = F(None, description="The fields that link two nodes: offers the Graph view")
    explore: ExploreDef | None = F(None, description="Lets readers look for rows of a large table, such as a log, on a page of its own")
    gantt: GanttDef | None = F(None, description="The fields that start, end and name a bar: offers the Gantt view")
    rights: tuple[str, ...] = F((), validation_alias=AliasChoices("rights", "right"),
                                description="The rights of `access.yml` a reader needs to see it, any one of them")
    formats: tuple[str, ...] = F((), description="The downloads offered: CSV, JSON, XLSX (or Excel), HTML (one file with the chart "
                                                 "and its numbers); none: all")
    numbers: NumberStyle | None = F(None, description="How its numbers are written, by example. Default: `board.yml`'s, else the language's")
    dates: DateStyle | None = F(None, description="How its days are written, by example. Default: `board.yml`'s, else the language's")
    money: MoneyStyle | None = F(None, description="Where the sign of its currencies goes, by example, whatever the currency. "
                                                   "Default: `board.yml`'s, else the language's")
    readme: str = F("", description="HTML shown under *About this report*")
    cache: int | None = F(None, description="How long a result is reused, per reader and parameter values: `10m`, "
                                            "`90s`, `2h`; `off`: always run. Unset: the datasource's `cache`, else "
                                            "the board's `--cache-ttl` (10 minutes)")
    version: VersionDef | None = F(None, description=(
        "A small query whose answer changes when the report's data does, looked at every few seconds: a result is reused only while the "
        "answer is the same, and for `cache` at most. Added to the datasource's `version`, never in place of it; `off`: neither. "
        "With `sources`, each source has its own, and only `off` is written here"))
    run: RunWhen = F(RunWhen.ON_OPEN, description=(
        "`on_request`: the board runs the report once its reader presses *Run*, and again after a parameter, the period or a filter "
        "changes: for a slow query, or one that is billed. Its result is kept for `cache`, counted from when it is ready: its rows can be shown for "
        "that long plus the query's own time after they were read"))
    translations: dict[str, Translation] = F({}, description=(
        "The report's texts in other languages, by language (`fr`): who reads the board in that language sees them "
        "(`yamlboard run --language`)"))
    filename: str | None = None
    _own: Report | None = PrivateAttr(None)  # the report as its file has it, of one ``told`` made

    @field_validator("numbers", "dates", "money", mode="before")
    @classmethod
    def _by_example(cls, value: Any, info: ValidationInfo) -> str | None:
        return region.example(value, info.field_name)

    @field_validator("run", mode="before")
    @classmethod
    def _run(cls, value: Any) -> Any:
        return value if value in list(RunWhen) else RunWhen.ON_OPEN  # before 1.18, the key was ignored, whatever it held

    @property
    def on_request(self) -> bool:
        return self.run is RunWhen.ON_REQUEST

    @field_validator("explore", mode="before")
    @classmethod
    def _explore(cls, value: Any) -> Any:
        return ExploreDef.read(value)

    @field_validator("sources", mode="before")
    @classmethod
    def _sources(cls, value: Any) -> Any:
        if value == SHARED:  # ``parse_report`` had no folder to read them from
            raise ValueError(f"`{SHARED}` reads {sn.SOURCES} of the reports folder, and this report is open on its own, "
                             "without its folder")
        if isinstance(value, str):
            raise ValueError(f"{value!r} is neither tables by name nor the word {SHARED}")  # noqa: TRY004 — pydantic's
        return value

    @field_validator("translations")
    @classmethod
    def _translations(cls, value: dict[str, Translation]) -> dict[str, Translation]:
        if wrong := [lang for lang in value if lang not in LANGUAGES]:
            raise ValueError(f"{wrong[0]!r} is not a language of the board, which has {', '.join(LANGUAGES)}")
        return value

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Trimmed, each once whatever its case."""
        if not all(tags := [t.strip() for t in value]):
            raise ValueError("a tag is empty")
        return tuple({t.casefold(): t for t in reversed(tags)}[k] for k in dict.fromkeys(t.casefold() for t in tags))

    @field_validator("deprecated", mode="before")
    @classmethod
    def _deprecated(cls, value: Any) -> bool | str:
        if not isinstance(value, bool | str):
            raise ValueError("true, false, or a text saying what to use instead")  # noqa: TRY004 — pydantic's
        return value.strip() if isinstance(value, str) else value

    @field_validator("version", mode="before")
    @classmethod
    def _version(cls, value: Any) -> Any:
        return version_of(value)

    @field_serializer("version")
    def _version_written(self, value: VersionDef | None) -> Any:
        return False if value is NO_VERSION else value  # as it is read

    @field_validator("cache", mode="before")
    @classmethod
    def _cache(cls, value: Any) -> int | None:
        return cache_seconds(value)

    @model_validator(mode="before")
    @classmethod
    def _from_legacy(cls, data: Any) -> Any:
        """Map the legacy structural keys (form types, validators, slice, options) onto the canonical ones."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        if data.get("sources"):
            if data.get("datasource"):
                raise ValueError("datasource and sources: write one of them (each source names its own datasource)")
            data["datasource"] = ""  # none: never the default connection by mistake
        elif data.get("sources", 0) is None:  # `sources:` with nothing after it
            del data["sources"]
        if "customParametersFormType" in data and "ranges" not in data:
            forms = data.pop("customParametersFormType") or []
            data["ranges"] = ([f for f in forms if not isinstance(f, dict) or str(f.get("type", "")).upper() == "DATE_RANGE"]
                              if isinstance(forms, list) else forms)
        if "customParametersValidators" in data and "rules" not in data:
            data["rules"] = data.pop("customParametersValidators") or []
        if ("slice" in data or "options" in data) and "view" not in data:
            slice_ = _mapping(data.pop("slice", None), "slice")
            chart = _mapping(_mapping(data.pop("options", None), "options").get("chart"), "options.chart").get("type")
            view = {k: slice_[k] for k in ("rows", "columns", "measures") if slice_.get(k)}
            if chart:
                view["chart"] = chart
            data["view"] = view
        for key in ("rights", "right"):
            if isinstance(data.get(key), list):
                data[key] = [str(r) for r in data[key]]
        return data

    @model_validator(mode="after")
    def _consistent(self) -> Report:
        problems: list[str] = []
        for kind, key, names in (("field", "result_columns", [f.name for f in self.fields]),
                                 ("parameter", "parameters", [p.name for p in self.parameters])):
            dupes = sorted({n for n in names if names.count(n) > 1})
            if dupes:
                problems.append(Said(f"duplicate {kind} names: {', '.join(dupes)}", (key, _again(names, dupes[0]), "name")))

        alert_names = [a.name for a in self.alerts]
        if dupes := sorted({n for n in alert_names if alert_names.count(n) > 1}):
            problems.append(Said(f"duplicate alert names: {', '.join(dupes)}", ("alerts", _again(alert_names, dupes[0]), "name")))

        if self.aggregations:
            self._offer_custom()
        fields = self.field_map
        places = {f.name: ("result_columns", i) for i, f in enumerate(self.fields)}
        problems += _aggregation_problems(self.aggregations, fields, places)
        if self.aggregations and self.sources:
            problems.append(Said("aggregations: a report with `sources` is computed in an in-memory DuckDB, which has none of "
                                 "its databases' functions: call the function in a source's `sql`", ("aggregations",)))
        if self.version not in (None, NO_VERSION) and self.sources:
            problems.append(Said("version: a report with `sources` has none of its own: write it in each source", ("version",)))
        for i, name in enumerate(self.view.rows):
            if name not in fields or not fields[name].groupable_rows:
                problems.append(Said(f"view.rows: {name!r} is not a field with groupable_rows", ("view", "rows", i),
                                     [f.name for f in fields.values() if f.groupable_rows]))
        for i, name in enumerate(self.view.columns):
            if name not in fields or not fields[name].groupable_columns:
                problems.append(Said(f"view.columns: {name!r} is not a field with groupable_columns", ("view", "columns", i),
                                     [f.name for f in fields.values() if f.groupable_columns]))
        if self.view.share:
            split = fields.get(self.view.columns[0]) if self.view.columns else None
            if not self.view.columns:
                problems.append(Said("view.share: the chart has no split: name its field in view.columns", ("view", "share")))
            elif split and split.type.temporal:
                problems.append(Said(f"view.share: {split.name!r} is a date, the values of a share are not dates", ("view", "share")))
        for name, grain in self.view.grains.items():
            if name not in fields or grain not in fields[name].grains:
                problems.append(Said(f"view.grains: {grain.value!r} is not a grain of field {name!r}", ("view", "grains", name),
                                     [g.value for g in fields[name].grains] if name in fields else None))
        for i, m in enumerate(self.view.measures):
            at = ("view", "measures", i)
            if isinstance(m.aggregation, CustomAggregation) and m.aggregation not in self.aggregations:
                problems.append(Said(f"view.measures: {unknown_aggregation(m.aggregation)}", (*at, "aggregation"),
                                     _known(self.aggregations)))
                continue
            if m.field == "*":
                if m.aggregation is not Aggregation.COUNT:
                    problems.append(Said(f"view.measures: '*' only supports count, not {m.aggregation.value}", (*at, "aggregation"),
                                         ["count"]))
            elif m.field not in fields or m.aggregation not in fields[m.field].measures:
                problems.append(_not_offered(f"view.measures: {m.aggregation.value} of {m.field!r} is not allowed by the field", m, fields, at))

        for i, a in enumerate(self.alerts):  # a standard one the field does not allow: ``alerts.problems``, where alerts are checked
            if isinstance(agg := a.measure.aggregation, CustomAggregation):
                at = ("alerts", i, "measure")
                if agg not in self.aggregations:
                    problems.append(Said(f"alert {a.name!r}: {unknown_aggregation(agg)}", (*at, "aggregation"), _known(self.aggregations)))
                elif a.measure.field not in fields or agg not in fields[a.measure.field].measures:
                    problems.append(_not_offered(f"alert {a.name!r}: {agg.value} of {a.measure.field!r} is not allowed by the field",
                                                 a.measure, fields, at))

        if self.map:
            for role in ("lat", "lon"):
                name = getattr(self.map, role)
                if name not in fields or not fields[name].type.numeric:
                    problems.append(Said(f"map.{role}: {name!r} is not a number field", ("map", role),
                                         [f.name for f in fields.values() if f.type.numeric]))
            if self.map.label and self.map.label not in fields:
                problems.append(Said(f"map.label: {self.map.label!r} is not a field", ("map", "label"), fields))
        if self.graph:
            for role in ("source", "target", "source_kind", "target_kind", "label"):
                name = getattr(self.graph, role)
                if name and name not in fields:
                    problems.append(Said(f"graph.{role}: {name!r} is not a field", ("graph", role), fields))
        if self.gantt:
            for role in ("start", "end", "planned_start", "planned_end"):
                name = getattr(self.gantt, role)
                if name is not None and (name not in fields or not fields[name].type.temporal):
                    problems.append(Said(f"gantt.{role}: {name!r} is not a date or timestamp field", ("gantt", role),
                                         [f.name for f in fields.values() if f.type.temporal]))
            for role in ("label", "color"):
                name = getattr(self.gantt, role)
                if name is not None and name not in fields:
                    problems.append(Said(f"gantt.{role}: {name!r} is not a field", ("gantt", role), fields))
            if (self.gantt.planned_start is None) != (self.gantt.planned_end is None):
                problems.append(Said("gantt: planned_start and planned_end go together", ("gantt",)))

        for f in self.field_map.values():
            for key in ("filters", "parameters") if f.link else ():
                for name, source in getattr(f.link, key).items():
                    if source not in self.field_map:
                        problems.append(Said(f"link of field {f.name!r}: {source!r} is not a field of this report",
                                             (*places[f.name], "link", key, name), self.field_map))
        if not problems:  # the filter checks read the fields: only once they are sound
            from yamlboard.query import (  # query imports this module
                Filter,
                NotAllowed,
                _check_filter,
                coerce_value,
                view_problem,
            )

            if problem := view_problem(self):
                problems.append(Said(problem, ("view", "measures" if problem.startswith("view.measures") else
                                               "share" if problem.startswith("view.share") else "chart")))
            for v in self.view.share.values if self.view.share else ():
                try:
                    coerce_value(fields[self.view.columns[0]].type, v, self.view.columns[0])
                except NotAllowed as e:
                    problems.append(Said(f"view.share: {e}", ("view", "share", "values")))
                if isinstance(v, bool) and fields[self.view.columns[0]].type is FieldType.STRING:
                    word = "Yes" if v else "No"
                    problems.append(Said(f"view.share: YAML reads an unquoted Yes, No, On, Off, True or False as true or false: "
                                         f"quote it (values: [\"{word}\"]), or give {self.view.columns[0]!r} `type: boolean`",
                                         ("view", "share", "values")))

            for i, vf in enumerate(self.view.filters):
                try:
                    _check_filter(self, Filter(vf.field, vf.op, vf.values))
                except NotAllowed as e:
                    problems.append(Said(f"view.filters: {e}", ("view", "filters", i)))

        params = {p.name for p in self.parameters}
        applied: set[str] = set()
        for i, r in enumerate(self.ranges):
            problems += [Said(f"ranges: unknown parameter {n!r}", ("ranges", i, key), params)
                         for key, n in (("start", r.start), ("end", r.end)) if n not in params]
            if r.field is not None:
                if r.field not in fields or not fields[r.field].type.temporal:
                    problems.append(Said(f"ranges: {r.field!r} is not a date or timestamp field", ("ranges", i, "field"),
                                         [f.name for f in fields.values() if f.type.temporal]))
                applied |= {r.start, r.end}
        reserved = sorted(p for p in params if p.lower().startswith("yb_"))
        if reserved:
            problems.append(Said(f"parameter names starting with yb_ are reserved: {', '.join(reserved)}",
                                 self._parameter(reserved[0])))
        reserved = sorted(p for p in params if p.lower().startswith(READER_PREFIX))
        if reserved:
            problems.append(Said(f"parameter names starting with {READER_PREFIX} are the signed-in reader's values "
                                 f"(access.yml `reader`), not parameters: {', '.join(reserved)}", self._parameter(reserved[0])))
        by_name = self.param_map
        for i, r in enumerate(self.rules):
            unknown = [(key, n) for key, n in (("param", r.param), *([("other", r.other)] if r.other else ())) if n not in params]
            problems += [Said(f"rules: unknown parameter {n!r}", ("rules", i, key), params) for key, n in unknown]
            if not unknown:
                problems += [under("", p, "rules", i) for p in _rule_problems(r, by_name)]

        problems += _explore_problems(self)
        problems += _choices_problems(self)
        problems += _translation_problems(self)
        problems += [under("", p, "sources") for p in _source_problems(self.sources)]
        for n, s in self.sources.items():   # the request would get the day, and the SQL the reader's value
            if both := sorted(params & set(s.request.dates if s.request else ())):
                problems.append(Said(f"sources.{n}.request.dates: {both[0]!r} is a parameter of the report too: give the date another name",
                                     ("sources", n, "request", "dates", both[0])))
        used = {b for b in sql_binds(self.sql).union(*(s.binds for s in self.sources.values()))
                if not b.startswith(READER_PREFIX)}
        for where, at, sql in (("", ("sql",), self.sql),
                               *((f"sources.{n}: ", ("sources", n, "sql"), s.sql or "") for n, s in self.sources.items())):
            if outside := _reader_outside_in(sql):
                problems.append(Said(f"{where}reader values are lists, used only as IN (:{outside[0]}) or NOT IN (…): "
                                     f"{', '.join(':' + b for b in outside)}", at))
            problems += [Said(f"{where}parameter {b!r} is `multiple`, a list: write it IN (:{b}) or NOT IN (:{b})", at)
                         for b in _outside_in(sql) if b in by_name and by_name[b].multiple]
        for p in self.parameters:
            if p.multiple and not p.required:
                problems.append(Said(f"parameter {p.name!r}: `multiple` needs `required: true`: with no value, the SQL would keep no row, which reads "
                                     "as an empty report. For a list that may be left empty, use a field's filter", (*self.place_of(p), "multiple")))
            for n, s in self.sources.items():
                if p.multiple and s.request and p.name in s.request.parameters:
                    problems.append(Said(f"sources.{n}.request: parameter {p.name!r} is `multiple`, and a request takes one value", ("sources", n, "request")))
        if used - params:
            where = "sql or a request" if any(s.request for s in self.sources.values()) else "sql"
            problems.append(Said(f"{where} uses undeclared parameters: {', '.join(sorted(used - params))}",
                                 self._user_of(min(used - params)), sorted(params)))
        if params - used - applied:
            problems.append(Said(f"parameters never used in sql: {', '.join(sorted(params - used - applied))}",
                                 self._parameter(min(params - used - applied))))
        if used & applied:
            problems.append(Said(f"parameters both in sql and applied by ranges.field: {', '.join(sorted(used & applied))}",
                                 self._parameter(min(used & applied))))

        if problems:
            raise ValueError(joined(problems))
        self._on_the_board_s_clock()
        return self

    def _on_the_board_s_clock(self) -> None:
        """Each field and parameter knows the board's zone, for the functions that see it alone."""
        for key in ("fields", "parameters"):
            mine = tuple(x.model_copy() for x in getattr(self, key))
            for x in mine:
                x._board = self.time_zone
            self.__dict__[key] = mine

    def placed(self, board: region.Board) -> Report:
        """This report as one of ``board``: its weeks and its zone."""
        out = self.model_copy(update={"first_day": board.week, "time_zone": board.zone})
        out._on_the_board_s_clock()
        return out

    def _parameter(self, name: str) -> tuple[Any, ...]:
        """The place of a parameter's name."""
        return "parameters", [p.name for p in self.parameters].index(name), "name"

    def _user_of(self, bind: str) -> tuple[Any, ...]:
        """The place of the SQL, or of the source, that uses ``:bind``."""
        source = next((n for n, s in self.sources.items() if bind in s.binds), None)
        return ("sql",) if source is None or bind in sql_binds(self.sql) else ("sources", source)

    def _offer_custom(self) -> None:
        """Each field that lists no ``measures`` offers the declared aggregations that apply to it. The list stays
        unset, as ``FieldDef`` leaves its default one."""
        fields = []
        for f in self.fields:
            if "measures" not in f.model_fields_set and (extra := custom_measures(self.aggregations, f)):
                kept = tuple(a for a in f.measures if not isinstance(a, CustomAggregation))
                f = f.model_copy()
                f.__dict__["measures"] = (*kept, *extra)
            fields.append(f)
        self.__dict__["fields"] = tuple(fields)

    @property
    def own(self) -> Report:
        """The report with the texts of its file, whatever language ``told`` gave it: what is written to a file, and what a
        key or a file's column is made of."""
        return self._own or self

    def told(self, lang: str) -> Report:
        """The report with its texts in ``lang``, those it has no translation of as they are. Only texts change; the report
        itself does not, and ``own`` gives it back."""
        own = self.own
        if (t := own.translations.get(lang)) is None:
            return own

        def said(item: Any, texts: Any) -> Any:
            return item.model_copy(update={"label": texts.label}) if texts and texts.label else item

        fields = []
        for f in own.fields:
            texts = t.fields.get(f.name)
            f = said(f, texts)
            if texts and texts.link.label and f.link:
                f = f.model_copy(update={"link": said(f.link, texts.link)})
            fields.append(f)
        changed: dict[str, Any] = {k: v for k in ("title", "description", "readme") if (v := getattr(t, k))}
        if t.deprecated and own.deprecated:
            changed["deprecated"] = t.deprecated
        if t.view.share.label and own.view.share:
            changed["view"] = own.view.model_copy(update={"share": said(own.view.share, t.view.share)})
        out = own.model_copy(update=changed | {
            "fields": tuple(fields),
            "parameters": tuple(said(p, t.parameters.get(p.name)) for p in own.parameters),
            "aggregations": {k: said(a, t.aggregations.get(k)) for k, a in own.aggregations.items()}})
        out._own = own
        return out

    def names(self) -> set[str]:
        """Its ``name`` in every language: what an address may call it."""
        return {self.own.name, *(self.told(lang).name for lang in self.translations)}

    def untranslated(self) -> dict[str, list[str]]:
        """The texts of the report that each of its ``translations`` leaves out, by language."""
        own, out = self.own, {}
        for lang, t in own.translations.items():
            missing = [k for k in ("title", "description", "readme") if getattr(own, k) and not getattr(t, k)]
            if isinstance(own.deprecated, str) and own.deprecated and not t.deprecated:
                missing.append("deprecated")
            for f in own.field_map.values():
                texts = t.fields.get(f.name, FieldTexts())
                missing += [f"fields.{f.name}.label"] * bool(f.label and not texts.label)
                missing += [f"fields.{f.name}.link.label"] * bool(f.link and f.link.label and not texts.link.label)
            for kind, items in (("parameters", own.param_map), ("aggregations", own.aggregations)):
                texts = getattr(t, kind)
                missing += [f"{kind}.{k}.label" for k, x in items.items() if x.label and not (k in texts and texts[k].label)]
            if own.view.share and own.view.share.label and not t.view.share.label:
                missing.append("view.share.label")
            if missing:
                out[lang] = missing
        return out

    @property
    def deprecation(self) -> str:
        """What a deprecated report says of itself; empty when it is not."""
        if not self.deprecated:
            return ""
        return tr("This report is deprecated.") + (f" {self.deprecated}" if isinstance(self.deprecated, str) else "")

    @property
    def name(self) -> str:
        """How the report list shows it: ``folder - title``, the title alone at the top of the directory."""
        return f"{self.folder} - {self.title}" if self.folder else self.title

    @property
    def field_map(self) -> dict[str, FieldDef]:
        return {f.name: f for f in self.fields if not f.exclude}

    @property
    def reader_values(self) -> list[str]:
        """The signed-in reader's values the SQL, or a source's, binds (``:reader_<name>``): the board's row-level
        security."""
        return list(dict.fromkeys([*(n for s in self.sources.values() for n in s.reader_values),
                                   *reader_binds(self.sql)]))

    @property
    def param_map(self) -> dict[str, Parameter]:
        return {p.name: p for p in self.parameters}

    @property
    def searched(self) -> list[Parameter | FieldDef]:
        """The parameters and the fields that have ``choices``."""
        return [x for x in (*self.parameters, *self.field_map.values()) if x.choices]

    def place_of(self, item: Parameter | FieldDef) -> tuple[Any, ...]:
        """Where a parameter or a field is in the file."""
        key, items = ("result_columns", self.fields) if isinstance(item, FieldDef) else ("parameters", self.parameters)
        return key, [x.name for x in items].index(item.name)

    def default_grain(self, name: str) -> Grain | None:
        """The view's grain for a field, else the field's first grain, else none (raw values).

        Used when the period shown is unknown: ``query.default_grain`` picks the grain from the period.
        """
        field = self.field_map.get(name)
        if name in self.view.grains:
            return self.view.grains[name]
        return field.grains[0] if field and field.grains else None



def _again(names: Sequence[str], name: str) -> int:
    """The second place of ``name``."""
    return names.index(name, names.index(name) + 1)


def _not_offered(text: str, m: MeasureDef, fields: Mapping[str, FieldDef], at: tuple[Any, ...]) -> Said:
    """A measure of a field that is none (its place is ``field``), or that does not offer it."""
    if m.field in fields:
        return Said(text, (*at, "aggregation"), [a.value for a in fields[m.field].measures])
    return Said(text, (*at, "field"), fields)


def _source_problems(sources: Mapping[str, SourceDef]) -> list[str]:
    """The names no table of the joining DuckDB can have."""
    problems = [Said(f"sources: {n!r} is not a table name (letters, digits and _, a letter first, 63 at most)", (n,))
                for n in sources if not _SOURCE_NAME.fullmatch(n)]
    problems += [Said(f"sources: names starting with yb_ are reserved: {n!r}", (n,)) for n in sources if n.lower().startswith("yb_")]
    lower = [n.lower() for n in sources]
    if dupes := sorted({n for n in lower if lower.count(n) > 1}):
        problems.append(Said(f"sources: the same table name in another case: {', '.join(dupes)}",
                             ([*sources][_again(lower, dupes[0])],)))
    return problems


def _translation_problems(report: Report) -> list[str]:
    """What ``translations`` names that the report has not: it would never show. Not the share line's label: a view kept from
    the page may have none, and get one again."""
    out = []
    known = {"field": {f.name for f in report.fields}, "parameter": set(report.param_map), "aggregation": set(report.aggregations)}
    linked = {f.name for f in report.fields if f.link}
    for lang, t in report.translations.items():
        at = f"translations.{lang}"
        for kind, names in known.items():
            out += [Said(f"{at}.{kind}s: unknown {kind} {n!r}", ("translations", lang, f"{kind}s", n), sorted(names))
                    for n in getattr(t, f"{kind}s") if n not in names]
        out += [Said(f"{at}.fields.{n}.link: the field has no link", ("translations", lang, "fields", n, "link"))
                for n, f in t.fields.items() if f.link.label and n in known["field"] - linked]
    return out


def _rule_problems(r: ParamRule, params: dict[str, Parameter]) -> list[str]:
    """What makes a rule unusable on its parameter's type: it would fail on the first run, not at load."""
    ptype = params[r.param].type
    where, at = f"rules: {r.rule.value} on {r.param!r} ({ptype.value})", ("value",)
    number = isinstance(r.value, int | float) and not isinstance(r.value, bool)
    if r.rule in (Rule.MIN, Rule.MAX):
        if ptype.numeric:
            return [] if number else [Said(f"{where}: {r.value!r} is not a number", at)]
        if ptype.temporal:
            try:
                times.parse_timestamp(r.value) if ptype is FieldType.TIMESTAMP else times.parse_date(r.value)
            except ValueError:
                return [Said(f"{where}: {r.value!r} is not an ISO-8601 {ptype.value}", at)]
            return []
        return [Said(f"{where}: needs a number, date or timestamp parameter", ("param",))]
    if r.rule in (Rule.MIN_LENGTH, Rule.MAX_LENGTH):
        return [] if isinstance(r.value, int) and not isinstance(r.value, bool) and r.value >= 0 else [
            Said(f"{where}: {r.value!r} is not a length", at)]
    if r.rule is Rule.PATTERN:
        try:
            re.compile(str(r.value))
        except re.error as e:
            return [Said(f"{where}: invalid pattern: {e}", at)]
        return []
    # max_days, max_hours: a span between two dates or timestamps
    problems = [] if number and r.value >= 0 else [
        Said(f"{where}: {r.value!r} is not a number of {r.rule.value[4:]}", at)]
    for key, n in (("param", r.param), ("other", r.other)):
        if n and not params[n].type.temporal:
            problems.append(Said(f"rules: {r.rule.value} needs date or timestamp parameters, {n!r} is {params[n].type.value}", (key,)))
    if r.other and ptype.temporal and params[r.other].type.temporal and params[r.other].type is not ptype:
        problems.append(Said(f"{where}: {r.other!r} is {params[r.other].type.value}, both ends must be the same type", ("other",)))
    return problems


SHARED = "shared"  # `sources: shared`


def is_theme(path: Path) -> bool:
    """Whether a ``theme.yml`` is the board's theme, and not a report of that name, which yamlboard 1.10 and before read:
    a report has its query."""
    try:
        data = yaml_text.load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return True  # theme.load says what is wrong
    return not (isinstance(data, dict) and "sql" in data)


def _expand_snippets(data: dict[str, Any], text: str, source: str, shared: Mapping[str, sn.Snippet]) -> dict[str, Any]:
    """``data`` with the snippets of its ``sql``, and of each source's, expanded. A shape the model refuses is left
    for it to report."""
    own = data.get("snippets") or {}
    if not isinstance(own, dict) or not all(isinstance(x, str) for item in own.items() for x in item):
        return data
    known = {**shared, **{k: sn.Snippet(f"snippets.{k}", v) for k, v in own.items()}}
    whole = sn.Budget(most) if (most := getattr(shared, "most", None)) else None

    def expanded(node: dict[str, Any], *keys: str | int) -> dict[str, Any]:
        """``node``, the mapping under ``keys``, its ``sql`` expanded."""
        if not isinstance(node, dict) or not isinstance(node.get("sql"), str):
            return node
        try:
            return {**node, "sql": sn.expand(node["sql"], known, whole)}
        except sn.SnippetError as e:
            line = _sql_line(text, e.line, *keys)
            where = f"{'.'.join(map(str, (*keys, 'sql')))} line {e.line}" if line is None else f"line {line}"
            raise ReportError(Said(f"{source}: {where}: {e}", (*keys, "sql"), line=line, bare=str(e))) from e

    data = expanded(data)
    if isinstance(data.get("sources"), dict):
        data = {**data, "sources": {k: expanded(v, "sources", str(k)) for k, v in data["sources"].items()}}
    for key in ("parameters", "customParameters", "result_columns", "fields"):
        items = data.get(key)
        if isinstance(items, list) and any(isinstance(x, dict) and isinstance(x.get("choices"), dict) for x in items):
            data = {**data, key: [{**x, "choices": expanded(x["choices"], key, i, "choices")} if isinstance(x, dict) and
                                  isinstance(x.get("choices"), dict) else x for i, x in enumerate(items)]}
    return data


def shared_sources(shared: sn.Shared) -> dict[str, SourceDef]:
    """The sources of the folder's ``snippets/sources.yml``, their snippets expanded: what ``sources: shared`` stands for.
    ``SharedSourcesError``: the file is wrong; ``ReportError``: there is none."""
    if shared.read is not None:  # once for all the reports of a folder
        return shared.read
    path = shared.sources
    try:
        data = _shared_text(path)
        if data is None:
            raise SharedSourcesError(f"{path}: cannot be read as sources: it is empty")
        if _is_report(data):
            raise ReportError(f"sources: shared reads {sn.SOURCES}, but that file is a report (it has its own `sql`): "
                              "move the report, and write the sources there")
        if not isinstance(data, dict):
            raise SharedSourcesError(f"{path}: expected the sources by table name, as under `sources:` in a report")
        if set(data) == {"sources"} and isinstance(data["sources"], dict) and "datasource" not in data["sources"]:
            raise SharedSourcesError(f"{path}: write the table names at the top level, without `sources:` above them")
        text = path.read_text(encoding="utf-8")
        found, problems = {}, []
        whole = sn.Budget(shared.most) if shared.most else None
        for name, node in data.items():
            if isinstance(node, dict) and isinstance(node.get("sql"), str):
                try:
                    node = {**node, "sql": sn.expand(node["sql"], shared, whole)}
                except sn.SnippetError as e:
                    line = _sql_line(text, e.line, str(name))
                    problems.append(Said(f"{name}.sql line {e.line}: {e}" if line is None else f"line {line}: {e}", (name, "sql"),
                                         line=line, bare=str(e)))
                    continue
            try:
                found[str(name)] = SourceDef.model_validate(node)
            except ValidationError as e:
                found_ = [under("", p, name) for p in [*refused(e), *_misspelt(e, node, "SourceDef")]]
                text_ = "; ".join([*(f"{'.'.join((str(name), *map(str, err['loc'])))}: {err['msg'].removeprefix('Value error, ')}" for err in e.errors()),
                                   *(f"{name}: {said}" for said in _misspelt(e, node, "SourceDef"))])
                problems.append(Said(text_, parts=found_))
        problems += _source_problems({str(n): found.get(str(n)) for n in data})
        if problems:
            parts = [q for p in problems for q in (getattr(p, "parts", ()) or (p,))]
            raise SharedSourcesError(Said(f"{path}: {'; '.join(problems)}", parts=parts))
        shared.read = found
        return found
    except (FileNotFoundError, NotADirectoryError) as e:
        raise ReportError(f"sources: shared reads {sn.SOURCES}, and there is none in {path.parents[1]}") from e


def _shared_text(path: Path) -> Any:
    """What the YAML of ``snippets/sources.yml`` holds."""
    try:
        return yaml_text.load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise SharedSourcesError(f"{path}: invalid YAML: {e}") from e
    except (UnicodeDecodeError, IsADirectoryError, PermissionError) as e:
        raise SharedSourcesError(f"{path}: cannot be read: {yaml_text.unread(e)}") from None


def _is_report(data: Any) -> bool:
    """A file named as the shared sources' that is a report, as one there was before they existed. A source may be named
    ``sql``: it is then a mapping, not a text."""
    return isinstance(data, dict) and isinstance(data.get("sql"), str)


def _sql_line(text: str, line: int, *keys: str | int) -> int | None:
    """The line of the file, from 1, of ``line`` of the ``sql`` under ``keys``; where ``sql`` starts when YAML folded
    its lines (any style but ``|``); None when it is not a key of its own."""
    node = yaml.compose(text, yaml.SafeLoader)
    for name in (*keys, "sql"):
        if isinstance(name, int):  # a list's, which ``_expand_snippets`` went through
            node = node.value[name] if isinstance(node, yaml.SequenceNode) else None
            continue
        node = next((v for k, v in node.value if k.value == name), None) if isinstance(node, yaml.MappingNode) else None
    # a block's text starts on the line after its mark
    return None if node is None else node.start_mark.line + 1 + (line if node.style == "|" else 0)


def _misspelt(e: ValidationError, data: Any, model: str = "") -> list[Said]:
    """The keys written beside a missing one that are probably it, misspelt."""
    from yamlboard import strict  # it reads this module

    return list(strict.misspelt(data, [err["loc"][:-1] for err in e.errors() if err["type"] == "missing"], model))


def parse_report(text: str, source: str = "<text>", shared: Mapping[str, sn.Snippet] | None = None) -> Report:
    """A report from YAML text; ``source`` names it in error messages, ``shared`` are the snippets of its folder."""
    try:
        data = yaml_text.load(text)
    except yaml.YAMLError as e:
        raise ReportError(f"{source}: invalid YAML: {e}") from e
    if not isinstance(data, dict):
        raise ReportError(f"{source}: expected a mapping at the top level")
    if data.get("sources") == SHARED and isinstance(shared, sn.Shared):
        try:
            data = {**data, "sources": shared_sources(shared)}
        except SharedSourcesError:
            raise
        except ReportError as e:
            raise ReportError(Said(f"{source}: {e}", ("sources",), bare=str(e))) from e
    data = _expand_snippets(data, text, source, {} if shared is None else shared)  # an empty one has a limit too
    if isinstance(shared, sn.Shared):  # its board's; a report's own `numbers` and `dates` win
        data = {**shared.formats, **{k: v for k, v in data.items() if v is not None or k not in shared.formats}, "first_day": shared.first_day,
                "time_zone": shared.time_zone}
    else:
        data = {**data, "first_day": region.MONDAY, "time_zone": None}
    try:
        return Report.model_validate(data)
    except ValidationError as e:
        details = "; ".join([*(f"{'.'.join(map(str, err['loc'])) or 'report'}: {err['msg'].removeprefix('Value error, ')}" for err in e.errors()), *(meant := _misspelt(e, data))])
        raise ReportError(Said(f"{source}: {details}", parts=[*refused(e), *meant])) from e
    except (TypeError, AttributeError) as e:  # a shape no validator expected: this file fails, not the directory
        raise ReportError(f"{source}: malformed report: {e}") from e


def read_report(path: Path) -> str:
    """The text of a report's file; a ``ReportError`` when it cannot be read: that file's mistake, not its folder's."""
    try:
        return path.read_text(encoding="utf-8")
    except OSError as e:
        raise ReportError(f"{path}: cannot be read: {e.strerror or e}") from e
    except UnicodeDecodeError:
        raise ReportError(f"{path}: cannot be read as UTF-8") from None


def load_report(path: str | Path, root: str | Path | None = None) -> Report:
    """The report of a file. ``root``: the reports folder, whose ``snippets/`` it may call; by default the nearest
    folder above the file with a ``datasources.yml``, else with a ``board.yml``, else the file's own."""
    path = Path(path)
    if root is None:
        root = next((d for d in path.resolve().parents if (d / DATASOURCES_FILE).is_file()), None) or region.above(path) or path.parent
    return _load(path, sn.shared(Path(root)))


def _load(path: Path, shared: sn.Shared) -> Report:
    return parse_report(read_report(path), str(path), shared)


def load_reports(directory: str | Path, before: Callable[[], None] | None = None, most: int | None = None) -> tuple[dict[str, Report], dict[str, str]]:
    """Every ``*.yml``/``*.yaml`` in ``directory`` and its sub-directories (not hidden ones): (reports by id,
    errors by file). A report's ``folder`` is its sub-directory, ``a/b`` two levels down. ``before`` runs before each one; ``most``: ``snippets.Shared``'s."""
    root = Path(directory)
    reports: dict[str, Report] = {}
    errors: dict[str, str] = {}
    shared, board = sn.shared(root), region.find(root)
    shared.most = most
    wrong, without = _wrong_sources(shared), []  # the mistake of the shared sources, the files that need them
    for path in sorted(root.rglob("*.y*ml")):
        rel = path.relative_to(root)
        top = rel.parent == Path()
        if (path.suffix not in (".yml", ".yaml") or (top and path.stem in {Path(f).stem for f in (DATASOURCES_FILE, ACCESS_FILE, CHANNELS_FILE)})
                or any(part.startswith(".") for part in rel.parts) or (top and path.name in THEME_FILES and is_theme(path))
                or (top and path == board)):
            continue
        if path == shared.sources and (wrong or shared.read is not None):
            continue  # not a report
        if before is not None:
            before()
        try:
            report = _load(path, shared).model_copy(update={"folder": "" if top else rel.parent.as_posix(),
                                                            "path": str(path)})
        except SharedSourcesError:
            without.append(rel.as_posix())
            continue
        except ReportError as e:
            errors[str(path)] = said_of(e)
            continue
        if report.id in reports:
            errors[str(path)] = Said(f"{path}: duplicate report id {report.id!r}", ("id",), bare=f"duplicate report id {report.id!r}")
            continue
        reports[report.id] = report
    if wrong:
        left = f" (not loaded without it: {', '.join(without)})" if without else ""
        errors[str(shared.sources)] = Said(wrong + left, wrong.path, wrong.allowed, wrong.line, wrong.parts, wrong.bare + left)
    return reports, errors


def _wrong_sources(shared: sn.Shared) -> Said | None:
    """What is wrong in the folder's shared sources, whether a report reads them or not."""
    try:
        shared_sources(shared)
    except SharedSourcesError as e:
        return said_of(e)
    except ReportError:  # none, or a report of that name: said to the report that asks for them
        pass
    return None
