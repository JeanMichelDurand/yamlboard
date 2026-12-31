"""The files of the Detail: every row that the parameters and the filters keep, read on the click."""

import csv
import io
import json
import logging
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import duckdb
import openpyxl
import pandas as pd
import pytest
import yaml

from tests.test_access import ACCESS_YML
from yamlboard import audit, board, export, export_cmd, i18n, names, ui
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import for_name
from yamlboard.schema import parse_report

APP = Path(board.__file__).parent / "app.py"
REPORT = {
    "id": "orders", "title": "Orders", "datasource": "shop", "sql": "select * from sale where n >= :least",
    "parameters": [{"name": "least", "type": "integer", "default": 1}],
    "result_columns": [{"name": "n", "type": "integer", "label": "Number", "filterable": True}, {"name": "team", "filterable": True, "groupable": True},
                       {"name": "at", "type": "timestamp"}, {"name": "note", "visible": False}],
    "view": {"rows": ["team"], "measures": [{"field": "*"}]}}


@pytest.fixture(autouse=True)
def the_log_as_it_was(monkeypatch):
    """The first page of a process sets the log up, on the stderr of the test that opens it: closed for the tests that follow."""
    log = logging.getLogger("yamlboard")
    monkeypatch.setattr(log, "_yamlboard_setup", True, raising=False)
    monkeypatch.setattr(log, "propagate", True)  # to ``caplog``


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "shop.duckdb"
    with duckdb.connect(str(path)) as con:  # 120 rows, not in the order of any column
        con.execute("create table sale as select (i * 37) % 121 as n, case when i % 3 = 0 then 'red' else 'blue' end as team, "
                    "timestamp '2026-01-01 08:00:00' + to_hours(i::int) as at, 'note ' || i as note from range(1, 121) t(i)")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"shop": f"duckdb:///{path}"}))
    write(tmp_path)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    monkeypatch.delenv(names.MAX_ROWS_VAR, raising=False)
    return tmp_path


def write(folder, **changes):
    (folder / "orders.yml").write_text(yaml.safe_dump({**REPORT, **changes}), encoding="utf-8")


@pytest.fixture
def page(folder, monkeypatch):
    """``page(**state)``: the Detail alone, and what each of its downloads was given, by format."""
    from streamlit.elements.widgets.button import ButtonMixin
    from streamlit.testing.v1 import AppTest

    given, button = {}, ButtonMixin._download_button

    def spy(self, label, data, *args, **known):
        if label.split(",")[0] in export.LABELS.values():  # the page's own have the format alone
            given[label.split(",")[0] if "," in label else f"page {label}"] = data
            given.setdefault("labels", []).append(label)
            given.setdefault("names", []).append(known["file_name"])
        return button(self, label, data, *args, **known)

    monkeypatch.setattr(ButtonMixin, "_download_button", spy)

    def page(**state):
        at = AppTest.from_file(str(APP), default_timeout=60)
        at.session_state["orders:mode:basic"] = ["Detail"]
        for k, v in state.items():
            at.session_state[f"orders:{k}"] = v
        at.run()
        assert not at.exception, at.exception
        return at, given

    return page


def rows(text):
    return list(csv.DictReader(io.StringIO(text.decode() if isinstance(text, bytes) else text)))


def captions(at):
    return [c.value for c in at.caption]


def ran(caplog):
    return [r.getMessage() for r in caplog.records if " on " in r.getMessage() and "SELECT" in r.getMessage()]


def test_the_files_have_every_row(page):
    _, given = page()
    assert given["labels"] == ["CSV, 120 rows", "JSON, 120 rows", "Excel, 120 rows", "CSV", "JSON", "Excel"]
    found = rows(given["CSV"]())
    assert sorted(int(r["n"]) for r in found) == list(range(1, 121)) and list(found[0]) == ["n", "team", "at"]
    sheet = openpyxl.load_workbook(io.BytesIO(given["Excel"]()))["detail"]
    assert sheet.max_row == 121 and [c.value for c in sheet[1]] == ["n", "team", "at"]
    assert len(json.loads(given["JSON"]())) == 120


