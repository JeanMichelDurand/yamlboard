"""Reports that join several datasources (``sources:``): docs/design/sources.md."""

import contextlib
import json
import re
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import duckdb
import pandas as pd
import pyarrow as pa
import pytest
import yaml

from tests.conftest import db_url
from yamlboard import alerts, board, cli, export_cmd, sources
from yamlboard import engine as eng
from yamlboard import query as q
from yamlboard.engine import SourceError, Workspace, columns_for, run
from yamlboard.schema import Aggregation, FieldType, Grain, Report, ReportError, parse_report

SRC = Path(__file__).parents[1] / "src" / "yamlboard"
EXAMPLE = Path(__file__).parents[1] / "examples" / "sources"
MEMORY = "duckdb:///:memory:"
F = FieldType


@pytest.fixture(autouse=True)
def fresh():
    sources.forget()
    yield
    sources.forget()


@pytest.fixture
def folder(tmp_path):
    """A SQLite time log and a DuckDB file of projects, and a report that joins them."""
    with sqlite3.connect(tmp_path / "time.db") as con:
        con.execute("create table entry (project_id integer, day date, hours real)")
        con.executemany("insert into entry values (?, ?, ?)",
                        [(1 + i % 3, f"2026-01-{1 + i % 28:02}", 1 + i % 4) for i in range(120)])
    con.close()
    with duckdb.connect(str(tmp_path / "erp.duckdb")) as con:
        con.execute("create table project as select * from (values (1, 'Site', 'North', 100.50), "
                    "(2, 'App', 'South', 80.25), (4, 'Idle', 'North', 10.00)) t(id, name, region, budget)")
    (tmp_path / "datasources.yml").write_text(
        f"timelog: sqlite:///{tmp_path}/time.db\nerp: duckdb:///{tmp_path}/erp.duckdb?access_mode=read_only\n")
    write(tmp_path)
    return tmp_path


def joined(**over) -> dict:
    return {
        "id": "costs", "title": "Costs",
        "parameters": [{"name": "since", "type": "date", "default": "2026-01-01"}],
        "sources": {
            "logged": {"datasource": "timelog", "types": {"day": "date"},
                       "sql": "select project_id, day, hours from entry where day >= :since"},
            "project": {"datasource": "erp", "sql": "select * from project"}},
        "sql": "select l.day, p.name, l.hours, p.budget from logged l join project p on p.id = l.project_id",
        "result_columns": [
            {"name": "day", "type": "date", "filterable": True, "groupable_rows": True, "grains": ["month"]},
            {"name": "name", "filterable": True, "groupable": True},
            {"name": "hours", "type": "number", "measures": ["sum"]},
            {"name": "budget", "type": "number", "measures": ["max"]}],
        "view": {"rows": ["name"], "measures": [{"field": "hours", "aggregation": "sum"}]}, **over}


def write(folder: Path, **over) -> None:
    (folder / "costs.yml").write_text(yaml.safe_dump(joined(**over), sort_keys=False))


def make(name="t", sql="select 1 as a", *, url=MEMORY, binds=(), types=(), max_rows=1000) -> q.SourceQuery:
    return q.SourceQuery(name, "db", url, sql, tuple(binds), tuple(types), max_rows)


def read(place, sql: str) -> list[tuple]:
    return [tuple(r) for r in run(sources.engine_at(place), q.Statement(sql, {})).itertuples(index=False)]


# --- the file --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("over, message", [
    ({"datasource": "erp"}, "datasource and sources"),
    ({"sources": {"my table": {"datasource": "erp", "sql": "select 1"}}}, "not a table name"),
    ({"sources": {'a" as select 1; --': {"datasource": "erp", "sql": "select 1"}}}, "not a table name"),
    ({"sources": {"yb_rows": {"datasource": "erp", "sql": "select 1"}}}, "reserved"),
    ({"sources": {n: {"datasource": "erp", "sql": "select 1"} for n in ("a", "A")}}, "another case"),
    ({"sources": {"a": {"sql": "select 1"}}}, "sources.a.datasource"),
    ({"sources": {"a": {"datasource": "erp", "sql": "select 1", "request": {"path": "/"}}}}, "request"),
    ({"sources": {"a": {"datasource": "erp", "sql": "select :nope"}}}, "nope"),
    ({"sources": {"a": {"datasource": "erp", "sql": "select 1 where x = :reader_x"}}}, "sources.a: reader values"),
    ({"sources": {"a": {"datasource": "erp", "sql": "select 1", "max_rows": 0}}}, "max_rows"),
])
def test_a_wrong_file_says_what_is_wrong(over, message):
    with pytest.raises(ReportError, match=re.escape(message)):
        parse_report(yaml.safe_dump(joined(**over)), "r")


def test_a_report_with_sources_survives_json():
    report = Report.model_validate(joined())
    assert Report.model_validate_json(report.model_dump_json()) == report
    assert report.datasource == ""  # never the default connection by mistake


def test_a_parameter_only_a_source_binds_is_used_and_an_unused_one_is_not():
    Report.model_validate(joined())
    with pytest.raises(ValueError, match="since"):
        Report.model_validate(joined(sources={"logged": {"datasource": "timelog", "sql": "select 1 as day"}}))


def test_a_snippet_goes_into_a_source_and_its_error_names_the_line():
    text = ("id: r\ntitle: R\nsnippets: {recent: day > 1}\nsources:\n  a:\n    datasource: d\n    sql: |\n"
            "      select day from t\n      where {{ snippet('NAME') }}\nsql: select * from a\nresult_columns: [{name: day}]\n")
    assert "where day > 1" in parse_report(text.replace("NAME", "recent"), "r").sources["a"].sql
    with pytest.raises(ReportError, match="line 9: .*nope"):
        parse_report(text.replace("NAME", "nope"), "r")


def test_an_unknown_datasource_names_its_source(folder):
    write(folder, sources={"logged": {"datasource": "nope", "sql": "select :since"}})
    assert Workspace.open(folder).errors["costs"] == \
        "report 'costs': unknown datasource 'nope' (source 'logged')"


@pytest.mark.parametrize("caches, own, expected", [
    ({"timelog": "5m", "erp": "1h"}, None, 300), ({"timelog": "5m"}, None, 300), ({"timelog": "1h"}, None, 600),
    ({}, None, None), ({"timelog": "5m"}, "2h", 7200)])
def test_the_shortest_cache_of_its_datasources(folder, monkeypatch, caches, own, expected):
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    (folder / "datasources.yml").write_text(yaml.safe_dump(
        {n: {"url": MEMORY, **({"cache": caches[n]} if n in caches else {})} for n in ("timelog", "erp")}))
    write(folder, **({"cache": own} if own else {}))
    assert Workspace.open(folder).reports["costs"].cache == expected


# --- the join --------------------------------------------------------------------------------------------------


