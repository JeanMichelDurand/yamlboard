"""Result downloads: CSV, JSON and Excel (``.xlsx``). An HTML file holds a chart too: ``html_report`` writes it."""

from __future__ import annotations

import io
import re
import sys
from collections.abc import Iterable, Mapping
from decimal import Decimal

import pandas as pd

from yamlboard import times
from yamlboard.i18n import mark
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


def to_xlsx(df: pd.DataFrame, sheet: str = "data") -> bytes:
    """One sheet, no index. Timestamps are written as UTC without a zone: Excel cells have none. A text that starts
    with ``=`` stays a text: openpyxl would write a formula, which Excel runs."""
    naive = {name: col.dt.tz_convert("UTC").dt.tz_localize(None)
             for name, col in df.items() if isinstance(col.dtype, pd.DatetimeTZDtype)}
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        (df.assign(**naive) if naive else df).to_excel(writer, sheet_name=sheet[:31], index=False)
        for row in writer.sheets[sheet[:31]].iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"
                    cell.quotePrefix = True  # still a text once someone edits the cell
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