def test_they_have_the_filters_the_parameters_the_sort_and_the_columns_of_the_page(page):
    _, given = page(**{"filters": [q.Filter("team", "in", ("red",))], "param:least": 11, "order": [("n", True)],
                        "detail_cols": ["note", "n"]})
    found = rows(given["CSV"]())
    kept = [n for n in (int(r["n"]) for r in found)]
    assert kept == sorted(kept, reverse=True) and min(kept) >= 11 and list(found[0]) == ["note", "n"]
    assert len(kept) == sum((i * 37) % 121 >= 11 for i in range(3, 121, 3))
    assert given["labels"] == [f"{f}, {len(kept)} rows" for f in ("CSV", "JSON", "Excel")], "one page: not said twice"


def test_the_page_alone_is_a_second_choice(page):
    at, given = page()
    assert "This page (50 rows)" in captions(at)
    assert len(rows(given["page CSV"]())) == 50 and given["names"][3] == "orders-detail-page.csv"


def test_nothing_is_read_before_the_click(page, caplog):
    caplog.set_level(logging.INFO, "yamlboard")
    _, given = page()
    before = ran(caplog)
    assert before and all("LIMIT 50" in s or "COUNT(*)" in s.upper() or "1 = 0" in s for s in before)
    given["CSV"]()
    assert len(ran(caplog)) == len(before) + 1 and "LIMIT 100001" in ran(caplog)[-1]
    assert "120 rows" in caplog.records[-1].getMessage()


def test_past_the_ceiling_it_says_so_and_holds_the_same_rows_each_time(page, monkeypatch, caplog):
    caplog.set_level(logging.INFO, "yamlboard")
    monkeypatch.setenv(names.MAX_ROWS_VAR, "100")
    at, given = page(order=[("team", False)])
    assert "The first 100 of 120 rows" in captions(at)
    assert given["labels"][0] == "CSV, first 100 rows" and given["names"][0] == "orders-detail-first-100.csv"
    found = rows(given["CSV"]())
    keys = [(r["team"], int(r["n"])) for r in found]
    assert len(found) == 100 and keys == sorted(keys), "the reader's order, then every other field"
    assert ran(caplog)[-1].count(" ASC") == 4


def test_the_order_of_a_whole_file_is_the_page_s(folder):
    """Without a sort, the rows come as the SQL gives them, on the page and in the file; sorted by all, they would not."""
    report, dialect = parse_report(yaml.safe_dump(REPORT)), for_name("duckdb")
    rows = q.EveryRow(report, dialect, {"least": 1}, most=5)
    assert "ORDER BY" not in rows.statement().sql
    assert replace(rows, settled=True).statement().sql.count(" ASC") == 4
    with pytest.raises(q.NotAllowed):
        replace(rows, columns=["secret"]).statement()


def test_an_empty_result(page):
    _, given = page(**{"param:least": 1000})
    assert given["labels"][0] == "CSV, 0 rows" and rows(given["CSV"]()) == []


# --- who may ------------------------------------------------------------------------------------------------------------

def reader(monkeypatch, email):
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "claims", lambda: {"sub": email, "email": email, "email_verified": True, "name": email})


@pytest.fixture
def signed(folder, monkeypatch, tmp_path):
    """The rules of tests/test_access.py, each reader with their team's rows, and the audit trail's lines."""
    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)
    rules = ACCESS_YML + """
reader:
  team:
    - {values: [red], emails: [ana@example.com]}
    - {values: [blue], emails: [bob@example.com]}
"""
    (folder / "access.yml").write_text(rules)
    write(folder, sql="select * from sale where team in (:reader_team) and n >= :least")
    trail = tmp_path / "audit.jsonl"
    monkeypatch.setenv(audit.VAR, str(trail))
    monkeypatch.setattr(audit, "_target", None)
    yield lambda: [json.loads(x) for x in trail.read_text().splitlines()], rules
    audit.start("")


@pytest.mark.parametrize("email, team, n", [("ana@example.com", "red", 40), ("bob@example.com", "blue", 80)])
def test_a_reader_has_their_own_rows_and_the_trail_says_how_many(signed, page, monkeypatch, email, team, n):
    reader(monkeypatch, email)
    lines, _ = signed
    _, given = page()
    assert not [x for x in lines() if x["event"] == "export"]
    found = rows(given["CSV"]())
    assert len(found) == n and {r["team"] for r in found} == {team}
    [line] = [x for x in lines() if x["event"] == "export"]
    assert (line["outcome"], line["report"], line["view"], line["email"], line["rows"], line["format"]) == (
        "ok", "orders", "Detail", email, n, "csv")
    assert line["run_id"] and line["session"]


