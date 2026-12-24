"""An Excel workbook as a database: one table per sheet, read by DuckDB's ``read_xlsx`` (its ``excel`` extension).

The same code serves the board (an ``excel:///path/book.xlsx`` datasource, ``engine``) and yamlboard lite (an
uploaded ``.xlsx``, ``lite.app``): this module only names the sheets and writes the SQL, and imports neither DuckDB nor
Streamlit, so it runs in the browser as well.

Each sheet becomes a view over ``read_xlsx`` (the file is read when a statement asks, never copied), named as the
sheet is, so ``SELECT * FROM "Sales 2025"`` is a report's SQL on the board and in lite alike.

Why ``read_xlsx`` and not openpyxl (measured 2026-12-23 on 6 numeric, text and date columns, DuckDB 1.5.6, native):

=========  =============  ===============  =====================
rows       ``read_xlsx``  openpyxl+pandas  openpyxl peak memory
=========  =============  ===============  =====================
10,000     0.05 s         0.28 s           166 MB
100,000    0.26 s         2.8 s            215 MB
500,000    1.2 s          14.7 s           427 MB
=========  =============  ===============  =====================

In the browser (DuckDB-WASM 1.32, DuckDB 1.4.3, Chromium) ``read_xlsx`` reads 500,000 rows (17 MB) in 2.0 s and
4,000,000 rows (140 MB) in 15.9 s; its ``excel`` extension loads from the extension repository (the network, once a
page). openpyxl in Pyodide would run the pure-Python parser in WASM, ten times slower than the native 14.7 s: not tried.
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Generator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from yamlboard.dialects import for_name
from yamlboard.files import literal

OLE_MAGIC = b"\xd0\xcf\x11\xe0"  # an .xls file, and an .xlsx with a password: the same container
MAX_XML = 1 << 20  # workbook.xml lists the sheets: a megabyte is thousands of them

# Read as DuckDB gives the cells a type from the first rows: a text cell further down a numeric column fails.
_MIXED = ("could not convert", "failed to parse cell")
# A sheet with no rows, and a sheet that holds a chart: DuckDB does not find it among the cell sheets.
_NOT_DATA = ("no rows found", "not found in xlsx file")


class XlsxError(ValueError):
    """A file that is not a workbook this reads, said so a reader can act on it."""


@dataclass(frozen=True)
class Table:
    sheet: str  # also the view's name: Excel allows no two sheet names that differ by case only, as DuckDB's do not

    text: bool = False  # read as text: a column mixes numbers and text (see ``Workbook.notes``)


@dataclass(frozen=True)
class Workbook:
    tables: list[Table]
    skipped: list[str] = field(default_factory=list)  # the sheets with no rows

    @property
    def notes(self) -> list[str]:
        """What a reader should know of how the sheets were read."""
        notes = [f"Sheet {t.sheet!r} has a column that mixes numbers and text: every column of it is read as text "
                 "(a date is its Excel serial number)." for t in self.tables if t.text]
        if self.skipped:
            notes.append("Left out, no rows or no cells (a chart): " + ", ".join(repr(s) for s in self.skipped) + ".")
        return notes


def sheet_names(file: str | IO[bytes], max_expanded: int | None = None) -> list[str]:
    """The workbook's sheets in order, hidden ones too. ``max_expanded``: the most bytes the file may hold once
    unzipped (an .xlsx is a zip, and a small one can hold gigabytes of cells)."""
    try:
        zf = zipfile.ZipFile(file)
    except zipfile.BadZipFile:
        if isinstance(file, str):
            with open(file, "rb") as f:
                head = f.read(4)
        else:
            file.seek(0)
            head = file.read(4)
        if head == OLE_MAGIC:
            raise XlsxError("This is an old .xls file, or a workbook with a password: save it as .xlsx without "
                            "a password.") from None
        raise XlsxError("This is not an Excel workbook (.xlsx): it is not a zip file.") from None
    with zf:
        if max_expanded is not None and (size := sum(i.file_size for i in zf.infolist())) > max_expanded:
            raise XlsxError(f"The workbook holds {size / 2**20:,.0f} MB once unzipped, more than the "
                            f"{max_expanded / 2**20:,.0f} MB this reads. Keep the sheets you need and save it again.")
        try:
            info = zf.getinfo("xl/workbook.xml")
        except KeyError:
            raise XlsxError("This is not an Excel workbook (.xlsx): it has no xl/workbook.xml.") from None
        with zf.open(info) as f:  # the header's size is the file's claim: read no more than the cap
            xml = f.read(MAX_XML + 1)
        if len(xml) > MAX_XML:
            raise XlsxError("This is not an Excel workbook (.xlsx): its sheet list is too long.")
        if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
            raise XlsxError("This is not an Excel workbook (.xlsx): its sheet list holds entities.")
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            raise XlsxError("This is not an Excel workbook (.xlsx): its sheet list is unreadable.") from None
    names = [el.get("name") for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "sheet" and el.get("name")]
    if not names:
        raise XlsxError("This workbook has no sheet.")
    return names


def is_excel(name: str) -> bool:
    return Path(name).suffix.lower() in (".xlsx", ".xlsm")


def check_upload(name: str, data: bytes, max_mb: int, max_expanded_mb: int) -> list[str]:
    """The sheets of an uploaded workbook, or why it is refused (``XlsxError``): an old ``.xls``, too big for the
    tab (the caps are the caller's, measured where it runs), not a workbook."""
    if Path(name).suffix.lower() == ".xls":
        raise XlsxError("An old .xls file: open it in Excel and save it as .xlsx.")
    if len(data) > max_mb * 2**20:
        raise XlsxError(f"This workbook weighs {len(data) / 2**20:,.0f} MB: lite reads up to {max_mb} MB (the tab "
                        "holds it unzipped). Keep the sheets you need, or use the board.")
    return sheet_names(io.BytesIO(data), max_expanded_mb * 2**20)


def read_sql(path: str, sheet: str, text: bool = False) -> str:
    """The table function that reads one sheet."""
    return f"read_xlsx({literal(path)}, sheet = {literal(sheet)}{', all_varchar = true' if text else ''})"


def open_steps(path: str, sheets: list[str]) -> Generator[str, Mapping, Workbook]:
    """The statements that check each sheet reads, as ``files.dialect``'s: yields each to run, is sent its row
    (``{}`` when it has none) or thrown its error, and returns the ``Workbook``.

    A sheet is read through once: the types come from its first rows, so only a pass over all of them finds the
    text cell in a numeric column (``Workbook.notes``). A sheet with no rows is left out.
    """
    yield "INSTALL excel"
    yield "LOAD excel"
    tables, skipped = [], []
    for sheet in sheets:
        for text in (False, True):
            try:
                yield f"SELECT count(*) AS n FROM {read_sql(path, sheet, text)}"
            except Exception as e:
                message = str(e).lower()
                if any(m in message for m in _NOT_DATA):
                    skipped.append(sheet)
                    break
                if not text and any(m in message for m in _MIXED):
                    continue
                raise XlsxError(f"Sheet {sheet!r}: {str(e).strip().splitlines()[0].removeprefix('Error: ')}") from e
            tables.append(Table(sheet, text))
            break
    if not tables:
        raise XlsxError("This workbook has no sheet with rows.")
    return Workbook(tables, skipped)


async def adrive(steps: Generator[str, Mapping, Workbook], run) -> Workbook:
    """``drive`` for a ``run`` that is awaited: lite's DuckDB answers later."""
    try:
        sql = next(steps)
        while True:
            try:
                row = await run(sql)
            except Exception as e:  # noqa: BLE001 — handed to the steps, which raise it back when it ends them
                sql = steps.throw(e)
            else:
                sql = steps.send(row)
    except StopIteration as done:
        return done.value


def drive(steps: Generator[str, Mapping, Workbook], run) -> Workbook:
    """Run ``open_steps``' statements with ``run`` (one statement, its first row as a mapping, ``{}`` for none)."""
    try:
        sql = next(steps)
        while True:
            try:
                row = run(sql)
            except Exception as e:  # noqa: BLE001 — handed to the steps, which raise it back when it ends them
                sql = steps.throw(e)
            else:
                sql = steps.send(row)
    except StopIteration as done:
        return done.value


def view_statements(path: str, book: Workbook) -> list[str]:
    """The statements that make each sheet a view (after ``LOAD excel``)."""
    quote = for_name("duckdb").quote
    return [f"CREATE OR REPLACE VIEW {quote(t.sheet)} AS SELECT * FROM {read_sql(path, t.sheet, t.text)}"
            for t in book.tables]


def drop_statements(book: Workbook) -> list[str]:
    quote = for_name("duckdb").quote
    return [f"DROP VIEW IF EXISTS {quote(t.sheet)}" for t in book.tables]
