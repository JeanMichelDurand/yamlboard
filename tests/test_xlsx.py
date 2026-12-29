"""Excel workbooks as databases: ``xlsx`` (the sheets, the SQL) and the ``excel:///`` datasource of ``engine``.

Reading needs DuckDB's ``excel`` extension, downloaded once: without the network these tests skip, as the lite page's
Chromium check covered the browser side.
"""

from __future__ import annotations

import datetime
import io
import zipfile
from pathlib import Path

import duckdb
import openpyxl
import pytest

from yamlboard import engine, xlsx
from yamlboard import query as q
from yamlboard.lite import build


@pytest.fixture(scope="session")
def excel_extension() -> None:
    try:
        duckdb.connect().execute("INSTALL excel")
    except Exception as e:  # noqa: BLE001 — offline
        pytest.skip(f"DuckDB's excel extension cannot be installed here: {e}")


@pytest.fixture
def book(tmp_path: Path) -> Path:
    wb = openpyxl.Workbook()
    sales = wb.active
    sales.title = "Sales 2025"
    sales.append(["id", "region", "day", "amount"])
    for i in range(1, 7):
        sales.append([i, ["East", "West"][i % 2], datetime.date(2025, 1, i), i * 10.5])
    mixed = wb.create_sheet("Mixed it's")
    mixed.append(["a", "b"])
    mixed.append([1, "x"])
    mixed.append(["two", "y"])
    wb.create_sheet("Empty")
    other = wb.create_sheet("Other")
    other.append(["q"])
    other.append([7])
    path = tmp_path / "book.xlsx"
    wb.save(path)
    return path


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


# --- no DuckDB needed -------------------------------------------------------


def test_sheet_names_in_order(book):
    assert xlsx.sheet_names(str(book)) == ["Sales 2025", "Mixed it's", "Empty", "Other"]
    assert xlsx.sheet_names(io.BytesIO(book.read_bytes())) == xlsx.sheet_names(str(book))


@pytest.mark.parametrize(("data", "words"), [
    (b"plain text", "not a zip"),
    (b"\xd0\xcf\x11\xe0" + b"\0" * 600, "old .xls file, or a workbook with a password"),
    (_zip({"a.txt": "x"}), "no xl/workbook.xml"),
    (_zip({"xl/workbook.xml": "<workbook"}), "unreadable"),
    (_zip({"xl/workbook.xml": '<workbook xmlns="x"><sheets/></workbook>'}), "no sheet"),
], ids=["text", "xls", "other zip", "broken", "no sheet"])  # not the bytes: a zip holds its time, and xdist compares names
def test_sheet_names_refuses_what_is_no_workbook(tmp_path, data, words):
    path = tmp_path / "x.xlsx"
    path.write_bytes(data)
    for file in (str(path), io.BytesIO(data)):
        with pytest.raises(xlsx.XlsxError, match=words):
            xlsx.sheet_names(file)


def test_sheet_names_refuses_a_workbook_that_unzips_too_big(book):
    with pytest.raises(xlsx.XlsxError, match="once unzipped"):
        xlsx.sheet_names(str(book), max_expanded=1000)
    assert xlsx.sheet_names(str(book), max_expanded=10 * 2**20)


def test_a_sheet_list_that_is_too_long_is_refused():
    data = _zip({"xl/workbook.xml": "<workbook>" + " " * xlsx.MAX_XML + "</workbook>"})
    with pytest.raises(xlsx.XlsxError, match="too long"):
        xlsx.sheet_names(io.BytesIO(data))


def test_check_upload(book):
    data = book.read_bytes()
    assert xlsx.check_upload("book.xlsx", data, 1, 10) == xlsx.sheet_names(str(book))
    with pytest.raises(xlsx.XlsxError, match=r"\.xls file"):
        xlsx.check_upload("old.xls", data, 1, 10)
    with pytest.raises(xlsx.XlsxError, match="reads up to 0 MB"):
        xlsx.check_upload("book.xlsx", data, 0, 10)
    with pytest.raises(xlsx.XlsxError, match="once unzipped"):
        xlsx.check_upload("book.xlsx", data, 1, 0)
    assert xlsx.is_excel("A.XLSX") and xlsx.is_excel("m.xlsm") and not xlsx.is_excel("a.xls")


def test_view_statements_quote_the_names():
    book = xlsx.Workbook([xlsx.Table("It's \"odd\"", True)])
    [sql] = xlsx.view_statements("/d/it's.xlsx", book)
    assert sql == ("CREATE OR REPLACE VIEW \"It's \"\"odd\"\"\" AS SELECT * FROM "
                   "read_xlsx('/d/it''s.xlsx', sheet = 'It''s \"odd\"', all_varchar = true)")
    assert xlsx.drop_statements(book) == ['DROP VIEW IF EXISTS "It\'s ""odd"""']