@pytest.mark.parametrize("change", ["value", "rules", "report"])
def test_a_right_taken_away_between_the_page_and_the_click(signed, page, folder, monkeypatch, change, caplog):
    reader(monkeypatch, "ana@example.com")
    lines, rules = signed
    _, given = page()
    if change == "value":
        (folder / "access.yml").write_text(rules.replace("values: [red]", "values: [blue]"))
    elif change == "rules":
        (folder / "access.yml").unlink()
    else:
        write(folder, rights=["dba"], sql="select * from sale where team in (:reader_team) and n >= :least")
    board._read.clear()  # a minute later
    caplog.set_level(logging.INFO, "yamlboard")
    before = len(ran(caplog))
    with pytest.raises(ui.NoFile, match="has changed: reload the page"):
        given["CSV"]()
    assert len(ran(caplog)) == before, "nothing was read"
    assert [(x["outcome"], x["reason"], x["rows"]) for x in lines() if x["event"] == "export"] == [("refused", "rights", None)]


def test_a_reader_who_left_has_no_file(signed, page, monkeypatch):
    from yamlboard import access

    reader(monkeypatch, "ana@example.com")
    at, given = page()
    at.session_state[board.RIGHTS] = access.REFUSED
    with pytest.raises(ui.NoFile):
        given["Excel"]()


# --- when it fails ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lang, said", [("en", "The database could not run this report"), ("fr", "La base")])
def test_a_failure_gives_no_file_and_the_page_says_why(page, folder, monkeypatch, lang, said):
    monkeypatch.setenv(i18n.VAR, lang)
    at, given = page()
    real = board._query

    def broken(place, sql, binds):
        return real(place, sql.replace("sale", "gone"), binds)

    monkeypatch.setattr(board, "_query", broken)
    with pytest.raises(ui.NoFile, match=said):
        given["CSV"]()
    monkeypatch.setattr(board, "_query", real)
    at.run()
    assert [e.value for e in at.error if said in e.value]
    given["CSV"]()
    at.run()
    at.run()
    assert not at.error, "the next click gave one"


def test_a_file_that_cannot_be_written_is_said_and_recorded(signed, page, monkeypatch):
    reader(monkeypatch, "ana@example.com")
    lines, _ = signed

    def broken(*a, **k):
        raise MemoryError

    real = export.render
    monkeypatch.setattr(export, "render", broken)
    _, given = page()
    with pytest.raises(ui.NoFile, match="The file could not be made"):
        given["Excel"]()
    monkeypatch.setattr(export, "render", real)
    [line] = [x for x in lines() if x["event"] == "export"]
    assert (line["outcome"], line["reason"], line["format"]) == ("failed", "error", "xlsx") and line["run_id"]


@pytest.mark.parametrize("fmt", ["CSV", "Excel"])
def test_a_text_that_no_file_can_hold_is_said(page, monkeypatch, fmt):
    _, given = page()
    real = board._query
    monkeypatch.setattr(board, "_query", lambda *a: real(*a).assign(team=lambda d: pd.Series(["\ud800"] * len(d), dtype=object)))
    with pytest.raises(ui.NoFile, match="The file could not be made"):
        given[fmt]()


def test_no_sheet_stays_in_the_temporary_folder_when_it_fails(tmp_path, monkeypatch):
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with pytest.raises(UnicodeEncodeError):
        export.to_xlsx(pd.DataFrame({"a": ["x"] * 10 + ["\ud800"]}))
    export.to_xlsx(pd.DataFrame({"a": ["x"]}))
    assert not list(tmp_path.iterdir())


def test_rows_added_since_the_count_do_not_make_a_file_cut_without_a_word(page, folder, monkeypatch):
    monkeypatch.setenv(names.MAX_ROWS_VAR, "120")
    at, given = page()
    assert given["labels"][0] == "CSV, 120 rows"
    real = board._query
    monkeypatch.setattr(board, "_query", lambda place, sql, binds: real(place, sql.replace(
        "from sale", "from (select * from sale union all select * from sale) sale"), binds))
    with pytest.raises(ui.NoFile, match="more rows than when the page counted them"):
        given["CSV"]()
    given.clear()
    at.run()
    assert [e for e in at.error if "see the new count" in e.value]
    assert given["labels"][0] == "CSV, first 120 rows" and len(rows(given["CSV"]())) == 120