def test_two_databases_make_one_report(folder):
    ws = Workspace.open(folder)
    report = ws.reports["costs"]
    place = q.place(report, ws.url(report), {"since": "2026-01-15"})
    engine = sources.engine_at(place)
    params = q.coerce_parameters(report, {"since": "2026-01-15"})
    cmap = columns_for(engine, report, params)
    df = run(engine, q.aggregate(report, sources.dialect_at(place), params, [q.Filter("name", "in", ("Site",))],
                                 rows=[q.Group("day", Grain.MONTH)],
                                 measures=[q.Measure("hours", Aggregation.SUM)], columns_map=cmap))
    with sqlite3.connect(folder / "time.db") as con:
        hours = con.execute("select sum(hours) from entry where project_id = 1 and day >= '2026-01-15'").fetchone()[0]
    con.close()
    assert float(df["sum_hours"].iloc[0]) == hours and len(df) == 1
    assert df["day"].iloc[0] == pd.Timestamp("2026-01-01", tz="UTC")


def test_a_value_reaches_a_source_as_a_bind_only():
    report = Report.model_validate(joined(parameters=[{"name": "since"}]))
    evil = "x' or 1=1; drop table entry --"
    place = q.place(report, {"logged": "a", "project": "b"}, {"since": evil})
    assert dict(place.sources[0].binds) == {"since": evil} and place.sources[1].binds == ()
    assert all(evil not in s.sql for s in place.sources)


def test_a_report_with_sources_never_runs_on_one_url():
    with pytest.raises(ValueError, match="joins several"):
        q.place(Report.model_validate(joined()), MEMORY, {})


@pytest.mark.parametrize("sql", [
    "select * from read_csv('/etc/hostname')", "select * from outside", "attach '/tmp/x.duckdb'",
    "copy t to '/tmp/yb-w1-out.csv'", "install httpfs", "set enable_external_access = true"])
def test_the_joining_database_reads_the_sources_and_nothing_else(sql):
    outside = pd.DataFrame({"a": [1]})  # noqa: F841 — DuckDB would find a frame of this name by itself
    engine = sources.engine_at(q.Joined((make(),)))
    with pytest.raises(eng.DB_ERRORS):
        run(engine, q.Statement(sql, {}))


# --- types ----------------------------------------------------------------------------------------------------


def typed(values, declared=None, described=None, batch=2):
    rows = sources.Rows(["a"], {"a": declared} if declared else {}, [described], 1000)
    for i in range(0, len(values), batch):
        rows.add([(v,) for v in values[i:i + batch]])
    column = rows.table()["a"]
    return column.type, column.to_pylist()


@pytest.mark.parametrize("values, kind, out", [
    ([1, None, 3], pa.int64(), None),
    ([1, 2, Decimal("1.50")], pa.decimal128(38, 2), [Decimal("1.00"), Decimal("2.00"), Decimal("1.50")]),
    ([Decimal("1.5"), Decimal("20.25"), None], pa.decimal128(18, 2), [Decimal("1.50"), Decimal("20.25"), None]),
    ([Decimal("1E+3")], pa.decimal128(18, 0), [Decimal(1000)]),
    ([2**64, 1, 2], pa.decimal128(38, 0), [Decimal(2**64), Decimal(1), Decimal(2)]),
    ([Decimal(1), Decimal("NaN")], pa.float64(), ...),
    ([Decimal(1) / 3, Decimal("0." + "3" * 40)], pa.float64(), [1 / 3, 1 / 3]),  # Oracle's 1/3 has 40 digits
    ([2**53, 0.5], pa.float64(), None),
    ([1, 2, 0.5], pa.float64(), None),
    ([True, None, False], pa.bool_(), None),
    ([date(2026, 1, 2), None], pa.date32(), None),
    ([date(2026, 1, 2), date(2026, 1, 3), datetime(2026, 1, 2, 3)], pa.timestamp("us"),
     [datetime(2026, 1, 2), datetime(2026, 1, 3), datetime(2026, 1, 2, 3)]),
    ([datetime(2026, 1, 2, 3, tzinfo=timezone(timedelta(hours=2)))], pa.timestamp("us"), [datetime(2026, 1, 2, 1)]),
    ([timedelta(hours=30)], pa.duration("us"), None),
    ([clock(9, 30)], pa.time64("us"), None),
    ([b"\x00", bytearray(b"a"), memoryview(b"b")], pa.binary(), [b"\x00", b"a", b"b"]),
    ([UUID(int=1), None], pa.string(), [str(UUID(int=1)), None]),
    ([{"é": 1}, [1, 2]], pa.string(), ['{"é": 1}', "[1, 2]"]),
    ([None, None, "x"], pa.string(), None),
    ([None], pa.string(), None),
])
def test_values_keep_their_type(values, kind, out):
    got_kind, got = typed(values)
    assert got_kind == kind
    if out is not ...:
        assert got == (values if out is None else out)


@pytest.mark.parametrize("values", [[1, "a"], [1, 2, "a"], [date(2026, 1, 1), "x"], ["a", "b", b"c"], [True, "a"],
                                    [True, 2], [True, True, 2], [0.5, 1, True], [{"a": 1}, "x"], [[1], None, "x"]])
def test_mixed_types_are_an_error_not_a_guess(values):
    for ordered in (values, values[::-1]):  # in one batch or in two, and whichever comes first
        for batch in (1, 2, 3):
            with pytest.raises(sources.BadRows, match="'a' mixes .*types"):
                typed(ordered, batch=batch)


@pytest.mark.parametrize("values", [
    [2**53 + 1, 0.5], [-(2**63), 1.5, 2**63 - 1], [2**64 + 1, 0.5], [Decimal("1" * 40), 1], [Decimal(2**60 + 1), 0.5],
    [Decimal("12345678901234567890.12"), 0.5], [2**60 + 1, Decimal("NaN")], [10**400]])
def test_a_large_number_is_never_rounded(values):
    for ordered in (values, values[::-1]):
        for batch in (1, 2, 3):
            with pytest.raises(sources.BadRows, match="'a': .* would be rounded.*cast it"):
                typed(ordered, batch=batch)


@pytest.mark.parametrize("declared, values, kind, out", [
    (F.DATE, ["2026-01-02", "", None, "2026-01-03 00:00:00", datetime(2026, 1, 4)], pa.date32(),
     [date(2026, 1, 2), None, None, date(2026, 1, 3), date(2026, 1, 4)]),
    (F.TIMESTAMP, ["2026-01-02T10:00:00+02:00", "2026-01-02 10:00:00", date(2026, 1, 2)], pa.timestamp("us"),
     [datetime(2026, 1, 2, 8), datetime(2026, 1, 2, 10), datetime(2026, 1, 2)]),
    (F.INTEGER, ["12", 3.0, Decimal(4)], pa.int64(), [12, 3, 4]),
    (F.NUMBER, ["1.50", 2], pa.decimal128(18, 2), [Decimal("1.50"), Decimal("2.00")]),
    (F.NUMBER, ["1.50", 2.5], pa.float64(), [1.5, 2.5]),
    (F.BOOLEAN, ["true", 0, "F", True], pa.bool_(), [True, False, False, True]),
    (F.STRING, [1, "", "a", True], pa.string(), ["1", "", "a", "true"]),
    (F.DATE, [], pa.date32(), []), (F.NUMBER, [None], pa.float64(), [None]),
])
def test_a_declared_type_converts(declared, values, kind, out):
    assert typed(values, declared) == (kind, out)