def test_notes_say_what_was_changed():
    assert xlsx.Workbook([xlsx.Table("a")]).notes == []
    notes = xlsx.Workbook([xlsx.Table("m", True)], ["e"]).notes
    assert "mixes numbers and text" in notes[0]
    assert "Left out, no rows or no cells (a chart): 'e'" in notes[1]


def test_xlsx_is_lite_code_without_duckdb():
    """Lite has no Python DuckDB: the module ships to it, and imports none."""
    assert "xlsx.py" not in build.SERVER_ONLY
    source = (Path(xlsx.__file__)).read_text(encoding="utf-8")
    assert "import duckdb" not in source


# --- on DuckDB ---------------------------------------------------------------


def _run(path: Path | str):
    con = duckdb.connect()

    def run(sql: str) -> dict:
        cur = con.execute(sql)
        row = cur.fetchone()
        return dict(zip([d[0] for d in cur.description], row, strict=True)) if row and cur.description else {}

    return con, run


def test_open_steps_types_each_sheet(excel_extension, book):
    con, run = _run(book)
    opened = xlsx.drive(xlsx.open_steps(str(book), xlsx.sheet_names(str(book))), run)
    assert [(t.sheet, t.text) for t in opened.tables] == [
        ("Sales 2025", False), ("Mixed it's", True), ("Other", False)]
    assert opened.skipped == ["Empty"]
    for sql in xlsx.view_statements(str(book), opened):
        con.execute(sql)
    assert con.execute('SELECT count(*), sum(amount) FROM "Sales 2025"').fetchone() == (6, 10.5 * 21)
    assert con.execute("SELECT typeof(day) FROM \"Sales 2025\" LIMIT 1").fetchone() == ("DATE",)
    assert con.execute('SELECT a, b FROM "Mixed it\'s" ORDER BY 1').fetchall() == [("1", "x"), ("two", "y")]
    assert con.execute('SELECT q FROM "Other"').fetchall() == [(7.0,)]


def test_a_workbook_with_no_rows_is_refused(excel_extension, tmp_path):
    path = tmp_path / "empty.xlsx"
    openpyxl.Workbook().save(path)
    _, run = _run(path)
    with pytest.raises(xlsx.XlsxError, match="no sheet with rows"):
        xlsx.drive(xlsx.open_steps(str(path), xlsx.sheet_names(str(path))), run)


def test_another_error_names_its_sheet(book):
    def run(sql: str) -> dict:
        if "read_xlsx" in sql:
            raise RuntimeError("Error: boom\nmore")
        return {}

    with pytest.raises(xlsx.XlsxError, match="Sheet 'Sales 2025': boom"):
        xlsx.drive(xlsx.open_steps(str(book), ["Sales 2025"]), run)


# --- the datasource -----------------------------------------------------------


def _frame(url: str, sql: str):
    return engine.run(engine.engine_for(url), q.Statement(sql, {}))


def test_an_excel_datasource_has_a_table_per_sheet(excel_extension, book):
    url = f"excel:///{book}"
    tables = _frame(url, "SELECT table_name FROM information_schema.tables ORDER BY 1")
    assert list(tables["table_name"]) == ["Mixed it's", "Other", "Sales 2025"]
    got = _frame(url, 'SELECT region, sum(amount) AS total FROM "Sales 2025" GROUP BY 1 ORDER BY 1')
    assert got.to_dict("records") == [{"region": "East", "total": 10.5 * (2 + 4 + 6)},
                                      {"region": "West", "total": 10.5 * (1 + 3 + 5)}]


def test_an_excel_datasource_binds_values(excel_extension, book):
    url = f"excel:///{book}"
    got = engine.run(engine.engine_for(url), q.Statement('SELECT id FROM "Sales 2025" WHERE region = :r ORDER BY 1',
                                                         {"r": "West"}))
    assert list(got["id"]) == [1, 3, 5]


def test_an_excel_datasource_follows_the_file(excel_extension, book):
    url = f"excel:///{book}"
    assert len(_frame(url, 'SELECT * FROM "Sales 2025"')) == 6
    wb = openpyxl.load_workbook(book)
    wb["Sales 2025"].append([7, "East", datetime.date(2025, 1, 7), 1.0])
    wb.save(book)
    assert len(_frame(url, 'SELECT * FROM "Sales 2025"')) == 7