@pytest.mark.parametrize("most, sql, n", [("", "select * from sale union all select 500, 'red', now()::timestamp, ''", 121),
                                          ("100", "select * from sale where n <= 90", 90)])
def test_another_number_of_rows_than_the_page_said_is_told(page, monkeypatch, most, sql, n):
    monkeypatch.setenv(names.MAX_ROWS_VAR, most)
    at, given = page()
    real = board._query
    monkeypatch.setattr(board, "_query", lambda place, asked, binds: real(place, asked.replace("from sale", f"from ({sql}) sale"), binds))
    assert len(rows(given["CSV"]())) == n
    at.run()
    assert f"The file has {n} rows, not {most or 120}: they have changed since the page counted them." in captions(at)


# --- how many at once ---------------------------------------------------------------------------------------------------

def test_two_files_at_once_and_the_others_wait_then_are_told(page, monkeypatch):
    import itertools
    import threading
    from concurrent.futures import ThreadPoolExecutor

    class Places(threading.BoundedSemaphore):
        def acquire(self, blocking=True, timeout=None):
            waits.append(timeout)  # read already: the test may change it
            return super().acquire(blocking, timeout)

    waits = []
    monkeypatch.setattr(board, "_MAKING", Places(2))
    readers = itertools.count()
    monkeypatch.setattr(board, "_maker", lambda ctx: f"reader {next(readers)}")  # AppTest has one session
    _, given = page()
    real, go, inside, most = board._query, threading.Event(), [], []

    def slow(*a):
        inside.append(1)
        most.append(len(inside))
        go.wait(20)
        try:
            return real(*a)
        finally:
            inside.pop()

    monkeypatch.setattr(board, "_query", slow)
    monkeypatch.setattr(board, "_MAKING_WAIT", 20)
    with ThreadPoolExecutor(4) as threads:
        asked = [threads.submit(given["CSV"]) for _ in range(4)]
        while len(inside) < 2 or len(waits) < 4:
            threading.Event().wait(0.01)
        monkeypatch.setattr(board, "_MAKING_WAIT", 0.05)
        with pytest.raises(ui.NoFile, match="Too many files"):
            given["JSON"]()
        go.set()
        assert [len(rows(f.result())) for f in asked] == [120] * 4 and max(most) == 2
    assert not board._MAKERS