@pytest.mark.parametrize("declared, value", [
    (F.DATE, "02/01/2026"), (F.DATE, datetime(2026, 1, 1, 5)), (F.DATE, 5), (F.TIMESTAMP, "2026-01-02T10:00:00"),
    (F.TIMESTAMP, 5), (F.INTEGER, "1.5"), (F.INTEGER, "a"), (F.INTEGER, float("inf")), (F.NUMBER, "a"),
    (F.NUMBER, [1]), (F.BOOLEAN, "yes"), (F.BOOLEAN, 2)])
def test_a_value_that_does_not_fit_its_declared_type_is_an_error(declared, value):
    with pytest.raises(sources.BadRows, match=f"'a': .* is not a {declared.value}"):
        typed([value], declared)


def test_columns_without_a_value_take_the_drivers_type():
    empty = make(sql="select cast(1 as decimal(9,2)) as n, 1 as i, date '2026-01-01' as d, now() as t, 'x' as s, "
                     "true as b, interval 1 day as v, [1] as l where false")
    assert [r[1] for r in read(q.Joined((empty,)), "describe t")] == \
        ["DOUBLE", "BIGINT", "DATE", "TIMESTAMP", "VARCHAR", "BOOLEAN", "INTERVAL", "VARCHAR"]
    assert typed([None, "0000-00-00"], described=pa.date32()) == (pa.date32(), [None, None])  # MySQL's zero date


def test_the_drivers_codes():
    def kind(dialect, code, scale=None, precision=None):
        return sources._described(dialect, [("a", code, None, None, precision, scale, None)])[0]

    class Code:
        def __init__(self, name):
            self.name = name

    assert kind("sqlite", None) is None
    assert kind("postgresql", 1082) == pa.date32() and kind("postgresql", 99999) == pa.string()
    assert kind("mysql", 10) == pa.date32() and kind("mariadb", 246) == pa.float64()
    assert kind("oracle", Code("DB_TYPE_DATE")) == pa.timestamp("us")
    assert kind("oracle", Code("DB_TYPE_NUMBER"), 0, 9) == pa.int64()
    assert kind("oracle", Code("DB_TYPE_NUMBER"), -127, 0) == pa.float64()
    assert kind("snowflake", 0, 0) == pa.int64() and kind("snowflake", 0, 2) == pa.float64()
    assert kind("mssql", datetime) == pa.timestamp("us")
    assert kind("databricks", "decimal(10,2)") == pa.float64() and kind("bigquery", "INTEGER") == pa.int64()
    assert kind("databricks", "timestamp") == pa.timestamp("us") and kind("databricks", "array<int>") == pa.string()


def test_an_empty_source_joins_and_sums_to_nothing(folder):
    ws = Workspace.open(folder)
    report = ws.reports["costs"]
    params = q.coerce_parameters(report, {"since": "2030-01-01"})
    write(folder, sources={**joined()["sources"], "logged": {
        **joined()["sources"]["logged"], "types": {"day": "date", "hours": "number", "project_id": "integer"}}})
    ws = Workspace.open(folder)
    report = ws.reports["costs"]
    place = q.place(report, ws.url(report), params)
    engine = sources.engine_at(place)
    stmt = q.default_view(report, sources.dialect_at(place), params, columns_map=columns_for(engine, report, params))
    assert run(engine, stmt).empty


def test_records_of_an_api_make_a_table():
    rows = [{"id": 1, "opened": "2026-01-02T10:00:00Z", "tags": ["a"]}, {"id": 2, "closed": ""}]
    table = sources.from_dicts(rows, {"opened": F.TIMESTAMP, "closed": F.DATE, "cost": F.NUMBER}, 10)
    assert table.to_pylist() == [
        {"opened": datetime(2026, 1, 2, 10), "closed": None, "cost": None, "id": 1, "tags": '["a"]'},
        {"opened": None, "closed": None, "cost": None, "id": 2, "tags": None}]
    assert sources.from_dicts([], {"cost": F.NUMBER}, 10).schema.field("cost").type == pa.float64()
    with pytest.raises(sources.BadRows, match="types"):
        sources.from_dicts([], {}, 10)
    with pytest.raises(sources.BadRows, match="more than 1 rows"):
        sources.from_dicts(rows, {}, 1)


@pytest.mark.parametrize("values, kind, out", [
    ([Decimal("0.10"), 2, None], pa.decimal128(18, 2), [Decimal("0.10"), Decimal("2.00"), None]),
    ([Decimal("0." + "3" * 30), 7], pa.decimal128(38, 30), [Decimal("0." + "3" * 30), Decimal(7)]),
    ([2**64, -(10**37)], pa.decimal128(38, 0), [Decimal(2**64), Decimal(-(10**37))]),
    ([Decimal("0.1"), 0.5], pa.float64(), [0.1, 0.5]),  # the same digits
    ([Decimal("0." + "3" * 40)], None, None), ([10**39 + 1], None, None), ([Decimal("0.12345678901234567891"), 0.5], None, None),
])
def test_an_apis_numbers_are_exact_or_refused(values, kind, out):
    rows = [{"a": v} for v in values]
    if kind is None:
        with pytest.raises(sources.BadRows, match="'a': .* would be rounded"):
            sources.from_dicts(rows, {}, 10)
        assert sources.from_dicts(rows, {"a": F.STRING}, 10)["a"].to_pylist() == [str(v) for v in values]
    else:
        table = sources.from_dicts(rows, {}, 10)
        assert (table.schema.field("a").type, table["a"].to_pylist()) == (kind, out)


# --- limits and errors ----------------------------------------------------------------------------------------


def test_a_source_past_its_rows_fails_and_one_at_its_limit_does_not():
    assert read(q.Joined((make(sql="select i from range(500) r(i)", max_rows=500),)), "select count(*) from t") == [(500,)]
    with pytest.raises(SourceError, match=r"source 't' \(datasource 'db'\): more than 500 rows.*max_rows"):
        sources.engine_at(q.Joined((make(sql="select i from range(501) r(i)", max_rows=500),)))


