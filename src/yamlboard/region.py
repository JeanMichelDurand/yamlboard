"""``board.yml``, beside the reports: the board's regional settings, how it writes numbers and dates (``formats``) and the first
day of its week.

The last one changes totals, not only their looks, so every command reads it where the reports are read (``snippets.Shared``), and a
wrong file stops the command: never a silent return to Monday. Design: docs/design/region.md.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from yamlboard import times, yaml_text
from yamlboard.formats import DATE_STYLES, MONEY_STYLES, NUMBER_STYLES, DateStyle, MoneyStyle, NumberStyle
from yamlboard.names import BOARD_FILE, BOARD_FILES, RegionError
from yamlboard.said import of, reasons, under

MONDAY = 0
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")  # as ``date.weekday()`` counts them
_SATURDAY = ("ar-EG",)
_SUNDAY = ("ar-SA", "en-CA", "en-IN", "en-US", "en-ZA", "es-CO", "es-MX", "fr-CA", "he-IL", "hi-IN", "id-ID", "ja-JP", "ko-KR",
           "pt-BR", "pt-PT", "th-TH", "zh-HK", "zh-TW")
_MONDAY = ("ar-AE", "ar-MA", "cs-CZ", "da-DK", "de-AT", "de-CH", "de-DE", "el-GR", "en-AU", "en-GB", "en-IE", "en-NZ", "es-AR",
           "es-CL", "es-ES", "fi-FI", "fr-BE", "fr-CH", "fr-FR", "fr-LU", "hu-HU", "it-CH", "it-IT", "nb-NO", "nl-BE", "nl-NL",
           "pl-PL", "ro-RO", "sv-SE", "tr-TR", "uk-UA", "vi-VN", "zh-CN")
# The first day of each region's week, from Unicode's CLDR 48 (``Intl.Locale.weekInfo`` of Node 22 with ICU 78.3, 2026-12-30).
FIRST_DAYS = {**dict.fromkeys(_MONDAY, "monday"), **dict.fromkeys(_SATURDAY, "saturday"), **dict.fromkeys(_SUNDAY, "sunday")}
# How they write a number and a day, from the same place (``Intl.NumberFormat``, ``Intl.DateTimeFormat``), but for: a space of any
# width is a narrow one; India groups its thousands by two, which the charts cannot all do; French Switzerland's decimal comma is a
# point, as in the rest of the country; Hungary's and Korea's *2026. 12. 31.* is ISO's.
_NUMBERS = {
    "1 234,56": ("cs-CZ", "de-AT", "en-ZA", "fi-FI", "fr-BE", "fr-CA", "fr-FR", "hu-HU", "nb-NO", "pl-PL", "pt-PT", "sv-SE", "uk-UA"),
    "1.234,56": ("ar-MA", "da-DK", "de-DE", "el-GR", "es-AR", "es-CL", "es-CO", "es-ES", "fr-LU", "id-ID", "it-IT", "nl-BE", "nl-NL",
                 "pt-BR", "ro-RO", "tr-TR", "vi-VN"),
    "1'234.56": ("de-CH", "fr-CH", "it-CH")}  # the others: 1,234.56
_DATES = {
    "31.12.2026": ("cs-CZ", "da-DK", "de-AT", "de-CH", "de-DE", "fi-FI", "fr-CH", "he-IL", "it-CH", "nb-NO", "pl-PL", "ro-RO", "tr-TR",
                   "uk-UA"),
    "31-12-2026": ("es-CL", "nl-NL"), "12/31/2026": ("en-US",), "2026/12/31": ("en-ZA", "ja-JP", "zh-CN", "zh-TW"),
    "2026-12-31": ("en-CA", "fr-CA", "hu-HU", "ko-KR", "sv-SE")}  # the others: 31/12/2026
_MONEY = {  # where the sign of the euro goes, from the same place
    "€ 1": ("de-AT", "de-CH", "es-AR", "es-CO", "it-CH", "nl-BE", "nl-NL", "pt-BR"),
    "€1": ("en-AU", "en-CA", "en-GB", "en-IE", "en-IN", "en-NZ", "en-US", "en-ZA", "es-CL", "es-MX", "hi-IN", "id-ID", "ja-JP", "ko-KR",
           "th-TH", "tr-TR", "zh-CN", "zh-HK", "zh-TW")}  # the others: 1 €
REGIONS = {r: {"money": next((k for k, rs in _MONEY.items() if r in rs), "1 €"),
               "first_day": day, "numbers": next((k for k, rs in _NUMBERS.items() if r in rs), "1,234.56"),
               "dates": next((k for k, rs in _DATES.items() if r in rs), "31/12/2026")} for r, day in FIRST_DAYS.items()}


UTC_NAMES = ("UTC", "Etc/UTC", "UCT", "Etc/UCT", "Universal", "Etc/Universal", "Zulu", "Etc/Zulu")


def example(value: Any, key: str) -> str | None:
    """A ``numbers``, ``dates`` or ``money`` key as its table has it. YAML reads some of the examples as what they show: a day, a number."""
    if value is None:
        return None
    styles = {"numbers": NUMBER_STYLES, "dates": DATE_STYLES, "money": MONEY_STYLES}[key]
    text = value.isoformat() if isinstance(value, date) else re.sub(r"[\u202f\u00a0]", " ", str(value)).strip()
    if isinstance(value, bool) or text not in styles:
        raise ValueError(f"{text!r}: write one of these, as it is: {', '.join(repr(k) for k in styles)}")
    return text


class Prepare(BaseModel):
    """The pages that the board reads ahead (``prepare``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dashboards: tuple[str, ...] = Field((), description="Dashboards of the folder, by name, as the board lists them")
    reports: tuple[str, ...] = Field((), description="Reports, by `id`")


class Board(BaseModel):
    """What ``board.yml`` holds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    region: str | None = Field(None, description="A language and a country, such as `fr-FR` or `en-US`: sets the keys below that "
                                                 "are not written. **It can move the first day of the week, so weekly totals**")
    first_day: Literal["monday", "saturday", "sunday"] | None = Field(
        None, description="The first day of the week: `monday`, `saturday` or `sunday`. Default: the region's, else `monday`")

    numbers: NumberStyle | None = Field(None, description="How numbers are written, by example. Default: the region's, else the language's")
    dates: DateStyle | None = Field(None, description="How a day is written, by example. Default: the region's, else the language's")

    money: MoneyStyle | None = Field(None, description="Where the sign of a currency goes, by example, whatever the currency (a field's "
                                                       "`currency`). Default: the region's, else the language's")

    @field_validator("numbers", "dates", "money", mode="before")
    @classmethod
    def _by_example(cls, v: Any, info: Any) -> str | None:
        return example(v, info.field_name)

    @field_validator("region")
    @classmethod
    def _known(cls, v: str | None) -> str | None:
        if v is None:
            return v
        found = {r.lower(): r for r in REGIONS}.get(v.replace("_", "-").lower())
        if not found:
            raise ValueError(f"{v!r} is not a region yamlboard knows ({', '.join(sorted(REGIONS))}). Write `numbers`, `dates` and `first_day` in its place")
        return found

    time_zone: str | None = Field(None, description="Where the board counts its days, hours and \"today\", by its name in the IANA list: "
                                                     "`Europe/Paris`, `America/New_York`. Default: UTC")

    @field_validator("time_zone")
    @classmethod
    def _listed(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if (zone := times.known_zone(v)) is None:
            raise ValueError(f"{v!r} is not a time zone: write its name in the IANA list, such as `Europe/Paris` or `America/New_York`, "
                             "not an offset, which changes with the season")
        return zone

    @field_validator("first_day", mode="before")
    @classmethod
    def _any_case(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v

    prepare: Prepare = Field(Prepare(), description="The pages whose results are read as soon as new data is there, before anybody opens "
                                                    "them: the dashboards first, each list in its order. Their reports need a `version`. See "
                                                    "[Cache query results](../how-to/cache.md#pages-ready-before-anybody-opens-them)")

    @property
    def prepared(self) -> bool:
        """It names pages to read ahead."""
        return bool(self.prepare.dashboards or self.prepare.reports)

    def _default(self, key: str) -> str | None:
        return REGIONS[self.region][key] if self.region else None

    @property
    def formats(self) -> dict[str, str]:
        """The ``numbers``, ``dates`` and ``money`` it sets."""
        return {k: v for k in ("numbers", "dates", "money") if (v := getattr(self, k) or self._default(k))}

    @property
    def week(self) -> int:
        """The first day of the week, 0 (Monday) to 6."""
        return DAYS.index(self.first_day or self._default("first_day") or DAYS[MONDAY])

    @property
    def zone(self) -> str | None:
        """The board's zone; None: UTC, written or not."""
        return None if self.time_zone in UTC_NAMES else self.time_zone

    def said(self) -> str:
        """``weeks start on Sunday (region: en-US)``."""
        why = f"first_day: {self.first_day}" if self.first_day else f"region: {self.region}" if self.region else "no region"
        where = f", days are counted in {self.zone}" if self.zone else ""
        return f"weeks start on {day_name(self.week)} ({why}){where}"


def day_name(first_day: int) -> str:
    return DAYS[first_day].capitalize()


def is_board(path: Path) -> bool:
    """Whether the file is the board's, and not a report of that name, which yamlboard 1.13 and before read: a report has
    its query."""
    try:
        data = yaml_text.load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return True  # ``load`` says what is wrong
    return not (isinstance(data, dict) and "sql" in data)


# The keys of a ``board.yml`` that a report ignores: ``numbers``, ``dates`` and ``money`` are its own too.
ONLY_HERE = ("region", "first_day", "time_zone")


def misplaced(data: Any, path: str | Path) -> list[str]:
    """What to say of the keys of the report at ``path`` that only ``board.yml`` may have."""
    held = [k for k in ONLY_HERE if k in data] if isinstance(data, dict) and "sql" in data else []
    if Path(path).name in BOARD_FILES:
        return [f"{k} is ignored: this file has `sql`, so it is read as a report and not as the board's settings. Give the report "
                f"another file name, and keep {k} in {BOARD_FILE} without `sql`" for k in held]
    return [f"{k} is ignored in a report: write it in {BOARD_FILE}, beside the reports, for all of them" for k in held]


def find(folder: str | Path) -> Path | None:
    """The settings of a reports' folder, if it has some."""
    found = [p for name in BOARD_FILES if (p := Path(folder) / name).is_file() and is_board(p)]
    if len(found) > 1:
        raise RegionError(f"{folder}: both {BOARD_FILE} and {BOARD_FILES[1]}: keep one")
    return found[0] if found else None


def load(folder: str | Path) -> Board:
    """The settings of a reports' folder; without a file, those of a board that has none. ``RegionError``: a wrong file."""
    path = find(folder)
    if path is None:
        return Board()
    try:
        data = yaml_text.load(path.read_text(encoding="utf-8"))
        if data is None:
            data = {}
        if isinstance(data, dict):
            return Board(**data)
        why = "expected keys such as `region` and `first_day`"
    except (OSError, UnicodeDecodeError) as e:
        why = yaml_text.unread(e)
    except yaml.YAMLError as e:
        why = of(e)
    except TypeError as e:  # a key that is not a text
        why = f"every key is a name ({e})"
    except ValidationError as e:
        why = reasons(e)
    raise RegionError(under(f"{path}: ", why))  # out of the except, whose error could quote the file


def above(path: str | Path) -> Path | None:
    """The nearest folder above a file that holds a ``board.yml``."""
    return next((d for d in Path(path).resolve().parents if find(d)), None)