def test_a_reader_has_one_file_at_a_time_and_the_next_click_does_not_wait(page, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    at, given = page()
    csv_file, excel = given["CSV"], given["Excel"]
    real, go, inside = board._query, threading.Event(), threading.Event()

    def slow(*a):
        inside.set()
        go.wait(20)
        return real(*a)

    monkeypatch.setattr(board, "_query", slow)
    with ThreadPoolExecutor(1) as thread:
        first = thread.submit(csv_file)
        assert inside.wait(20)
        for other in (csv_file, excel):
            with pytest.raises(ui.NoFile, match="Another file of yours"):
                other()
        go.set()
        assert len(rows(first.result())) == 120
    assert excel(), "after it"
    at.run()
    assert not at.error, "the first one came: its second click is not told any more"


@pytest.mark.parametrize("broken", ["_query", "_unchanged", "_export_audit", "every_row"])
def test_a_failure_gives_its_place_back(page, monkeypatch, broken):
    import threading

    monkeypatch.setattr(board, "_MAKING", threading.BoundedSemaphore(1))
    monkeypatch.setattr(board, "_MAKING_WAIT", 0.05)
    _, given = page()

    def fails(*a, **k):
        raise RuntimeError("no")

    with monkeypatch.context() as m:
        m.setattr(board, broken, fails)
        with pytest.raises(RuntimeError, match="no"):
            given["CSV"]()
    assert not board._MAKERS and len(rows(given["CSV"]())) == 120


# --- what a database cannot sort ----------------------------------------------------------------------------------------

def stand_in(bad, error):
    """An ``ask`` of a database that cannot sort the fields ``bad``, and what it was asked."""
    asked = []

    def ask(stmt):
        asked.append(stmt.sql)
        if any(re.search(rf"\b{f}\"? ASC", stmt.sql) for f in bad):
            raise error
        return pd.DataFrame({"n": [1]})

    return ask, asked


def every(**changes):
    report = parse_report(yaml.safe_dump(REPORT))
    return replace(q.EveryRow(report, for_name("duckdb"), {"least": 1}, most=5, settled=True), **changes)


@pytest.fixture
def engine(monkeypatch):
    from yamlboard import engine

    monkeypatch.setattr(engine, "_UNSORTABLE", {})
    return engine


def test_the_fields_that_cannot_be_sorted_are_left_out_of_the_sort_and_remembered(engine):
    from sqlalchemy.exc import ProgrammingError

    ask, asked = stand_in(["note", "at"], ProgrammingError("", None, Exception("no ordering operator")))
    _, out = engine.every_row(ask, every(), "there")
    assert out == ["at", "note"] and asked[-1].count(" ASC") == 2 and "LIMIT 6" in asked[-1]
    assert len(asked) > 2 and all("WHERE 1 = 0" in s for s in asked[:-1])
    asked.clear()
    assert engine.every_row(ask, every(order=[("n", True)]), "there")[1] == ["at", "note"] and len(asked) == 1
    engine.every_row(ask, every(), "elsewhere")
    assert len(asked) > 2, "another datasource"
    asked.clear()
    other = parse_report(yaml.safe_dump({**REPORT, "sql": "select * from sale where n > :least"}))
    engine.every_row(ask, every(report=other), "there")
    assert len(asked) > 1, "another SQL"


def test_a_remembered_sort_that_stops_working_is_tried_again(engine):
    from sqlalchemy.exc import ProgrammingError

    bad, error = [], ProgrammingError("", None, Exception("no ordering operator"))
    ask, asked = stand_in(bad, error)
    assert engine.every_row(ask, every(), "there")[1] == []
    bad.append("note")  # its type has changed
    asked.clear()
    assert engine.every_row(ask, every(), "there")[1] == ["note"]
    assert len([s for s in asked if "1 = 0" not in s]) == 2
    asked.clear()
    assert engine.every_row(ask, every(), "there")[1] == ["note"] and len(asked) == 1, "remembered in its turn"


@pytest.mark.parametrize("lost", [False, True])
def test_rows_that_fail_for_another_reason_are_asked_once_with_a_remembered_sort(engine, lost):
    from sqlalchemy.exc import OperationalError, ProgrammingError

    engine.every_row(stand_in([], None)[0], every(), "there")
    asked, kind = [], OperationalError if lost else ProgrammingError

    def ask(stmt):
        asked.append(stmt.sql)
        if "1 = 0" not in stmt.sql:
            raise kind("", None, Exception("division by zero"))
        return pd.DataFrame()

    with pytest.raises(kind, match="division"):
        engine.every_row(ask, every(), "there")
    assert len([s for s in asked if "1 = 0" not in s]) == 1 and len(asked) == (1 if lost else 2)
    assert bool(engine._UNSORTABLE) is lost, "a lost connection says nothing of the sort"


def test_a_file_that_is_whole_or_joined_tries_nothing(engine):
    ask, asked = stand_in([], None)
    engine.every_row(ask, every(settled=False), "there")
    engine.every_row(ask, every(), "")
    assert len(asked) == 2 and not any("1 = 0" in s for s in asked)


@pytest.mark.parametrize("lost", ["time", "connection", "invalidated"])
def test_a_time_limit_or_a_lost_connection_is_not_asked_again(engine, lost):
    from sqlalchemy.exc import DatabaseError, OperationalError

    error = {"time": engine.TimeLimit(5), "connection": OperationalError("", None, Exception("gone")),
             "invalidated": DatabaseError("", None, Exception("gone"), connection_invalidated=True)}[lost]
    ask, asked = stand_in(["note"], error)
    with pytest.raises(type(error)):
        engine.every_row(ask, every(), "there")
    assert len(asked) == 1 and not engine._UNSORTABLE


def test_a_failure_of_the_rows_is_told_and_they_are_asked_once(engine):
    from sqlalchemy.exc import ProgrammingError

    asked = []

    def ask(stmt):
        asked.append(stmt.sql)
        raise ProgrammingError("", None, Exception("division by zero"))

    with pytest.raises(ProgrammingError, match="division"):
        engine.every_row(ask, every(), "there")
    assert len([s for s in asked if "1 = 0" not in s]) == 1 and not engine._UNSORTABLE, "it says nothing of the sort"


def test_a_refused_try_is_no_failure_in_the_log_nor_in_the_metrics(engine, caplog, monkeypatch):
    from sqlalchemy import create_engine

    counted = []
    monkeypatch.setattr(engine.metrics, "ran", lambda seconds, outcome=None: counted.append(outcome))
    caplog.set_level(logging.INFO, "yamlboard")
    db = create_engine("duckdb://")
    token = engine._TRYING.set(True)
    try:
        with pytest.raises(engine.DB_ERRORS):
            engine.run(db, q.Statement("select no_such_column from range(3) order by 1", {}))
    finally:
        engine._TRYING.reset(token)
    assert counted == [None] and not [r for r in caplog.records if r.levelno > logging.INFO]
    assert "was a try" in caplog.text
    with pytest.raises(engine.DB_ERRORS):
        engine.run(db, q.Statement("select no_such_column from range(3) order by 1", {}))
    assert counted[-1] == engine.metrics.ERROR and "failed after" in caplog.text


@pytest.mark.db("postgres")
def test_postgresql_s_json_and_point(page, folder, monkeypatch, tmp_path, capsys, engine, caplog):
    import os

    caplog.set_level(logging.INFO, "yamlboard")

    write(folder, sql="select i as n, '{}'::json as team, now() as at, point(i, i)::point as note from generate_series(1, 300) i where i >= :least")
    (folder / "datasources.yml").write_text(yaml.safe_dump({"shop": os.environ["YAMLBOARD_TEST_PG_URL"]}))
    monkeypatch.setenv(names.MAX_ROWS_VAR, "100")
    at, given = page()
    assert given["labels"][0] == "CSV, first 100 rows"
    assert [int(r["n"]) for r in rows(given["CSV"]())] == list(range(1, 101))
    before = len(ran(caplog))
    given["CSV"]()
    assert len(ran(caplog)) == before + 1, "known already"
    assert not [r for r in caplog.records if r.name == "yamlboard" and r.levelno > logging.INFO]
    at.run()
    assert "The database cannot sort team, note: another download may have other rows." in captions(at)
    out = tmp_path / "out.csv"
    assert main(["export", "orders", "--reports", str(folder), "--view", "detail", "--format", "csv", "-o", str(out)]) == export_cmd.TRUNCATED
    assert "cannot sort team, note: another run may keep other rows" in capsys.readouterr().err
    assert [int(r["n"]) for r in rows(out.read_text())] == list(range(1, 101))


@pytest.mark.db("postgres")
def test_a_postgresql_column_that_becomes_json(page, folder, monkeypatch, engine):
    import os

    from sqlalchemy import create_engine, text

    url = os.environ["YAMLBOARD_TEST_PG_URL"]
    db = create_engine(url)

    def do(*statements):
        with db.begin() as con:
            for s in statements:
                con.execute(text(s))

    do("drop table if exists yb_becomes_json", "create table yb_becomes_json as select i as n, 'red'::text as team, now() as at, "
       "'{}'::text as note from generate_series(1, 300) i")
    try:
        write(folder, sql="select * from yb_becomes_json where n >= :least")
        (folder / "datasources.yml").write_text(yaml.safe_dump({"shop": url}))
        monkeypatch.setenv(names.MAX_ROWS_VAR, "100")
        _, given = page()
        first = given["CSV"]()
        do("alter table yb_becomes_json alter column note type json using note::json")
        assert given["CSV"]() == first == given["CSV"]()
        assert engine._UNSORTABLE and list(engine._UNSORTABLE.values()) == [("note",)]
    finally:
        do("drop table if exists yb_becomes_json")
        db.dispose()


# --- a page without downloads on a click (lite) ---------------------------------------------------------------------------

def test_without_a_file_on_a_click_a_button_prepares_it(page, monkeypatch, caplog):
    monkeypatch.setattr(board, "SOURCE", replace(board.SOURCE, deferred_downloads=False, whole=None))
    caplog.set_level(logging.INFO, "yamlboard")
    at, given = page()
    before = len(ran(caplog))
    assert "CSV" not in given and at.button(key="orders:detail.CSV:prepare").label == "Prepare CSV, 120 rows"
    at.button(key="orders:detail.CSV:prepare").click().run()
    assert not at.exception and len(rows(given["CSV"])) == 120 and len(ran(caplog)) == before + 1
    given.clear()
    at.run()
    assert "CSV" in given and "Excel" not in given and len(ran(caplog)) == before + 1, "built once"
    given.clear()
    at.session_state["orders:filters"] = [q.Filter("team", "in", ("red",))]
    at.run()
    assert "CSV" not in given, "another result: to prepare again"


def test_an_excel_file_too_large_for_lite_is_said(page, monkeypatch):
    from yamlboard import report_view

    monkeypatch.setattr(board, "SOURCE", replace(board.SOURCE, deferred_downloads=False, whole=None))
    monkeypatch.setattr(report_view, "EAGER_XLSX_CELLS", 359)  # 120 rows of 3 columns are 360
    at, _ = page()
    assert any("Excel: up to 359 cells here" in c for c in captions(at))
    assert not [b for b in at.button if b.key == "orders:detail.XLSX:prepare"]


# --- the command, the ceiling and Excel's file ------------------------------------------------------------------------------

def test_the_command_has_the_same_ceiling(folder, tmp_path, capsys):
    def run(*extra):
        out = tmp_path / "out.csv"
        code = main(["export", "orders", "--reports", str(folder), "--view", "detail", "--format", "csv", "-o", str(out), *extra])
        return code, rows(out.read_text())

    code, whole = run()
    assert code == 0 and len(whole) == 120
    code, cut = run("--max-rows", "100")
    assert code == export_cmd.TRUNCATED and cut == whole[:100] and "cut at 100 rows" in capsys.readouterr().err


@pytest.fixture(autouse=True)
def _its_own_ceiling(monkeypatch):
    monkeypatch.setenv(names.MAX_ROWS_VAR, "")  # `export --max-rows` sets it for its process


@pytest.mark.parametrize("given, most", [("", 100_000), ("5", 5), ("0", 1), ("9999999", 1_000_000), ("many", 100_000)])
def test_the_ceiling(monkeypatch, given, most):
    monkeypatch.setenv(names.MAX_ROWS_VAR, given)
    assert export.max_rows() == most


@pytest.mark.parametrize("given", ["0", "1000001", "x"])
def test_an_option_out_of_range_is_refused(given, capsys):
    with pytest.raises(SystemExit):
        main(["run", "--max-rows", given])
    assert "--max-rows" in capsys.readouterr().err


@pytest.mark.parametrize("given", ["abc", "1e3", "-5", "0", "9999999"])
@pytest.mark.parametrize("command", [["run"], ["dev"], ["export", "orders", "--view", "detail", "--format", "csv", "-o", "x.csv", "--reports", "."]])
def test_a_variable_out_of_range_is_refused_at_the_start(monkeypatch, capsys, given, command):
    monkeypatch.setenv(names.MAX_ROWS_VAR, given)
    assert main(command) == 2 and names.MAX_ROWS_VAR in capsys.readouterr().err


def test_a_file_of_one_row_in_french(page, monkeypatch):
    monkeypatch.setenv(i18n.VAR, "fr")
    monkeypatch.setenv(names.MAX_ROWS_VAR, "1")
    at, given = page()
    assert "La première ligne sur 120" in captions(at) and given["labels"][0] == "CSV, première ligne"


def test_an_excel_file_written_as_it_is_made():
    """What pandas wrote before: the same values, formats and types."""
    n = export._XLSX_ROWS + 1
    at = pd.Timestamp("2026-01-02 03:04:05", tz="UTC")
    df = pd.DataFrame({"i": range(n), "f": [0.5, float("nan"), float("inf")] + [1.0] * (n - 3), "t": [at] * (n - 1) + [pd.NaT],
                       "s": ["=1+1", "a\x07b", None] + ["x"] * (n - 3), "b": [True] * n})
    sheet = openpyxl.load_workbook(io.BytesIO(export.to_xlsx(df, "s" * 40)))["s" * 31]
    found = list(sheet.iter_rows())
    assert len(found) == n + 1 and [c.value for c in found[0]] == list(df)
    first, second, third, last = found[1], found[2], found[3], found[-1]
    assert [c.value for c in first] == [0, 0.5, datetime(2026, 1, 2, 3, 4, 5), "=1+1", True]
    assert first[3].data_type == "s" and first[3].quotePrefix and first[2].number_format == "YYYY-MM-DD HH:MM:SS"
    assert second[1].value is None and second[3].value == "ab", "an Excel file cannot hold a control character"
    assert third[1].value == "inf" and third[3].value is None and last[2].value is None and last[0].value == n - 1