def test_a_source_past_its_bytes_fails(monkeypatch):
    monkeypatch.setattr(sources, "MAX_BYTES", 1_000_000)
    with pytest.raises(SourceError, match="more than 1 MB at row"):
        sources.engine_at(q.Joined((make(sql="select repeat('x', 1000) as x from range(5000)", max_rows=9999),)))


@pytest.mark.parametrize("sql", ["select i, repeat('x', 2000000) as x from range(20) r(i)",
                                 "select i, repeat('x', if(i < 300, 1, 2000000)) as x from range(400) r(i)"])
def test_wide_rows_are_stopped_before_many_are_read(monkeypatch, sql):
    """Only a batch already asked for can pass the limit: one row at first, then as many as the widest seen allows."""
    monkeypatch.setattr(sources, "MAX_BYTES", 5_000_000)
    monkeypatch.setattr(sources, "_FETCH_ROWS", 20)
    asked, real = [], sources.Rows.add
    monkeypatch.setattr(sources.Rows, "add", lambda self, rows: asked.append(len(rows)) or real(self, rows))
    with pytest.raises(SourceError, match="more than 5 MB at row"):
        sources.engine_at(q.Joined((make(sql=sql, max_rows=9999),)))
    assert asked[0] == 1 and asked[-1] <= 20 and (sum(asked) < 6 or "300" in sql)


def test_the_sources_of_a_report_have_a_limit_together(monkeypatch):
    monkeypatch.setattr(sources, "REPORT_BYTES", 2_000_000)
    wide = "select repeat('x', 1000) as x from range(900)"
    assert sources.engine_at(q.Joined((make("a", wide), make("b", wide))))
    with pytest.raises(SourceError, match="more than 2 MB together at source 'c', the limit of a report"):
        sources.engine_at(q.Joined((make("a", wide), make("b", wide), make("c", wide))))


def test_oracles_time_zones_are_refused_and_not_dropped():
    class Code:
        def __init__(self, name):
            self.name = "DB_TYPE_" + name

    kept = [("D", Code("DATE")), ("T", Code("TIMESTAMP")), ("L", Code("TIMESTAMP_LTZ"))]
    sources._refuse_lost_zones("oracle", kept)
    sources._refuse_lost_zones("postgresql", [("AT", 1184)])
    with pytest.raises(sources.BadRows, match=r"column 'AT': .*sys_extract_utc\(AT\) as AT"):
        sources._refuse_lost_zones("oracle", [*kept, ("AT", Code("TIMESTAMP_TZ"))])


def test_two_columns_of_one_name_are_refused():
    with pytest.raises(sources.BadRows, match="two columns named a"):
        sources.Rows(["a", "b", "A"], {}, [None] * 3, 10)


def test_a_type_for_no_column_is_refused():
    with pytest.raises(SourceError, match="no such column: b; it has a"):
        sources.engine_at(q.Joined((make(types=[("b", F.DATE)]),)))


def test_a_failure_names_the_source_and_no_secret(monkeypatch, caplog):
    monkeypatch.setenv("YB_TEST_PW", "hunter2")
    url = "duckdb:///:memory:?access_mode=${YB_TEST_PW}"  # DuckDB quotes the setting it does not know
    with caplog.at_level("INFO", logger="yamlboard"), pytest.raises(SourceError, match="source 't'") as e:
        sources.engine_at(q.Joined((make(url=url),)))
    assert e.value.__cause__ is None and e.value.run_id in caplog.text
    assert "hunter2" not in str(e.value) + caplog.text
    with pytest.raises(SourceError, match="source 't'.*nope"):
        sources.engine_at(q.Joined((make(sql="select nope"),)))


@pytest.mark.parametrize("url", ["postgresql+psycopg://u:${YB_TEST_NONE}@h/x", "nodialect://h/x", "sqlite+bad:///x", "::"])
def test_a_connection_that_cannot_be_made_as_written_is_told_apart(monkeypatch, url):
    monkeypatch.delenv("YB_TEST_NONE", raising=False)
    with pytest.raises(eng.SourceSetupError, match="source 't'"):
        sources.engine_at(q.Joined((make(url=url),)))


def test_the_log_names_each_sources_run_and_masks_reader_values(caplog):
    s = make(sql="select 1 as a where 'x' in (:yb_r_mail_0)", binds=[("yb_r_mail_0", "ana@example.com")])
    with caplog.at_level("INFO", logger="yamlboard"):
        read(q.Joined((s,)), "select * from t")
    assert "ana@example.com" not in caplog.text and "<reader value>" in caplog.text
    assert re.search(r"on duckdb joining t \(run [0-9a-f-]{36}\)", caplog.text)


# --- one load, for one reader ---------------------------------------------------------------------------------


@pytest.fixture
def loads(monkeypatch):
    """The sources each load read; ``loads.hold``: an event a load waits for."""
    class Loads(list):
        hold = None

    seen, real = Loads(), sources._load_source

    def spy(s, notes):
        seen.append(s)
        if seen.hold:
            assert seen.hold.wait(20)
        return real(s, notes)

    monkeypatch.setattr(sources, "_load_source", spy)
    return seen


def owner(name: str) -> q.Joined:
    report = Report.model_validate({
        "id": "r", "title": "R", "sources": {"t": {"datasource": "db", "sql": (
            "select * from (values ('ana', 1), ('bob', 2)) v(who, n) where who in (:reader_who)")}},
        "sql": "select * from t", "result_columns": [{"name": "who"}]})
    return q.place(report, {"t": MEMORY}, q.reader_params({"who": (name,) if name else ()}))


def test_a_source_that_binds_a_reader_value_needs_a_reader():
    report = Report.model_validate(joined(sources={
        "a": {"datasource": "erp", "sql": "select 1 as day, :since where 1 in (:reader_ids)"}}))
    assert report.reader_values == ["ids"]
    with pytest.raises(q.NotAllowed):
        q.place(report, {"a": MEMORY}, {})


def test_each_reader_has_a_load_of_their_own(loads):
    for _ in range(2):
        assert read(owner("ana"), "select who from t") == [("ana",)]
        assert read(owner("bob"), "select who from t") == [("bob",)]
        assert read(owner(""), "select who from t") == []
    assert len(loads) == 3
    assert sources.engine_at(owner("ana")) is not sources.engine_at(owner("bob"))


def test_the_boards_result_cache_tells_readers_apart(loads, monkeypatch):
    """The outer statement is the same text with no bind for every reader: only the place differs."""
    monkeypatch.setattr(board.st, "session_state", {})
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.st.cache_data.clear()
    now = time.time()  # stopped: a result is asked again when the clock passes the minute
    monkeypatch.setattr(board.time, "time", lambda: now)
    ran, real = [], board.run
    monkeypatch.setattr(board, "run", lambda *a: ran.append(a) or real(*a))
    for _ in range(2):
        for name in ("ana", "bob"):
            assert board.fetch(owner(name), "select who from t", {}, 60)["who"].tolist() == [name]
    assert len(ran) == len(loads) == 2