@pytest.mark.parametrize(("name", "data", "words"), [
    ("text.xlsx", b"not a workbook", "not a zip"),
    ("old.xlsx", b"\xd0\xcf\x11\xe0" + b"\0" * 600, "old .xls file"),
])
def test_a_bad_workbook_fails_with_its_reason(tmp_path, name, data, words):
    path = tmp_path / name
    path.write_bytes(data)
    with pytest.raises(engine.DB_ERRORS) as e:
        _frame(f"excel:///{path}", "SELECT 1")
    assert words in engine.error_text(e.value)


def test_a_missing_workbook_fails_with_its_reason(tmp_path):
    with pytest.raises(engine.DB_ERRORS) as e:
        _frame(f"excel:///{tmp_path}/nowhere.xlsx", "SELECT 1")
    assert "nowhere.xlsx" in engine.error_text(e.value)


def test_an_excel_datasource_names_a_file():
    with pytest.raises(ValueError, match="names a file"):
        engine.engine_for("excel://")


def test_excel_url_is_shown_without_change():
    assert engine.shown_url("excel:////data/book.xlsx") == "excel:////data/book.xlsx"


def test_a_workspace_accepts_an_excel_datasource(excel_extension, book, tmp_path):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "datasources.yml").write_text(f"default: excel:///{book}\n", encoding="utf-8")
    (reports / "sales.yml").write_text(
        "id: sales\ntitle: Sales\nsql: SELECT region, amount FROM \"Sales 2025\"\nfields:\n"
        "  - {name: region, type: string, dimension: true}\n  - {name: amount, type: number, measures: [sum]}\n",
        encoding="utf-8")
    ws = engine.Workspace.open(reports)
    assert not ws.errors, ws.errors
    report = ws.reports["sales"]
    got = engine.run(engine.engine_for(ws.url(report)), q.Statement(report.sql, {}))
    assert len(got) == 6


def test_a_sheet_read_as_text_is_logged(excel_extension, book, caplog):
    import logging

    with caplog.at_level(logging.WARNING, logger="yamlboard"):
        _frame(f"excel:///{book}", 'SELECT * FROM "Mixed it\'s"')
    assert any("mixes numbers and text" in r.getMessage() for r in caplog.records)


def test_a_chart_sheet_is_left_out(excel_extension, tmp_path):
    wb = openpyxl.Workbook()
    wb.active.title = "D"
    wb.active.append(["x"])
    wb.active.append([1])
    wb.create_chartsheet("Chart1")
    path = tmp_path / "chart.xlsx"
    wb.save(path)
    assert xlsx.sheet_names(str(path)) == ["D", "Chart1"]
    _, run = _run(path)
    opened = xlsx.drive(xlsx.open_steps(str(path), ["D", "Chart1"]), run)
    assert [t.sheet for t in opened.tables] == ["D"] and opened.skipped == ["Chart1"]
    assert len(_frame(f"excel:///{path}", "SELECT * FROM D")) == 1


def test_a_broken_workbook_is_read_through_once(tmp_path, monkeypatch):
    path = tmp_path / "bad.xlsx"
    path.write_bytes(b"not a workbook")
    calls = []
    real = xlsx.sheet_names
    monkeypatch.setattr(xlsx, "sheet_names", lambda *a, **k: calls.append(1) or real(*a, **k))
    for _ in range(3):
        with pytest.raises(engine.DB_ERRORS):
            _frame(f"excel:///{path}", "SELECT 1")
    assert len(calls) == 1


def test_adrive_is_drive_awaited(excel_extension, book):
    import asyncio

    con, _ = _run(book)

    async def run(sql: str) -> dict:
        cur = con.execute(sql)
        row = cur.fetchone()
        return dict(zip([d[0] for d in cur.description], row, strict=True)) if row and cur.description else {}

    opened = asyncio.run(xlsx.adrive(xlsx.open_steps(str(book), xlsx.sheet_names(str(book))), run))
    assert [t.sheet for t in opened.tables] == ["Sales 2025", "Mixed it's", "Other"]
    with pytest.raises(xlsx.XlsxError, match="no sheet with rows"):
        asyncio.run(xlsx.adrive(xlsx.open_steps(str(book), ["Gone"]), run))


def test_a_sheet_list_with_entities_is_refused():
    data = _zip({"xl/workbook.xml": '<!DOCTYPE x [<!ENTITY a "b">]><workbook><sheets><sheet name="&a;"/></sheets></workbook>'})
    with pytest.raises(xlsx.XlsxError, match="entities"):
        xlsx.sheet_names(io.BytesIO(data))
