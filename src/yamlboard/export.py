"""Result downloads: CSV, JSON and Excel (``.xlsx``). An HTML file holds a chart too: ``html_report`` writes it."""

from __future__ import annotations

import contextlib
import io
import math
import os
import re
import sys
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from yamlboard import times
from yamlboard.i18n import mark
from yamlboard.names import MAX_ROWS_VAR, MOST_ROWS
from yamlboard.schema import FieldDef, FieldType, Grain

FORMATS = ("CSV", "JSON", "XLSX", "HTML")
_ALIASES = {"EXCEL": "XLSX", "XLS": "XLSX"}
LABELS = {"CSV": "CSV", "JSON": "JSON", "XLSX": "Excel", "HTML": mark("HTML page")}
MIME = {"CSV": "text/csv", "JSON": "application/json",
        "XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "HTML": "text/html"}


def formats(declared: Iterable[str]) -> list[str]:
    """A report's ``formats`` that yamlboard can write, in a fixed order; all of them when it declares none."""
    wanted = {_ALIASES.get(f.upper(), f.upper()) for f in declared}
    return [f for f in FORMATS if f in wanted] if wanted else list(FORMATS)


# What a spreadsheet may run when a CSV cell starts with it (OWASP, "CSV injection"), full-width forms included.
_FORMULA = re.compile(r"[=+\-@\t\r\n＝＋－＠]")
# A signed number or a phone number, "-12.50" or "+33 6 12 34 56 78": left as it is.
_SIGNED_NUMBER = re.compile(r"[+-] ?[0-9][0-9 .,]*(?:[eE][+-]?[0-9]+)?%?")

# Inside a text, where a spreadsheet that splits on `;` or tabs (Excel in most of Europe) starts another cell. What is
# not after an `=` does harm only with a call, a DDE link or another sheet: "- call Bob (urgent)" on its own line stays
# as it is, and so does a line of `=` under a title.
_INNER_FORMULA = re.compile(r"([;\t\r\n][\"]*)(?=[=＝](?!=*[ \t]*(?:[\r\n]|$))"
                            r"|[+\-@＋－＠][^;\t\r\n]*(?:\w\(|\||!\S))")


def csv_text(value: object) -> object:
    """``value`` for a CSV cell: a text a spreadsheet would run as a formula gets an apostrophe in front of it, since a
    CSV file cannot say that a cell is text. Anything that is not a text is returned as it is."""
    if not isinstance(value, str):
        return value
    if sys.version_info < (3, 11) and "\r" in value and "\n" not in value:
        value = value.replace("\r", "\n")  # Python 3.10's csv does not quote a carriage return: it would cut the row
    safe = _INNER_FORMULA.sub(r"\1'", value)
    if _FORMULA.match(value) and value != "-" and not _SIGNED_NUMBER.fullmatch(value):
        safe = "'" + safe
    return safe


def _csv_safe(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for i, dtype in enumerate(df.dtypes):
        if not (pd.api.types.is_numeric_dtype(dtype) or pd.api.types.is_datetime64_any_dtype(dtype)):
            col = df.iloc[:, i]
            if any(isinstance(v, str) and csv_text(v) != v for v in col):
                out.isetitem(i, col.astype(object).map(csv_text))
    return out.set_axis([csv_text(c) for c in df.columns], axis=1)


MAX_ROWS = 100_000  # of the Detail's download and of `yamlboard export --view detail`, unless the board says otherwise


def max_rows() -> int:
    """The rows a file of a report's rows holds at most. The file is built in the memory every reader shares, on a click that
    Streamlit's page waits for 180 s at most. For 15 columns, on CPython 3.13 on 4 cores (2026-12-30), beside the result itself:
    100,000 rows take 1.9 s and 72 MB as CSV, 13 s and 13 MB as Excel; 500,000 rows 11 s and 233 MB, 57 s and 45 MB."""
    given = os.environ.get(MAX_ROWS_VAR, "").strip()
    return min(max(int(given), 1), MOST_ROWS) if given.isdecimal() else MAX_ROWS


_XLSX_ROWS = 5_000  # turned into Python values at a time


def to_xlsx(df: pd.DataFrame, sheet: str = "data") -> bytes:
    """One sheet, no index. Timestamps are written as UTC without a zone: Excel cells have none. A text that starts
    with ``=`` stays a text: openpyxl would write a formula, which Excel runs. The rows are written as they are made: a sheet
    held whole takes 655 MB for 100,000 rows of 15 columns, and this 13 (2026-12-30)."""
    book = Workbook(write_only=True)
    page = book.create_sheet(sheet[:31])

    def cell(value: Any) -> Any:
        """``value`` as openpyxl takes it: itself, or a cell when it needs a format."""
        if isinstance(value, str):
            value = ILLEGAL_CHARACTERS_RE.sub("", value)  # a control character, which Excel's files cannot hold
            if not value.isascii():
                value.encode("utf-8")  # half a character fails here: without lxml, openpyxl writes a file that does not open
            if not value.startswith("="):
                return value
            made = WriteOnlyCell(page, value)
            made.data_type, made.quotePrefix = "s", True  # still a text once someone edits the cell
            return made
        if value is None or isinstance(value, bool | int | Decimal):
            return value if not isinstance(value, Decimal) or value.is_finite() else None if value.is_nan() else str(value).lower()
        if isinstance(value, float):
            return value if math.isfinite(value) else None if math.isnan(value) else "inf" if value > 0 else "-inf"
        if value is pd.NaT or value is pd.NA:
            return None
        if isinstance(value, datetime | date | timedelta):
            kind = "YYYY-MM-DD HH:MM:SS" if isinstance(value, datetime) else "YYYY-MM-DD" if isinstance(value, date) else "0"
            made = WriteOnlyCell(page, value.total_seconds() / 86400 if isinstance(value, timedelta) else value)
            made.number_format = kind
            return made
        return cell(value.item() if hasattr(value, "item") and getattr(value, "ndim", 0) == 0 else str(value))

    buf = io.BytesIO()
    try:
        page.append([cell(str(c)) for c in df.columns])
        for start in range(0, len(df), _XLSX_ROWS):
            rows = df.iloc[start:start + _XLSX_ROWS]
            columns = []
            for i, dtype in enumerate(rows.dtypes):
                col = rows.iloc[:, i]
                if isinstance(dtype, pd.DatetimeTZDtype):
                    col = col.dt.tz_convert("UTC").dt.tz_localize(None)
                columns.append([cell(v) for v in col.tolist()])
            for row in zip(*columns, strict=True):
                page.append(row)
        book.save(buf)
    except BaseException:  # openpyxl keeps the sheet, in the temporary folder, until the process ends: a full disk would stay so
        if (sheet_file := getattr(page._writer, "out", None)) and os.path.exists(sheet_file):
            with contextlib.suppress(OSError):
                page._writer.cleanup()
        raise
    return buf.getvalue()


Columns = Mapping[str, tuple[FieldDef, Grain | None]]  # a result's dates: each one's field, and the grain it is grouped by


def on_clock(df: pd.DataFrame, columns: Columns, zone: str | None, fmt: str) -> pd.DataFrame:
    """``df`` as a file of a board in ``zone`` holds it; without one, ``df``.

    A period of a day or longer is a day there, not an instant: CSV and JSON have ``2026-03-01``. A column that holds the
    time of the board already (``local_time``) has no ``Z``. Any other instant stays in UTC, with it. An Excel cell has no
    zone: it holds the time the page shows, and the header says whose, ``created (New York)``."""
    if not zone:
        return df
    out, names = {}, {}
    for name, (field, grain) in columns.items():
        if name not in df or not field.type.temporal:
            continue
        day = grain not in (None, Grain.MINUTE, Grain.HOUR)
        stamped = field.type is FieldType.TIMESTAMP
        if fmt == "XLSX":
            if stamped:
                out[name] = times.walls(df[name], None if day else field.zone)
                names[name] = f"{name} ({times.place(zone)})"
        elif day:
            out[name] = pd.to_datetime(df[name], utc=True).dt.date.astype(object).where(df[name].notna(), None)
        elif stamped and not field.zone:
            out[name] = df[name].map(lambda v: None if pd.isna(v) else times.iso(v).removesuffix("Z")).astype(object)
    return df.assign(**out).rename(columns=names)


def render(df: pd.DataFrame, fmt: str, sheet: str = "data", columns: Columns | None = None, zone: str | None = None) -> str | bytes:
    """The file content of ``df`` in ``fmt`` (one of ``FORMATS`` but HTML). ``columns`` and ``zone``: see ``on_clock``."""
    df = on_clock(df, columns or {}, zone, fmt)
    if fmt == "XLSX":
        return to_xlsx(df, sheet)
    df = times.for_export(df)
    return _csv_safe(df).to_csv(index=False) if fmt == "CSV" else _decimals_as_numbers(df).to_json(orient="records")


def _decimals_as_numbers(df: pd.DataFrame) -> pd.DataFrame:
    """PostgreSQL's NUMERIC comes back as ``Decimal``, which ``to_json`` writes as a string: write a number."""
    out = {name: col.map(lambda v: float(v) if isinstance(v, Decimal) else v)
           for name, col in df.items() if col.dtype == object and col.map(lambda v: isinstance(v, Decimal)).any()}
    return df.assign(**out) if out else df