@pytest.mark.parametrize("one, other", [
    ({"binds": [("a", 1)]}, {"binds": [("a", True)]}), ({"binds": [("a", "1")]}, {"binds": [("a", 1)]}),
    ({"binds": [("a", 1)]}, {"binds": [("a", 1.0)]}), ({"url": "x"}, {"url": "y"}), ({"name": "x"}, {"name": "y"}),
    ({"binds": [("a", "x"), ("b", "y")]}, {"binds": [("a", "x', 'b', 'y")]}), ({"max_rows": 1}, {"max_rows": 2}),
    ({"types": [("a", F.DATE)]}, {"types": [("a", F.STRING)]})])
def test_anything_that_differs_is_another_load(one, other):
    assert q.Joined((make(**one),)).key != q.Joined((make(**other),)).key


def test_many_threads_of_several_readers_each_see_their_own_rows(loads):
    """What a dashboard does: 24 threads at once, three readers, one load for each."""
    out, start = [], threading.Barrier(24)

    def cell(i):
        name = ("ana", "bob", "")[i % 3]
        start.wait()
        for _ in range(10):
            out.append((name, read(owner(name), "select who from t")))

    threads = [threading.Thread(target=cell, args=(i,)) for i in range(24)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(out) == 240 and all(rows == ([(name,)] if name else []) for name, rows in out)
    assert len(loads) == 3


def test_threads_share_a_failure_and_the_next_one_tries_again(loads):
    loads.hold = threading.Event()
    place, errors = q.Joined((make(sql="select nope"),)), []

    def cell():
        try:
            sources.engine_at(place)
        except SourceError as e:
            errors.append(e)

    threads = [threading.Thread(target=cell) for _ in range(4)]
    [t.start() for t in threads]
    time.sleep(0.3)
    loads.hold.set()
    [t.join(20) for t in threads]
    assert len(errors) == 4 and len({str(e) for e in errors}) == 1 and len(loads) == 1
    assert len({e.run_id for e in errors}) == 1 and len({id(e) for e in errors}) == 4
    cell()
    assert len(loads) == 2


def test_a_page_that_is_gone_starts_no_load_and_one_begun_is_kept(loads):
    gone = threading.Event()
    gone.set()
    with eng.abandoned_when(gone), pytest.raises(eng.Abandoned):
        sources.engine_at(owner("ana"))
    assert not loads and not sources._LOADS
    gone.clear()
    two = q.Joined((make("a"), make("b")))
    real = sources._load_source
    sources._load_source = lambda s, notes: gone.set() or real(s, notes)  # rerun while the first source loads
    try:
        with eng.abandoned_when(gone):
            engine = sources.engine_at(two)
    finally:
        sources._load_source = real
    assert sources.engine_at(two) is engine


def test_a_load_is_reused_while_it_is_fresh(loads, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(sources.time, "time", lambda: now[0])
    place = q.Joined((make(),))
    first = sources.engine_at(place)
    now[0] += sources.SERVES - 1
    assert sources.engine_at(place) is first
    now[0] += 2
    assert sources.engine_at(place) is not first and len(loads) == 2
    now[0] = 1020.0  # a slot of 60 seconds starts
    slot = q.Joined((make(),), slot=(60, int(now[0] // 60), 0))
    second = sources.engine_at(slot)
    now[0] = (now[0] // 60 + 1) * 60 - 1
    assert sources.engine_at(slot) is second
    now[0] += 1  # the slot ends: the rows are dropped, not only unused
    sources.engine_at(place)
    assert not any(k[0] == 60 for k in sources._LOADS)


@pytest.mark.parametrize("cache", [1, 600])
def test_a_load_that_outlasts_its_slot_serves_the_page(loads, monkeypatch, cache):
    """A page of six statements, whose slot ends while its sources load."""
    now = [1199.5]
    monkeypatch.setattr(sources.time, "time", lambda: now[0])
    spy = sources._load_source

    def slow(s, notes):
        now[0] += 1.5
        return spy(s, notes)

    monkeypatch.setattr(sources, "_load_source", slow)
    for _ in range(6):
        sources.engine_at(q.Joined((make(),), slot=(cache, int(now[0] // cache), 0)))
        now[0] += 0.3
    assert len(loads) == 1
    now[0] += sources.SERVES  # then a load of the slot before is not used any more
    sources.engine_at(q.Joined((make(),), slot=(cache, int(now[0] // cache), 0)))
    assert len(loads) == 2


def test_a_refresh_loads_again_for_whoever_asks(loads, monkeypatch, midday):
    """Two readers of the same rows: the second one's refresh does not get what the first one's found, with a cache
    or without, in a joined report as in any other."""
    board.st.cache_data.clear()
    ran, real = [], board.run
    monkeypatch.setattr(board, "run", lambda *a: ran.append(a) or real(*a))
    for ttl in (600, 0):
        loads.clear()
        for session in ({}, {}):
            monkeypatch.setattr(board.st, "session_state", session)
            board.fetch(q.Joined((make(),)), "select * from t", {}, ttl)
            board.refresh()
            for _ in range(2):
                board.fetch(q.Joined((make(),)), "select * from t", {}, ttl)
        assert len(loads) == 3  # the first page, shared, and each reader's refresh
    ran.clear()
    for session in ({}, {}):
        monkeypatch.setattr(board.st, "session_state", session)
        board.refresh()
        board.fetch(MEMORY, "select 1 as a", {}, 600)
    assert len(ran) == 2


def test_a_changed_variable_is_another_database(tmp_path, monkeypatch, caplog):
    for i in (1, 2):
        with duckdb.connect(str(tmp_path / f"secret{i}.duckdb")) as con:
            con.execute(f"create table x as select {i} as a")
    place = q.Joined((make(sql="select * from x", url=f"duckdb:///{tmp_path}/${{YB_TEST_DB}}.duckdb"),))
    with caplog.at_level("DEBUG"):
        for i in (1, 2, 1):
            monkeypatch.setenv("YB_TEST_DB", f"secret{i}")
            assert read(place, "select a from t") == [(i,)]
    assert "secret" not in caplog.text + repr(list(sources._LOADS))


class _Nothing:
    """A connection on which everything succeeds."""

    def __init__(self, *a):
        pass

    def __getattr__(self, name):
        return lambda *a: None


def _wide(who, name="t"):
    """10 to 20 KB of rows of its own."""
    return make(name, sql=f"select {who} as n, i from range(1000) r(i)")


def test_the_least_recently_used_load_is_let_go_but_not_under_a_reader(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(sources.time, "time", lambda: now[0])
    monkeypatch.setattr(sources, "KEPT_BYTES", 40_000)
    places = [q.Joined((_wide(i),), slot=(600, 1, 0)) for i in range(3)]
    first = sources.engine_at(places[0])
    with first.connect() as con:
        for i in (1, 0, 2):
            now[0] += sources.SERVES
            sources.engine_at(places[i])
        assert [k[2] for k in sources._LOADS] == [places[0].key[0], places[2].key[0]]
        now[0] += sources.SERVES
        sources.engine_at(places[1])
        assert [k[2] for k in sources._LOADS] == [places[2].key[0], places[1].key[0]]
        assert con.exec_driver_sql("select count(*) from t").scalar() == 1000  # still open here


def test_pages_read_in_turn_never_let_each_others_loads_go(loads, monkeypatch):
    """Four readers past the limit together: a load each, not one per statement; and the memory comes back."""
    monkeypatch.setattr(sources, "KEPT_BYTES", 40_000)
    monkeypatch.setattr(sources, "SERVES", 0.6)
    places = [q.Joined((_wide(i),), slot=(10**10, 0, 0)) for i in range(4)]
    for _ in range(6):
        for p in places:
            sources.engine_at(p)
    assert len(loads) == 4 and len(sources._LOADS) == 4
    deadline = time.time() + 20
    while len(sources._LOADS) > 2 and time.time() < deadline:  # nobody asks again
        time.sleep(0.05)
    assert [k[2] for k in sources._LOADS] == [p.key[0] for p in places[2:]]


def test_a_load_past_its_slot_is_not_for_who_refreshed_after_it(loads, monkeypatch):
    now = [659.0]
    monkeypatch.setattr(sources.time, "time", lambda: now[0])
    monkeypatch.setattr(board.time, "time_ns", lambda: int(now[0] * 1e9))
    monkeypatch.setattr(board, "run", lambda *a: board.pd.DataFrame())
    board.st.cache_data.clear()
    a, b = {}, {}

    def look(session, sql):
        monkeypatch.setattr(board.st, "session_state", session)
        board.fetch(q.Joined((make(),)), sql, {}, 60)

    look(b, "select 1")
    now[0] = 661.0
    look(b, "select 2")
    assert len(loads) == 1  # nobody refreshed: the page goes on with its rows
    now[0] = 719.0
    look(b, "select 3")
    now[0] = 719.5
    monkeypatch.setattr(board.st, "session_state", a)
    board.refresh()
    look(a, "select 3")
    assert len(loads) == 3
    now[0] = 721.0
    look(b, "select 4")
    look(a, "select 4")
    look(a, "select 5")
    assert len(loads) == 4  # one for the new slot, both readers'


@pytest.mark.parametrize("error", [None, MemoryError])
def test_a_failed_load_gives_its_memory_back_at_once(monkeypatch, error):
    import gc
    import weakref

    class Table:
        nbytes = 60

    made = []

    def load(s, notes):
        if error and made:
            raise error("full")
        made.append(weakref.ref(t := Table()))
        return t, "r"

    monkeypatch.setattr(sources, "_load_source", load)
    monkeypatch.setattr(sources, "REPORT_BYTES", 100 if error else 50)
    if error:
        monkeypatch.setattr(sources.duckdb, "connect", _Nothing)
    gc.disable()
    try:
        with contextlib.suppress(Exception):
            sources.engine_at(q.Joined((make("a"), make("b"))))
        assert made and made[0]() is None
    finally:
        gc.enable()


# --- the commands ---------------------------------------------------------------------------------------------


def test_validate_check_test_and_sql(folder, capsys):
    write(folder, tests=[{"not_null": ["name"]}, {"row_count": {"min": 1}}])
    assert cli.main(["validate", str(folder)]) == 0
    assert cli.main(["check", str(folder)]) == 0
    assert cli.main(["test", str(folder)]) == 0
    assert "PASS   costs  not_null(name)" in capsys.readouterr().out
    assert cli.main(["sql", str(folder / "costs.yml")]) == 0
    out = capsys.readouterr().out
    assert "-- source logged, on the datasource timelog\nselect project_id" in out and "FROM (\nselect l.day" in out
    assert "{'since': datetime.date(2026, 1, 1)}" in out
    assert cli.main(["sql", str(folder / "costs.yml"), "--dialect", "postgresql"]) == 1
    assert "joins its sources in DuckDB" in capsys.readouterr().err


def test_check_reports_a_source_that_fails(folder, capsys):
    write(folder, sources={**joined()["sources"], "project": {"datasource": "erp", "sql": "select nope from project"}})
    assert cli.main(["check", str(folder)]) == 1
    assert "report 'costs': source 'project' (datasource 'erp'): " in capsys.readouterr().err


def test_check_compiles_a_report_of_reader_values_with_no_row(folder, capsys):
    rls = {**joined()["sources"], "project": {"datasource": "erp",
                                              "sql": "select * from project where region in (:reader_regions)"}}
    write(folder, sources=rls, tests=[{"row_count": {"min": 1}}])
    assert cli.main(["check", str(folder)]) == 0
    assert cli.main(["validate", str(folder)]) != 0  # no access.yml: nobody could read it
    assert cli.main(["test", str(folder)]) == 0
    assert "SKIP" in capsys.readouterr().out
    code, message = export_cmd.export_report(str(folder), "costs", view="detail", fmt="csv", out=str(folder / "o.csv"))
    assert code == export_cmd.REFUSED and "reader's values" in message


def test_export_writes_the_joined_rows(folder):
    out = folder / "o.csv"
    code, message = export_cmd.export_report(str(folder), "costs", view="aggregate", fmt="csv", out=str(out),
                                             params=["since=2026-01-20"])
    assert (code, message) == (0, "")
    assert {line.split(",")[0].strip('"') for line in out.read_text("utf-8-sig").splitlines()[1:]} == {"Site", "App"}
    (folder / "erp.duckdb").unlink()
    sources.forget()
    code, message = export_cmd.export_report(str(folder), "costs", view="detail", fmt="csv", out=str(out))
    assert code == export_cmd.DB_FAILED and "source 'project'" in message
    for url in ("postgresql+psycopg://u:${YB_TEST_NONE}@h/x", "sqlite+bad:///x"):  # as for a report on one datasource
        (folder / "datasources.yml").write_text(yaml.safe_dump({"timelog": f"sqlite:///{folder}/time.db", "erp": url}))
        code, message = export_cmd.export_report(str(folder), "costs", view="detail", fmt="csv", out=str(out))
        assert code == export_cmd.USAGE and "source 'project'" in message


def test_an_alert_loads_the_sources_for_each_period(folder, loads, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-01-28")
    write(folder, parameters=[{"name": "since", "type": "date"}, {"name": "until", "type": "date"}],
          ranges=[{"start": "since", "end": "until", "label": "Period"}],
          sources={**joined()["sources"], "logged": {
              "datasource": "timelog", "types": {"day": "date"},
              "sql": "select project_id, day, hours from entry where day between :since and :until"}},
          alerts=[{"name": "Drop", "measure": {"field": "hours", "aggregation": "sum"}, "period": "last_7_days",
                   "when": {"change": {"above": 1}}, "notify": ["ops"]}])
    ws = Workspace.open(folder)
    assert not ws.errors
    report = ws.reports["costs"]
    readings = alerts.evaluate(report, report.alerts[0], ws.url(report), {})
    assert len(readings) == 1
    periods = [dict(s.binds) for s in loads if s.name == "logged"]
    assert len(periods) == 2 and periods[0]["since"] > periods[1]["since"]


# --- the pages ------------------------------------------------------------------------------------------------


def app(name, monkeypatch, **env):
    from streamlit.testing.v1 import AppTest

    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    board.st.cache_data.clear()
    board.st.cache_resource.clear()
    return AppTest.from_file(str(SRC / name), default_timeout=60)


def test_the_board_loads_the_sources_once_for_a_page_and_its_clicks(folder, loads, monkeypatch):
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=folder)
    at.run()
    assert not at.exception and not at.error
    assert [s.name for s in loads] == ["logged", "project"]
    at.toggle(key="advanced").set_value(True).run()  # the SQL of each result, the pivot: other statements
    at.session_state["costs:filters"] = [q.Filter("name", "in", ("Site",))]
    at.run()
    assert not at.exception and not at.error and len(loads) == 2
    at.session_state["yb:refresh"] = time.time_ns()
    at.run()
    assert len(loads) == 4


def test_the_board_shows_a_sources_error(folder, monkeypatch):
    write(folder, sources={**joined()["sources"], "project": {"datasource": "erp", "sql": "select * from project",
                                                              "max_rows": 2}})
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=folder)
    at.run()
    assert not at.exception
    assert "source 'project' (datasource 'erp'): more than 2 rows" in at.error[0].value


def test_the_cells_of_a_dashboard_share_one_load(folder, loads, monkeypatch):
    (folder / "dashboards").mkdir()
    cells = [{"report": "costs", "title": f"C{i}", "view": {"chart": "bar", "row": row}}
             for i, row in enumerate(["name", "day", "name", "day", "name", "day"])]
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": cells}))
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=folder)
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error
    assert len(at.get("vega_lite_chart") or at.get("arrow_vega_lite_chart")) == 6
    assert sorted(s.name for s in loads) == ["logged", "project"]


def test_two_signed_in_readers_never_share_rows(folder, loads, monkeypatch):
    """The whole route: access.yml, the page, both caches; the readers open the report in turn, twice."""
    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)
    write(folder, sources={**joined()["sources"], "project": {
        "datasource": "erp", "sql": "select * from project where region in (:reader_regions)"}})
    (folder / "access.yml").write_text(yaml.safe_dump({
        "providers": {"google": "Google"}, "allow": {"domains": ["example.com"]}, "reader": {"regions": [
            {"values": ["North"], "emails": ["ana@example.com"]}, {"values": ["South"], "emails": ["bob@example.com"]}]}}))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    shown, real = [], board.run
    monkeypatch.setattr(board, "run", lambda *a: shown.append(real(*a)) or shown[-1])
    for turn in range(2):
        for who, own in (("ana", "Site"), ("bob", "App")):
            monkeypatch.setattr(board, "claims", lambda who=who: {"email": f"{who}@example.com", "email_verified": True})
            board._access.clear()
            board.st.cache_data.clear()  # the results' cache: the rows' own must keep them apart by itself
            shown.clear()
            from streamlit.testing.v1 import AppTest
            monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
            at = AppTest.from_file(str(SRC / "app.py"), default_timeout=60).run()
            assert not at.exception and not at.error
            names = {v for df in shown if "name" in df for v in df["name"]}
            assert names == {own}, (turn, who)
    assert len([s for s in loads if s.name == "project"]) == 2


def test_the_dev_app_finds_the_datasources(folder, monkeypatch):
    at = app("dev.py", monkeypatch, YAMLBOARD_DEV_YAML=folder / "costs.yml",
             YAMLBOARD_DEV_DATASOURCES=folder / "datasources.yml")
    at.run().switch_page("dev_pages/report.py").run()
    assert not at.exception and not at.error
    assert any("its own datasources (`timelog`, `erp`)" in c.value for c in at.caption)
    assert next(b for b in at.button if b.label == "Test its SQL").disabled
    monkeypatch.delenv("YAMLBOARD_DEV_DATASOURCES")
    at.run()
    assert not at.exception and "--datasources FILE" in at.error[0].value


@pytest.mark.parametrize("args, found", [
    ([], None), (["--yaml", "costs.yml"], "datasources.yml"), (["--yaml", "sub/r.yml"], "datasources.yml"),
    (["--yaml", "costs.yml", "--datasources", "other.yml"], "other.yml")])
def test_dev_passes_the_datasources_file(folder, monkeypatch, args, found):
    monkeypatch.chdir(folder)
    (folder / "sub").mkdir()
    (folder / "sub" / "r.yml").write_text("id: r\n")
    seen = {}
    monkeypatch.setattr(cli, "_streamlit", lambda app, env, *rest: seen.update(env) or 0)
    assert cli.main(["dev", *args]) == 0
    assert seen.get("YAMLBOARD_DEV_DATASOURCES") == (str((folder / found).resolve()) if found else None)


def test_lite_refuses_such_a_report(monkeypatch):
    """The page lite and the dev app share, without the ``joined`` lite does not pass."""
    from streamlit.testing.v1 import AppTest

    lite = (SRC / "lite" / "lite_pages" / "report.py").read_text("utf-8")
    assert "joined=" not in lite

    def page(text):
        import streamlit as st

        from yamlboard import board, report_page
        for k, v in {"yaml_text": text, "yaml_version": 0, "tested_params": {}}.items():
            st.session_state.setdefault(k, v)
        report_page.draw(lambda t: None, lambda r, t: None, "duckdb", board.SOURCE, lambda: None, "x")

    for focus in (False, True):
        at = AppTest.from_function(page, args=(yaml.safe_dump(joined()),))
        at.session_state["costs:focus"] = "chart" if focus else None
        at.run()
        assert not at.exception and not at.error
        assert any("which cannot reach them" in i.value for i in at.info)


def test_the_example_joins_its_two_databases(capsys):
    assert cli.main(["test", str(EXAMPLE), "-p", "start=2020-01-01", "-p", "end=2030-01-01"]) == 0
    assert capsys.readouterr().out.count("PASS") == 3


# --- real servers ---------------------------------------------------------------------------------------------


def exec_all(url: str, *statements: str) -> None:
    from sqlalchemy import create_engine, text

    engine = create_engine(url)
    with engine.begin() as con:
        for s in statements:
            con.execute(text(s))
    engine.dispose()


def server_report(folder, **srcs) -> tuple[Report, dict]:
    urls = {"pg": db_url("postgres"), "maria": db_url("mariadb"), "ora": db_url("oracle")}
    (folder / "datasources.yml").write_text(yaml.safe_dump({k: v or MEMORY for k, v in urls.items()}))
    (folder / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "parameters": [{"name": "since", "type": "timestamp", "required": True}],
        "sources": srcs, "sql": "select * from " + " join ".join(
            n if i == 0 else f"{n} using (id)" for i, n in enumerate(srcs)),
        "result_columns": [{"name": "id", "type": "integer"}]}))
    ws = Workspace.open(folder)
    assert not ws.errors
    return ws.reports["r"], ws.url(ws.reports["r"])


PG_TYPES = {"id": "BIGINT", "amount": "DECIMAL(18,2)", "at": "TIMESTAMP", "day": "DATE", "ok": "BOOLEAN",
            "doc": "VARCHAR", "took": "INTERVAL", "note": "VARCHAR"}
MARIA_TYPES = {"id": "BIGINT", "hours": "DECIMAL(18,2)", "seen": "TIMESTAMP", "d": "DATE", "f": "DOUBLE",
               "big": "DECIMAL(38,0)", "spent": "INTERVAL", "txt": "VARCHAR"}


@pytest.fixture
def servers(tmp_path):
    exec_all(db_url("postgres"), "set time zone 'UTC'", "drop table if exists yb_src_pg",
             "create table yb_src_pg (id int, amount numeric(12,2), at timestamptz, day date, ok boolean, doc jsonb, "
             "took interval, note text)",
             "insert into yb_src_pg select i, i + 0.25, timestamptz '2026-01-01 10:00+02' + i * interval '1 day', "
             "date '2026-01-01' + i, i % 2 = 0, '{\"a\": 1}', interval '90 minutes', null from generate_series(1, 2000) i")
    exec_all(db_url("mariadb"), "drop table if exists yb_src_my",
             "create table yb_src_my (id int, hours decimal(8,2), seen datetime, d date, f double, big bigint unsigned, "
             "spent time, txt text)",
             "insert into yb_src_my values " + ", ".join(
                 f"({i}, {i} / 4, '2026-01-01 08:00:00' + interval {i} day, '2026-01-01', 0.5, 18446744073709551615, "
                 "'01:30:00', 'é')" for i in range(1, 2001)))
    yield tmp_path
    exec_all(db_url("postgres"), "drop table yb_src_pg")
    exec_all(db_url("mariadb"), "drop table yb_src_my")


@pytest.mark.db("postgres")
@pytest.mark.db("mariadb")
def test_a_mariadb_table_joins_a_postgresql_one(servers):
    report, urls = server_report(
        servers, p={"datasource": "pg", "sql": "select * from yb_src_pg where at > :since"},
        m={"datasource": "maria", "sql": "select * from yb_src_my where seen > :since"})
    place = q.place(report, urls, {"since": "2026-06-01T00:00:00Z"})
    n = (datetime(2026, 1, 1) + timedelta(days=2000) - datetime(2026, 6, 1)).days + 1
    assert read(place, "select count(*), sum(amount) - sum(hours * 4), min(p.at = m.seen) from p join m using (id)") == \
        [(n, Decimal("0.25") * n, True)]
    no_value = {"DECIMAL(18,2)": "DOUBLE", "DECIMAL(38,0)": "BIGINT"}  # numbers still, from the driver's word alone
    for since, rows in (("2026-06-01T00:00:00Z", n), ("2040-01-01T00:00:00Z", 0)):
        place = q.place(report, urls, {"since": since})
        assert read(place, "select count(*) from p") == [(rows,)]
        for table, kinds in (("p", PG_TYPES), ("m", MARIA_TYPES)):
            got = {r[0]: r[1] for r in read(place, f"describe {table}")}
            assert got == (kinds if rows else {k: no_value.get(v, v) for k, v in kinds.items()})


@pytest.mark.db("postgres")
@pytest.mark.db("mariadb")
def test_a_limit_stops_a_large_table_on_a_server(servers):
    report, urls = server_report(servers, big={
        "datasource": "maria", "max_rows": 1000, "sql": "select a.id, :since as s from yb_src_my a, yb_src_my b"})
    start = time.perf_counter()
    with pytest.raises(SourceError, match="more than 1,000 rows"):
        sources.engine_at(q.place(report, urls, {"since": "2026-01-01"}))
    assert time.perf_counter() - start < 5  # four million rows: the limit is the database's too


@pytest.mark.db("oracle")
def test_an_oracle_source(tmp_path):
    drop = "begin execute immediate 'drop table yb_src_ora'; exception when others then null; end;"
    exec_all(db_url("oracle"), drop, "create table yb_src_ora (id number(9), amount number(12,2), day date, "
             "at timestamp, note varchar2(20), doc clob, ratio binary_double)",
             "insert into yb_src_ora select level, level + 0.25, date '2026-01-01' + level, "
             "timestamp '2026-01-01 10:00:00', 'n' || level, to_clob('text'), 0.5 from dual connect by level <= 300")
    report, urls = server_report(tmp_path, o={
        "datasource": "ora", "sql": "select id, amount, day, at, note, doc, ratio from yb_src_ora where day > :since"})
    place = q.place(report, urls, {"since": "2026-01-01"})
    assert read(place, "select count(*), sum(amount), min(day), min(doc) from o") == \
        [(300, Decimal("45225.00"), pd.Timestamp("2026-01-02", tz="UTC"), "text")]
    names = {r[0]: r[1] for r in read(place, "describe o")}
    assert names == {"ID": "BIGINT", "AMOUNT": "DECIMAL(18,2)", "DAY": "TIMESTAMP", "AT": "TIMESTAMP",
                     "NOTE": "VARCHAR", "DOC": "VARCHAR", "RATIO": "DOUBLE"}
    empty = {r[0]: r[1] for r in read(q.place(report, urls, {"since": "2040-01-01"}), "describe o")}
    assert empty == {**names, "AMOUNT": "DOUBLE"}
    zoned = "timestamp '2026-01-01 23:00:00 -05:00'"
    with pytest.raises(SourceError, match=r"source 'z' .*column 'AT': .*sys_extract_utc\(AT\)"):
        read(q.Joined((make("z", f"select 1 as id, {zoned} as at from dual", url=urls["o"]),)), "select * from z")
    for utc in (f"sys_extract_utc({zoned})", f"cast({zoned} as timestamp with local time zone)"):
        assert read(q.Joined((make("z", f"select {utc} as at from dual", url=urls["o"]),)), "select * from z") == \
            [(pd.Timestamp("2026-01-02 04:00", tz="UTC"),)]
    assert read(q.Joined((make("z", "select 1/3 as x from dual", url=urls["o"]),)), "select round(x, 9) from z") == \
        [(round(1 / 3, 9),)]
    exec_all(db_url("oracle"), drop)
