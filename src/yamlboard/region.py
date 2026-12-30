"""``board.yml``, beside the reports: the board's regional settings. Today, the first day of its week.

It changes totals, not only their looks, so every command reads it where the reports are read (``snippets.Shared``), and a
wrong file stops the command: never a silent return to Monday. Design: docs/design/region.md.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from yamlboard.names import BOARD_FILE, BOARD_FILES, RegionError

MONDAY = 0
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")  # as ``date.weekday()`` counts them
_SATURDAY = ("ar-EG",)
_SUNDAY = ("ar-SA", "en-CA", "en-IN", "en-US", "en-ZA", "es-CO", "es-MX", "fr-CA", "he-IL", "hi-IN", "id-ID", "ja-JP", "ko-KR",
           "pt-BR", "pt-PT", "th-TH", "zh-HK", "zh-TW")
_MONDAY = ("ar-AE", "ar-MA", "cs-CZ", "da-DK", "de-AT", "de-CH", "de-DE", "el-GR", "en-AU", "en-GB", "en-IE", "en-NZ", "es-AR",
           "es-CL", "es-ES", "fi-FI", "fr-BE", "fr-CH", "fr-FR", "fr-LU", "hu-HU", "it-CH", "it-IT", "nb-NO", "nl-BE", "nl-NL",
           "pl-PL", "ro-RO", "sv-SE", "tr-TR", "uk-UA", "vi-VN", "zh-CN")
# The first day of each region's week, from Unicode's CLDR 48 (``Intl.Locale.weekInfo`` of Node 22 with ICU 78.3, 2026-12-30).
REGIONS = {**dict.fromkeys(_MONDAY, "monday"), **dict.fromkeys(_SATURDAY, "saturday"), **dict.fromkeys(_SUNDAY, "sunday")}


class Board(BaseModel):
    """What ``board.yml`` holds."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    region: str | None = Field(None, description="A language and a country, such as `fr-FR` or `en-US`: sets the keys below that "
                                                 "are not written. **It can move the first day of the week, so weekly totals**")
    first_day: Literal["monday", "saturday", "sunday"] | None = Field(
        None, description="The first day of the week: `monday`, `saturday` or `sunday`. Default: the region's, else `monday`")

    @field_validator("region")
    @classmethod
    def _known(cls, v: str | None) -> str | None:
        if v is None:
            return v
        found = {r.lower(): r for r in REGIONS}.get(v.replace("_", "-").lower())
        if not found:
            raise ValueError(f"{v!r} is not a region yamlboard knows ({', '.join(sorted(REGIONS))}). Write `first_day` alone")
        return found

    @field_validator("first_day", mode="before")
    @classmethod
    def _any_case(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v

    @property
    def week(self) -> int:
        """The first day of the week, 0 (Monday) to 6."""
        return DAYS.index(self.first_day or REGIONS.get(self.region or "", DAYS[MONDAY]))

    def said(self) -> str:
        """``weeks start on Sunday (region: en-US)``."""
        why = f"first_day: {self.first_day}" if self.first_day else f"region: {self.region}" if self.region else "no region"
        return f"weeks start on {day_name(self.week)} ({why})"


def day_name(first_day: int) -> str:
    return DAYS[first_day].capitalize()


def _is_board(path: Path) -> bool:
    """Whether the file is the board's, and not a report of that name, which yamlboard 1.13 and before read: a report has
    its query."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return True  # ``load`` says what is wrong
    return not (isinstance(data, dict) and "sql" in data)


def find(folder: str | Path) -> Path | None:
    """The settings of a reports' folder, if it has some."""
    found = [p for name in BOARD_FILES if (p := Path(folder) / name).is_file() and _is_board(p)]
    if len(found) > 1:
        raise RegionError(f"{folder}: both {BOARD_FILE} and {BOARD_FILES[1]}: keep one")
    return found[0] if found else None


def load(folder: str | Path) -> Board:
    """The settings of a reports' folder; without a file, those of a board that has none. ``RegionError``: a wrong file."""
    path = find(folder)
    if path is None:
        return Board()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise RegionError(f"{path}: expected keys such as `region` and `first_day`")
        return Board(**data)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise RegionError(f"{path}: {e}") from e
    except TypeError as e:  # a key that is not a text
        raise RegionError(f"{path}: every key is a name ({e})") from e
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg'].removeprefix('Value error, ')}" for x in e.errors())
        raise RegionError(f"{path}: {problems}") from e


def above(path: str | Path) -> Path | None:
    """The nearest folder above a file that holds a ``board.yml``."""
    return next((d for d in Path(path).resolve().parents if find(d)), None)
