"""``time_zone`` of ``board.yml``: the days, weeks, months and hours of a zone, the same in Python and on every database."""

import io
import json
import os
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import yaml
from streamlit.testing.v1 import AppTest

from tests.sql_without_zone import statements
from tests.test_app import APP, charts_of, detail_of
from tests.test_region import SERVERS, SUNDAY, URLS
from yamlboard import alerts, charts, dashboards, export, gantt, kpi, links, region, settings, times
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import DIALECTS, TimescaleDB
from yamlboard.engine import Workspace, columns_for, dialect_of, engine_for, run
from yamlboard.schema import Aggregation, ChartType, Grain, Report, load_reports
from yamlboard.sources import engine_at

COUNT, TOTAL = q.Measure("*", Aggregation.COUNT), q.Measure("n", Aggregation.SUM)
NY, PARIS = "America/New_York", "Europe/Paris"
# A day around which each zone's clock changes, or one like any other. Lord Howe's change is of 30 minutes; in Beirut and
# São Paulo, midnight is what the clock skips; Havana has midnight twice; Kolkata and Kathmandu are not whole hours away.
CHANGES = {
    NY: ["2026-03-08", "2026-11-01"], PARIS: ["2026-03-29", "2026-10-25"], "Asia/Kolkata": ["2026-05-01"],
    "Asia/Kathmandu": ["2026-01-01"], "Australia/Lord_Howe": ["2026-04-05", "2026-10-04"], "America/Sao_Paulo": ["2018-02-18", "2018-11-04"],
    "Asia/Beirut": ["2026-03-29", "2026-10-25"], "America/Havana": ["2026-03-08", "2026-11-01"]}


def instants(zone: str) -> list[datetime]:
    """Every 10 minutes, from 26 hours before the day to 50 hours after it starts in UTC."""
    return [datetime.fromisoformat(d) + timedelta(minutes=10 * i) for d in CHANGES[zone] for i in range(-6 * 26, 6 * 50)]


def clock(at: datetime, zone: str) -> datetime:
    """What a clock shows there, asked of Python alone: no arithmetic shared with the code tested."""
    return at.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(zone)).replace(tzinfo=None)


def period(at: datetime, zone: str, grain: Grain, first: int = 0) -> datetime:
    """The start of the period ``at`` is in: a day there, or the instant its hour or its minute starts at."""
    there = clock(at, zone)
    if grain is Grain.MINUTE:
        return at.replace(second=0)
    if grain is Grain.HOUR:
        return at - timedelta(minutes=there.minute, seconds=there.second)
    day = there.date()
    if grain is Grain.WEEK:
        while day.weekday() != first:
            day -= timedelta(days=1)
    if grain in (Grain.MONTH, Grain.QUARTER, Grain.YEAR):
        month = {Grain.MONTH: day.month, Grain.QUARTER: (day.month - 1) // 3 * 3 + 1, Grain.YEAR: 1}[grain]
        day = day.replace(day=1, month=month)
    return datetime(day.year, day.month, day.day)


# --- without a zone ---------------------------------------------------------------------------------------------------


def test_a_board_without_a_zone_has_the_sql_it_had(monkeypatch):
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-03-10")
    assert "\n".join(statements()) == (Path(__file__).parent / "fixtures" / "sql_without_zone.txt").read_text(encoding="utf-8")


# --- the file ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "zone"), [
    ("", None), ("region: en-US", None), ("time_zone: Europe/Paris", PARIS), ("time_zone: europe/paris", PARIS), ("time_zone: UTC", None),
    ("time_zone: Etc/UTC", None)])
def test_the_zone_of_a_board(tmp_path, text, zone):
    (tmp_path / "board.yml").write_text(text)
    assert region.load(tmp_path).zone == zone


@pytest.mark.parametrize("text", ["time_zone: Paris", "time_zone: '+02:00'", "time_zone: CEST", "time_zone: 2", "time_zone: ''"])
def test_a_wrong_zone_is_refused(tmp_path, text):
    (tmp_path / "board.yml").write_text(text)
    with pytest.raises(region.RegionError, match="time_zone"):
        region.load(tmp_path)


# --- in Python --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("zone", CHANGES)
def test_python_s_periods(zone):
    found = instants(zone)
    for at in found:
        assert times.wall(at, zone) == clock(at, zone)
        back = times.utc(clock(at, zone), zone)
        assert back <= at and clock(back, zone) == clock(at, zone)  # the first of the two, in the hour that comes twice
        for grain in Grain:
            assert times.period_start(at, grain, SUNDAY, zone) == period(at, zone, grain, SUNDAY), (at, grain)
    for grain in (Grain.HOUR, Grain.DAY, Grain.WEEK, Grain.MONTH):
        first = found[:6 * 76]  # around one change
        starts = times.period_starts(first[0], first[-1], grain, SUNDAY, zone)
        assert starts == sorted({period(at, zone, grain, SUNDAY) for at in first})


@pytest.mark.parametrize("zone", CHANGES)
def test_a_day_is_the_instants_between_two_midnights(zone):
    for at in instants(zone):
        day = clock(at, zone).date()
        assert times.day_start(day, zone) <= at < times.day_start(day + timedelta(days=1), zone)


def test_the_time_a_clock_skips_is_the_change():
    assert times.utc(datetime(2026, 3, 8, 2, 30), NY) == datetime(2026, 3, 8, 7)
    assert times.day_start(date(2018, 11, 4), "America/Sao_Paulo") == datetime(2018, 11, 4, 3)


# --- on every database ------------------------------------------------------------------------------------------------


FIELDS = [{"name": "ts", "type": "timestamp", "filterable": True, "groupable": True, "grains": "all"},
          {"name": "n", "type": "integer", "measures": ["sum"]}]


def table(name: str, found: list[datetime]) -> str:
    """The instants as rows, each database in its own words: ``timescale`` and ``postgres`` with a zone, the others in UTC."""
    if name == "sqlite":  # 500 SELECT at most in a UNION
        rows = ", ".join(f"('{at}', 1)" for at in found)
        return f"select column1 as ts, column2 as n from (values {rows})"
    row = {"oracle": "select timestamp '{0}' as ts, 1 as n from dual",
           "mariadb": "select cast('{0}' as datetime) as ts, 1 as n"}.get(name, "select timestamp '{0}' as ts, 1 as n")
    if name in ("timescale", "postgres"):
        row = "select timestamptz '{0}+00' as ts, 1 as n"
    return " union all ".join(row.format(at) for at in found)


def report_in(zone: str | None, sql: str, first: int = 0, **field) -> Report:
    return Report.model_validate({"id": "r", "title": "R", "sql": sql, "time_zone": zone, "first_day": first,
                                  "fields": [{**FIELDS[0], **field}, FIELDS[1]]})


def connected(name: str):
    engine = engine_for(os.environ[URLS[name]] if name in SERVERS else URLS[name])
    if name == "timescale":
        assert isinstance(dialect_of(engine), TimescaleDB)
    return engine


def counted(engine, report: Report, rows, filters=()) -> dict:
    df = run(engine, q.aggregate(report, dialect_of(engine), {}, filters, rows=rows, measures=[COUNT],
                                 columns_map=columns_for(engine, report, {})))
    return {pd.Timestamp(k).tz_localize(None).to_pydatetime(): int(n) for k, n in zip(df[rows[0].field], df[COUNT.alias], strict=True)}


ON_EACH = pytest.mark.parametrize("name", [n if n not in SERVERS else pytest.param(n, marks=pytest.mark.db(n)) for n in URLS])


@ON_EACH
@pytest.mark.parametrize("zone", CHANGES)
def test_every_database_counts_what_python_does(name, zone):
    found = instants(zone)[::3 if name == "oracle" else 1]
    engine = connected(name)
    for first in (0, SUNDAY):
        report = report_in(zone, table(name, found), first)
        for grain in Grain if first == 0 else (Grain.WEEK,):
            expected = Counter(period(at, zone, grain, first) for at in found)
            assert counted(engine, report, [q.Group("ts", grain)]) == expected, grain


@ON_EACH
@pytest.mark.parametrize("zone", [NY, "Australia/Lord_Howe"])
def test_a_click_returns_the_rows_its_bar_counts(name, zone):
    """Days of 23, 24 and 25 hours: together they are every row, and each is found again by its filter."""
    found = instants(zone)[::3 if name == "oracle" else 1]
    engine, report = connected(name), report_in(zone, table(name, found))
    for grain in (Grain.DAY, Grain.HOUR):
        bars = counted(engine, report, [q.Group("ts", grain)])
        assert sum(bars.values()) == len(found)
        for start, n in list(bars.items())[:: 1 if grain is Grain.DAY else 9]:
            picked = q.pick_filter(report.field_map["ts"], start, grain)
            sql = q.count(report, dialect_of(engine), {}, [picked], columns_map=columns_for(engine, report, {}))
            if (grain, zone) != (Grain.HOUR, "Australia/Lord_Howe"):  # its change cuts an hour in two halves of one name
                assert int(run(engine, sql).iloc[0, 0]) == n, start


@ON_EACH
@pytest.mark.parametrize("zone", [None, NY])
def test_a_click_finds_the_last_fractions_of_a_second(name, zone):
    if name == "mariadb":
        pytest.skip("this test's rows are made with datetime, which has no fractions there")
    found = [datetime(2026, 3, 2, 2, 59, 58), datetime(2026, 3, 2, 2, 59, 59, 500000), datetime(2026, 3, 2, 3, 0),
             datetime(2026, 3, 2, 3, 0, 59, 999999), datetime(2026, 3, 2, 23, 59, 59, 700000)]
    engine, report = connected(name), report_in(zone, table(name, found))
    for grain in (Grain.MINUTE, Grain.HOUR, Grain.DAY, Grain.WEEK):
        for start, n in counted(engine, report, [q.Group("ts", grain)]).items():
            for f, rows in ((picked := q.pick_filter(report.field_map["ts"], start, grain), n),
                            (q.Filter("ts", "not_between", picked.values), len(found) - n)):
                sql = q.count(report, dialect_of(engine), {}, [f], columns_map=columns_for(engine, report, {}))
                assert int(run(engine, sql).iloc[0, 0]) == rows, (start, grain, f.op)


def test_an_hour_on_oracle_is_bound_in_whole_seconds():
    report = report_in(None, "select ts, n from t")
    hour = q.pick_filter(report.field_map["ts"], datetime(2026, 3, 2, 2), Grain.HOUR)
    sql = q.count(report, DIALECTS["oracle"], {}, [hour])
    assert list(sql.binds.values()) == [datetime(2026, 3, 2, 2), datetime(2026, 3, 2, 3)]
    assert "BETWEEN" not in sql.sql
    assert "BETWEEN" in q.count(report, DIALECTS["duckdb"], {}, [hour]).sql


@ON_EACH
def test_a_pivot_by_two_periods(name):
    """The longest text: 130 changes, twice in the SELECT, the GROUP BY and the ORDER BY."""
    engine = connected(name)
    report = Report.model_validate({
        "id": "r", "title": "R", "sql": f"select ts, ts as ts2, n from ({table(name, instants(NY)[::12])}) x", "time_zone": NY,
        "fields": [*FIELDS, {**FIELDS[0], "name": "ts2"}]})
    df = run(engine, q.aggregate(report, dialect_of(engine), {}, rows=[q.Group("ts", Grain.MONTH)], columns=[q.Group("ts2", Grain.DAY)],
                                 measures=[COUNT], columns_map=columns_for(engine, report, {})))
    assert int(df[COUNT.alias].sum()) == len(instants(NY)[::12])


ZONED = {  # a column that has a zone, in each database's words, at 02:30 on the 2nd in UTC: still the 1st in New York
    "postgres": "select timestamptz '2026-03-02 03:30:00+01' as ts, 1 as n",
    "timescale": "select timestamptz '2026-03-02 03:30:00+01' as ts, 1 as n",
    "duckdb": "select timestamptz '2026-03-02 03:30:00+01' as ts, 1 as n",
    "oracle": "select timestamp '2026-03-02 03:30:00 +01:00' as ts, 1 as n from dual",
    "oracle local": "select cast(timestamp '2026-03-02 03:30:00 +01:00' as timestamp with local time zone) as ts, 1 as n from dual",
    "oracle date": "select to_date('2026-03-02 02:30', 'YYYY-MM-DD HH24:MI') as ts, 1 as n from dual",
}


@pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.db(n.split()[0])) if n.split()[0] in SERVERS else n for n in ZONED])
def test_a_column_with_a_zone(name):
    engine, report = connected(name.split()[0]), report_in(NY, ZONED[name])
    assert counted(engine, report, [q.Group("ts", Grain.DAY)]) == {datetime(2026, 3, 1): 1}
    assert counted(engine, report, [q.Group("ts", Grain.HOUR)]) == {datetime(2026, 3, 2, 2): 1}
    day = [q.Filter("ts", "between", ("2026-03-01", "2026-03-01"))]
    assert counted(engine, report, [q.Group("ts", Grain.DAY)], day) == {datetime(2026, 3, 1): 1}


@pytest.mark.db("mariadb")
def test_mariadb_s_timestamp():
    """Kept in UTC by the server, read in the session's zone, UTC too."""
    from sqlalchemy import create_engine, text

    with create_engine(os.environ[URLS["mariadb"]]).connect() as con:
        con.execute(text("DROP TABLE IF EXISTS yb_zoned"))
        con.execute(text("CREATE TABLE yb_zoned (ts TIMESTAMP NULL, n INT)"))
        con.execute(text("SET time_zone = '+01:00'"))
        con.execute(text("INSERT INTO yb_zoned VALUES ('2026-03-02 03:30:00', 1)"))
        con.commit()
        try:
            report = report_in(NY, "select ts, n from yb_zoned")
            assert counted(connected("mariadb"), report, [q.Group("ts", Grain.DAY)]) == {datetime(2026, 3, 1): 1}
        finally:
            con.execute(text("DROP TABLE yb_zoned"))


@pytest.mark.parametrize("name", sorted(DIALECTS))
def test_a_database_not_tried_refuses(name):
    dialect, report = DIALECTS[name], report_in(NY, "select 1")

    def ask(grain, of=report):
        return q.aggregate(of, dialect, {}, rows=[q.Group("ts", grain)], measures=[COUNT])

    assert dialect.zones == (name in ("duckdb", "sqlite", "postgresql", "oracle", "mariadb", "mysql"))
    ask(Grain.HOUR)  # New York is whole hours away: an hour is the same in both
    ask(Grain.DAY, report_in(NY, "select 1", local_time=True))
    if dialect.zones:
        ask(Grain.DAY)
        return
    with pytest.raises(q.NotAllowed, match="time_zone"):
        ask(Grain.DAY)
    with pytest.raises(q.NotAllowed, match="Kolkata"):
        ask(Grain.HOUR, report_in("Asia/Kolkata", "select 1"))


# --- columns that hold the board's time already -----------------------------------------------------------------------


def where(report: Report, filters=(), **params) -> list:
    """The values a filter binds, in order."""
    binds = q.count(report, DIALECTS["duckdb"], params, filters).binds
    return [v for k, v in binds.items() if k.startswith("yb_")]


def test_a_column_on_local_time_is_read_as_it_is():
    """Half past nine in the evening of 1 March, as the server's clock wrote it: the CASE would make it an afternoon."""
    sql = "select timestamp '2026-03-01 02:30:00' as ts, 1 as n"
    engine = connected("duckdb")
    assert counted(engine, report_in(NY, sql), [q.Group("ts", Grain.DAY)]) == {datetime(2026, 2, 28): 1}
    mine = report_in(NY, sql, local_time=True)
    assert counted(engine, mine, [q.Group("ts", Grain.DAY)]) == {datetime(2026, 3, 1): 1}
    assert counted(engine, mine, [q.Group("ts", Grain.HOUR)]) == {datetime(2026, 3, 1, 2): 1}
    for grain in (Grain.DAY, Grain.HOUR):
        assert "CASE" not in q.aggregate(mine, DIALECTS["duckdb"], {}, rows=[q.Group("ts", grain)]).sql
    assert where(mine, [q.Filter("ts", "between", ("2026-03-01", "2026-03-01"))]) == [datetime(2026, 3, 1), datetime(2026, 3, 2)]


def test_local_time_needs_a_timestamp_and_does_nothing_without_a_zone():
    for kind, more in (("fields", {}), ("parameters", {"fields": [{"name": "x"}], "sql": "select :d"})):
        with pytest.raises(ValueError, match="local_time"):
            Report.model_validate({"id": "r", "title": "R", "sql": "s", kind: [{"name": "d", "type": "date", "local_time": True}], **more})
    plain, local = (report_in(None, "select 1", local_time=x) for x in (False, True))
    for grain in Grain:
        a, b = (q.aggregate(r, DIALECTS["duckdb"], {}, [q.Filter("ts", "between", ("2026-03-01", None))], rows=[q.Group("ts", grain)])
                for r in (plain, local))
        assert (a.sql, a.binds) == (b.sql, b.binds)


# --- now, today, filters ----------------------------------------------------------------------------------------------


@pytest.fixture
def evening(monkeypatch):
    """1 March 2026, 21:30 in New York: 2 March, 02:30, in UTC."""
    class Any(type):  # every datetime is still one
        def __instancecheck__(cls, value):
            return isinstance(value, datetime)

    class Clock(datetime, metaclass=Any):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 3, 2, 2, 30, 40, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(times, "datetime", Clock)


def test_today_and_now(evening, monkeypatch):
    assert (times.today(), times.today(NY), times.today("Asia/Tokyo")) == (date(2026, 3, 2), date(2026, 3, 1), date(2026, 3, 2))
    assert times.now(NY) == times.now() == datetime(2026, 3, 2, 2, 30)
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-07-01")
    assert (times.today(NY), times.now(NY)) == (date(2026, 7, 1), datetime(2026, 7, 2, 3, 59))


def test_a_period_ending_now(evening):
    utc, local = report_in(NY, "s"), report_in(NY, "s", local_time=True)
    week = [q.Filter("ts", "period", ("last_7_days",))]
    assert where(utc, week) == [datetime(2026, 2, 23, 2, 30), datetime(2026, 3, 2, 2, 30)]
    assert where(local, week) == [datetime(2026, 2, 22, 21, 30), datetime(2026, 3, 1, 21, 30)]
    hour = [q.Filter("ts", "period", ("last_hour",))]
    assert where(utc, hour) == [datetime(2026, 3, 2, 1, 30), datetime(2026, 3, 2, 2, 30)]
    assert where(local, hour) == [datetime(2026, 3, 1, 20, 30), datetime(2026, 3, 1, 21, 30)]
    days = Report.model_validate({"id": "r", "title": "R", "sql": "s", "time_zone": NY, "fields": [
        {"name": "d", "type": "date", "filterable": True}]})
    assert where(days, [q.Filter("d", "period", ("last_7_days",))]) == [date(2026, 2, 22), date(2026, 3, 1)]


def test_seven_days_across_a_change_start_at_the_same_time_of_the_clock():
    lo, hi = times.period_bounds("last_7_days", False, datetime(2026, 3, 10, 14), NY)  # 10 in the morning, in summer
    assert (clock(lo, NY), hi) == (datetime(2026, 3, 3, 10), datetime(2026, 3, 10, 14))


def test_the_last_hour_of_a_local_column_when_the_hour_comes_twice():
    """At the second 01:10, the clock of an hour ago also said 01:10: an hour of its own time, never an empty period."""
    assert times.period_bounds("last_hour", False, datetime(2026, 11, 1, 6, 10), NY, local=True) == (
        datetime(2026, 11, 1, 0, 10), datetime(2026, 11, 1, 1, 10))


@pytest.mark.parametrize(("f", "bounds"), [
    (("between", ("2026-03-08", "2026-03-08")), ["2026-03-08T05:00", "2026-03-09T04:00"]),  # 23 hours
    (("between", ("2026-11-01", "2026-11-01")), ["2026-11-01T04:00", "2026-11-02T05:00"]),  # 25
    (("between", ("2026-03-08", None)), ["2026-03-08T05:00"]), (("between", (None, "2026-03-08")), ["2026-03-09T04:00"]),
    (("in", ("2026-03-08",)), ["2026-03-08T05:00"]),
    (("between", ("2026-03-08T05:30:00Z", "2026-03-08T06:30:00Z")), ["2026-03-08T05:30", "2026-03-08T06:30"]),
])
def test_a_filter_s_instants(f, bounds):
    assert where(report_in(NY, "s"), [q.Filter("ts", *f)]) == [datetime.fromisoformat(b) for b in bounds]


def test_a_date_never_moves():
    report = Report.model_validate({"id": "r", "title": "R", "sql": "s", "time_zone": NY, "fields": [
        {"name": "d", "type": "date", "filterable": True, "groupable": True, "grains": "all"}]})
    s = q.aggregate(report, DIALECTS["duckdb"], {}, [q.Filter("d", "between", ("2026-03-08", "2026-03-08"))], rows=[q.Group("d", Grain.DAY)])
    assert "CASE" not in s.sql and list(s.binds.values()) == [date(2026, 3, 8), date(2026, 3, 8)]


def test_a_click_cut_to_the_period_shown(evening):
    report = report_in(NY, "s")
    field, week = report.field_map["ts"], q.Filter("ts", "period", ("last_7_days",))
    first = q.within_period(field, q.pick_filter(field, datetime(2026, 2, 22), Grain.DAY), [week])
    assert first.values == (datetime(2026, 2, 23, 2, 30), datetime(2026, 2, 23, 4, 59, 59, 999999))
    whole = q.within_period(field, q.pick_filter(field, datetime(2026, 2, 24), Grain.DAY), [week])
    assert whole.values == (date(2026, 2, 24), date(2026, 2, 24))


# --- parameters -------------------------------------------------------------------------------------------------------


def with_range(kind: str, field: str | None = "ts", local=(), rules=(), **ts) -> Report:
    sql = "s" if field else "select * from t where ts >= :a and ts < :b"
    params = [{"name": n, "type": kind, **({"local_time": True} if n in local else {})} for n in "ab"]
    return Report.model_validate({"id": "r", "title": "R", "sql": sql, "time_zone": NY, "parameters": params, "rules": rules,
                                  "ranges": [{"start": "a", "end": "b", **({"field": field} if field else {})}], "fields": [{**FIELDS[0], **ts}, FIELDS[1]]})


def test_a_day_given_to_a_parameter():
    given = {"a": "2026-03-08", "b": "2026-03-09"}
    midnights = {"a": datetime(2026, 3, 8, 5), "b": datetime(2026, 3, 9, 4)}
    assert q.coerce_parameters(with_range("timestamp"), given) == midnights
    assert q.coerce_parameters(with_range("timestamp"), midnights) == midnights  # typed once
    assert q.coerce_parameters(with_range("timestamp", local="ab"), given) == {"a": datetime(2026, 3, 8), "b": datetime(2026, 3, 9)}
    assert q.coerce_parameters(with_range("date"), given) == {"a": date(2026, 3, 8), "b": date(2026, 3, 9)}


def test_a_range_applied_to_a_field_is_written_as_the_field_is():
    noon = {"a": "2026-03-08T16:00:00Z", "b": "2026-03-08T17:00:00Z"}
    instants_, local = [datetime(2026, 3, 8, 16), datetime(2026, 3, 8, 17)], [datetime(2026, 3, 8, 12), datetime(2026, 3, 8, 13)]
    assert where(with_range("timestamp"), **noon) == instants_
    assert where(with_range("timestamp", local_time=True), **noon) == local
    there = {"a": local[0], "b": local[1]}
    assert where(with_range("timestamp", local="ab"), **there) == instants_
    assert where(with_range("timestamp", local="ab", local_time=True), **there) == local
    days = {"a": "2026-03-08", "b": "2026-03-08"}
    assert where(with_range("date"), **days) == [datetime(2026, 3, 8, 5), datetime(2026, 3, 9, 4)]
    assert where(with_range("date", local_time=True), **days) == [datetime(2026, 3, 8), datetime(2026, 3, 9)]


def test_the_rules_count_the_days_of_the_board():
    rules = [{"param": "a", "other": "b", "rule": "max_days", "value": 7}, {"param": "a", "rule": "min", "value": "2026-10-30"}]
    report = with_range("timestamp", rules=rules)
    q.coerce_parameters(report, {"a": "2026-10-30", "b": "2026-11-06"})  # 169 hours
    with pytest.raises(q.InvalidParameters, match="7 day"):
        q.coerce_parameters(report, {"a": "2026-10-30", "b": "2026-11-07"})
    with pytest.raises(q.InvalidParameters, match="at least"):
        q.coerce_parameters(report, {"a": "2026-10-29", "b": "2026-11-01"})
    east = Report.model_validate({**report.model_dump(mode="json"), "time_zone": PARIS})
    q.coerce_parameters(east, {"a": "2026-10-30", "b": "2026-11-06"})  # its midnight is the 29th in UTC


def test_the_period_a_range_opens_on(evening):
    rg = with_range("timestamp").ranges[0]
    assert settings.period_ends(with_range("timestamp"), rg, "last_day") == (datetime(2026, 3, 1, 2, 30), datetime(2026, 3, 2, 2, 30))
    assert settings.period_ends(with_range("timestamp", local="ab"), rg, "last_day") == (datetime(2026, 2, 28, 21, 30), datetime(2026, 3, 1, 21, 30))
    assert settings.period_ends(with_range("date"), rg, "last_day") == (date(2026, 2, 28), date(2026, 3, 1))
    assert settings.default_range(with_range("date"), with_range("date").parameters[0])[1] == date(2026, 3, 1)


# --- what is made of the periods --------------------------------------------------------------------------------------


def test_the_gaps_of_a_chart(evening):
    report = report_in(NY, "s")
    day = [q.Filter("ts", "between", ("2026-02-26", "2026-03-05"))]
    df = pd.DataFrame({"ts": pd.to_datetime(["2026-02-27"], utc=True), COUNT.alias: [2]})
    full = charts.fill(df, ChartType.COLUMN, report, "ts", [COUNT], x_grain=Grain.DAY, span=q.timeframe(report, "ts", {}, day))
    assert [str(v.date()) for v in full["ts"]] == ["2026-02-26", "2026-02-27", "2026-02-28", "2026-03-01"]  # not the 2nd, UTC's today
    one = [q.Filter("ts", "between", ("2025-11-02", "2025-11-02"))]  # 25 hours
    df = pd.DataFrame({"ts": pd.to_datetime(["2025-11-02T05:00Z"], utc=True), COUNT.alias: [2]})
    full = charts.fill(df, ChartType.COLUMN, report, "ts", [COUNT], x_grain=Grain.HOUR, span=q.timeframe(report, "ts", {}, one))
    assert len(full) == 25 and full["ts"].iloc[0] == pd.Timestamp("2025-11-02T04:00Z")


def test_the_periods_that_are_whole(evening):
    report = report_in(NY, "s")
    days = pd.Series(pd.to_datetime(["2026-02-27", "2026-02-28", "2026-03-01"], utc=True))
    assert q.complete_periods(days, report, "ts", Grain.DAY, {}).tolist() == [True, True, False]  # today, in New York
    since = [q.Filter("ts", "between", ("2026-02-28", None))]
    assert q.complete_periods(days, report, "ts", Grain.DAY, {}, since).tolist() == [False, True, False]
    spans = pd.DataFrame({"yb_start": pd.to_datetime(["2026-03-07", "2026-03-08", "2026-03-09"]),  # full days, one of 23 hours
                          "yb_lo": pd.to_datetime(["2026-03-07T05:00", "2026-03-08T05:00", "2026-03-09T04:00"]),
                          "yb_hi": pd.to_datetime(["2026-03-08T04:59", "2026-03-09T03:59", "2026-03-10T03:59"])})
    assert q._cut_by_data(spans, Grain.DAY, NY) == set()


def test_the_grain_follows_the_days_of_the_zone():
    report = report_in(NY, "s")
    assert q.default_grain(report, "ts", {}, [q.Filter("ts", "between", ("2026-03-08", "2026-03-08"))]) is Grain.HOUR


def test_the_period_before_of_a_card():
    """The week of the change, 167 hours, against the week before, 168: whole days in both."""
    report = report_in(NY, "s")
    week = [q.Filter("ts", "between", ("2026-03-08", "2026-03-14"))]
    before = kpi.before(report, {}, week, datetime(2026, 5, 1))
    assert kpi.span_text(before.now) == "2026-03-08 to 2026-03-14" and kpi.span_text(before.was) == "2026-03-01 to 2026-03-07"
    assert where(report, before.filters) == [datetime(2026, 3, 1, 5), datetime(2026, 3, 8, 5)]
    ranged = with_range("timestamp")
    given = {"a": times.day_start(date(2026, 3, 8), NY), "b": times.day_start(date(2026, 3, 15), NY) - timedelta(microseconds=1)}
    before = kpi.before(ranged, given, [], datetime(2026, 5, 1))
    assert before.params == {"a": datetime(2026, 3, 1, 5), "b": datetime(2026, 3, 8, 5) - timedelta(microseconds=1)}


def test_an_alert_s_periods(evening):
    assert [w.text() for w in alerts.windows("yesterday", 0, NY)] == ["2026-02-28", "2026-02-27"]
    assert [w.text() for w in alerts.windows("yesterday")] == ["2026-03-01", "2026-02-28"]
    alert = {"name": "a", "period": "yesterday", "date": "ts", "notify": ["x"], "when": {"above": 2}}
    for more, bounds in (({}, [datetime(2026, 2, 28, 5), datetime(2026, 3, 1, 5)]),
                         ({"local_time": True}, [datetime(2026, 2, 28), datetime(2026, 3, 1)])):
        report = Report.model_validate({**report_in(NY, "s", **more).model_dump(mode="json", exclude_unset=True), "alerts": [alert]})
        scope = alerts.scope(report, report.alerts[0], alerts.windows("yesterday", 0, NY)[0])
        assert where(report, scope.filters) == bounds
    ranged = with_range("timestamp")
    ranged = Report.model_validate({**ranged.model_dump(mode="json", exclude_unset=True), "alerts": [{**alert, "date": "ts"}]})
    assert alerts.scope(ranged, ranged.alerts[0], alerts.windows("yesterday", 0, NY)[0]).params == {
        "a": datetime(2026, 2, 28, 5), "b": datetime(2026, 3, 1, 5) - timedelta(microseconds=1)}


def test_a_link_to_a_report_on_the_other_clock():
    target = Report.model_validate({**with_range("timestamp", None).model_dump(mode="json", exclude_unset=True), "id": "t", "title": "T"})
    there = Report.model_validate({**report_in(NY, "s", local_time=True).model_dump(mode="json", exclude_unset=True), "id": "u", "title": "U"})
    at = pd.Timestamp("2026-03-08T05:00Z")  # midnight in New York

    def address(to, link):
        source = Report.model_validate({"id": "r", "title": "R", "sql": "s", "time_zone": NY, "fields": [
            {**FIELDS[0], "link": {"report": to.id, **link}}]})
        return links.href(source, source.fields[0].link, to, {"ts": at})

    assert "2026-03-08T00%3A00%3A00Z" in address(there, {"filters": {"ts": "ts"}})
    days = address(target, {"parameters": {"a": "ts", "b": "ts"}})
    assert days and "2026-03-08" in days and "05%3A00" not in days  # the box shows a day


# --- the commands -----------------------------------------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "datasources.yml").write_text("default: 'duckdb:///:memory:'\nother: 'sqlite://'\n")
    (tmp_path / "board.yml").write_text(f"time_zone: {NY}\n")
    return tmp_path


def write(folder, sql, name="r", **more):
    (folder / f"{name}.yml").write_text(yaml.safe_dump({"id": name, "title": name, "sql": sql, "fields": FIELDS, "view": {
        "rows": ["ts"], "grains": {"ts": "day"}}, **more}))


NIGHT = "select timestamp '2026-03-02 02:30' as ts, 1 as n"


@pytest.mark.parametrize("zone", [NY, PARIS])
def test_the_days_that_stand_for_no_end_are_not_an_error(zone):
    report = report_in(zone, "select 1")
    for a, b in (("2026-01-01", "9999-12-30"), ("0001-01-01", "2026-01-01")):
        assert len(q.count(report, DIALECTS["duckdb"], {}, [q.Filter("ts", "between", (a, b))]).binds) == 2
    for at in (datetime(1, 1, 1), datetime(9999, 12, 31, 23, 59, 59)):
        assert times.wall(at, zone) == times.utc(at, zone) == at


def test_every_way_to_load_a_report_has_the_zone(folder):
    write(folder, NIGHT)
    report = load_reports(folder)[0]["r"]
    assert (report.time_zone, report.field_map["ts"].zone) == (NY, NY)
    again = Report.model_validate_json(report.model_dump_json())  # as the board's caches hand it over
    assert again == report and again.field_map["ts"].zone == NY
    (folder / "r.yml").write_text("time_zone: Europe/Paris\n" + (folder / "r.yml").read_text())  # a report has no say
    assert load_reports(folder)[0]["r"].time_zone == NY


def test_joined_sources_count_the_board_s_days(folder):
    write(folder, "select a.ts, a.n from a cross join b", datasource=None, sources={
        "a": {"datasource": "default", "sql": NIGHT}, "b": {"datasource": "other", "sql": "select 1 as one"}})
    ws = Workspace.open(folder)
    report = ws.reports["r"]
    assert counted(engine_at(q.place(report, ws.url(report), {})), report, [q.Group("ts", Grain.DAY)]) == {datetime(2026, 3, 1): 1}


def test_validate_says_the_zone_and_names_a_date_compared_with_a_timestamp(folder, capsys):
    write(folder, f"select * from ({NIGHT}) where ts >= :since", parameters=[{"name": "since", "type": "date"}])
    assert main(["validate", str(folder)]) == 0
    said = "".join(capsys.readouterr())
    assert f"days are counted in {NY}" in said and "parameter since" in said and "type: timestamp" in said
    write(folder, f"select * from ({NIGHT}) where ts >= :since", parameters=[{"name": "since", "type": "timestamp"}])
    assert main(["validate", str(folder)]) == 0 and "parameter since" not in "".join(capsys.readouterr())
    write(folder, f"select * from ({NIGHT}) where ts >= :since", parameters=[{"name": "since", "type": "timestamp"}],
          fields=[{**FIELDS[0], "local_time": True}, FIELDS[1]])
    assert main(["validate", str(folder)]) == 0 and "local_time: true" in "".join(capsys.readouterr())


def test_validate_refuses_a_database_that_was_not_tried(folder, capsys):
    (folder / "datasources.yml").write_text("default: 'snowflake://u:p@a/d'\n")
    write(folder, "select 1")
    assert main(["validate", str(folder)]) == 1 and "time_zone" in "".join(capsys.readouterr())


CREATED = {"duckdb": ("select timestamp '2026-03-02 02:30' as ts, 1 as n", "select timestamptz '2026-03-02 02:30:00+00' as ts, 1 as n"),
           "postgres": ("select timestamp '2026-03-02 02:30' as ts, 1 as n", "select timestamptz '2026-03-02 02:30:00+00' as ts, 1 as n"),
           "mariadb": ("select cast('2026-03-02 02:30' as datetime) as ts, 1 as n", "select from_unixtime(1772418600) as ts, 1 as n"),
           "oracle": ("select timestamp '2026-03-02 02:30:00' as ts, 1 as n from dual",
                      "select timestamp '2026-03-02 02:30:00 +00:00' as ts, 1 as n from dual")}


@pytest.mark.parametrize("name", [n if n not in SERVERS else pytest.param(n, marks=pytest.mark.db(n)) for n in CREATED])
def test_check_asks_what_time_a_column_holds(folder, capsys, name):
    url = os.environ[URLS[name]] if name in SERVERS else URLS[name]
    (folder / "datasources.yml").write_text(yaml.safe_dump({"default": url}))
    naive, zoned = CREATED[name]

    def said(sql, **field):
        write(folder, sql, fields=[{**FIELDS[0], **field}, FIELDS[1]])
        assert main(["check", str(folder)]) == 0
        return "".join(capsys.readouterr())

    assert "'ts': its column has no time zone" in said(naive)
    assert "time zone" not in said(naive, local_time=True) and "time zone" not in said(naive, local_time=False)
    if name != "mariadb":  # its functions return a DATETIME; a TIMESTAMP is a table's column
        assert "time zone" not in said(zoned)
        assert "read hours off" in said(zoned, local_time=True)
    (folder / "board.yml").unlink()
    assert "time zone" not in said(naive)


def test_the_sql_command(folder, capsys):
    write(folder, NIGHT)
    assert main(["sql", str(folder / "r.yml")]) == 0
    assert "WHEN ts >= TIMESTAMP '2037-" in capsys.readouterr().out


CUTS = [  # around the change of 8 March 2026: filters that start or end on that day, hold it, or stop short of it
    [("between", ("2026-03-08", "2026-03-08"))], [("between", ("2026-03-08", None))], [("between", (None, "2026-03-08"))],
    [("between", ("2026-03-07", "2026-03-07"))], [("between", ("2026-03-09", "2026-03-09"))],
    [("between", ("2026-03-08T06:50:00Z", "2026-03-08T07:10:00Z"))], [("in", ("2026-03-08T06:50:00Z", "2026-03-08T07:00:00Z"))],
    [("between", ("2026-03-07", "2026-03-07")), ("between", ("2026-03-09", "2026-03-09"))],
    [("between", ("2026-03-07", "2026-03-07")), ("is_null", ())], [("not_between", ("2026-03-08", "2026-03-08"))]]


@ON_EACH
@pytest.mark.parametrize("zone", [NY, "Australia/Lord_Howe"])
@pytest.mark.parametrize("i", range(len(CUTS)))
def test_a_filter_s_own_changes_are_enough(name, zone, i):
    """The SQL holds only the clock changes its filter may meet: the same totals as Python, and as the whole list."""
    move = datetime.fromisoformat(CHANGES[zone][0]) - datetime(2026, 3, 8)

    def moved(v):
        if v is None or len(v) == 10:
            return v and str((datetime.fromisoformat(v) + move).date())
        return times.iso(datetime.fromisoformat(v[:-1]) + move)

    filters = [q.Filter("ts", op, tuple(moved(v) for v in values)) for op, values in CUTS[i]]
    found = instants(zone)[:6 * 76]
    engine = connected(name)
    report = report_in(zone, table(name, found))
    kept = counted(engine, report, [q.Group("ts", Grain.MINUTE)], filters)  # what the filter keeps, whatever the zone
    assert kept
    for grain in (Grain.HOUR, Grain.DAY, Grain.MONTH):
        expected = Counter()
        for at, n in kept.items():
            expected[period(at, zone, grain)] += n
        assert counted(engine, report, [q.Group("ts", grain)], filters) == expected


def test_a_filter_makes_the_sql_short(evening):
    report = report_in(PARIS, "s")

    def text(*filters, of=report, **params):
        return q.aggregate(of, DIALECTS["oracle"], params, [q.Filter("ts", *f) for f in filters], rows=[q.Group("ts", Grain.DAY)]).sql

    assert len(text()) > 30_000
    week = text(("period", ("last_7_days",)))
    assert "CASE" not in week and "NUMTODSINTERVAL(3600, 'SECOND')" in week  # winter alone
    assert text(("between", ("2026-03-01", "2026-04-30"))).count("WHEN") == 3  # one change, written three times
    assert text(("between", ("2025-01-01", "2025-12-31"))).count("WHEN") == 6
    assert text(("not_between", ("2025-01-01", "2025-12-31"))) .count("WHEN") > 300  # it says nothing of what is kept
    assert text(("between", ("2026-02-01", "2026-02-28")), ("between", ("2026-05-01", "2026-05-02"))).count("WHEN") == 3
    ranged = with_range("date")
    assert "CASE" not in text(of=ranged, a="2026-02-01", b="2026-02-10") and "CASE" in text(of=ranged)
    in_sql = with_range("timestamp", None)  # its range is on a column of the SQL: nothing says that it is `ts`
    assert text(of=in_sql, a="2026-02-01", b="2026-02-10").count("WHEN") > 300


@pytest.mark.parametrize("zone", CHANGES)
def test_the_shifts_between_two_instants(zone):
    whole = times.shifts(zone, "day")

    def at(found, t):
        return next((s for start, s in found if t >= start), found[-1][1]) if found else 0

    edges = [c for c, _ in times.changes(zone)[:4]] + [datetime(2026, 1, 1), datetime(2050, 1, 1), datetime(1960, 1, 1)]
    for lo in edges:
        for hi in (e for e in edges if e >= lo):
            cut = times.shifts(zone, "day", lo, hi)
            for t in (lo, lo + timedelta(seconds=1), lo + (hi - lo) / 2, hi - timedelta(seconds=1), hi):
                if lo <= t <= hi:
                    assert at(cut, t) == at(whole, t), (lo, hi, t)


# --- what is shown ----------------------------------------------------------------------------------------------------


AUTUMN = pd.Series(pd.to_datetime(["2026-10-24T23:00Z", "2026-10-25T00:00Z", "2026-10-25T01:00Z", "2026-10-25T02:00Z", None], utc=True))


def test_the_name_of_an_hour():
    """The second 02:00 has its offset, and sorts between the first and 03:00."""
    said = times.period_label(AUTUMN, Grain.HOUR, 0, PARIS).tolist()
    assert said == ["2026-10-25 01:00", "2026-10-25 02:00", "2026-10-25 02:00 +01:00", "2026-10-25 03:00", "(empty)"]
    assert sorted(said[:4]) == said[:4]
    west = pd.Series(pd.to_datetime(["2026-11-01T05:30Z", "2026-11-01T06:30Z"], utc=True))
    assert times.period_label(west, "minute", 0, NY).tolist() == ["2026-11-01 01:30", "2026-11-01 01:30 -05:00"]
    assert times.period_label(west, "hour", 0, None).tolist() == ["2026-11-01 05:00", "2026-11-01 06:00"]
    assert times.period_label(west, "day", 0, NY).tolist() == ["2026-11-01", "2026-11-01"]  # named by the query already


@pytest.mark.parametrize("zone", CHANGES)
def test_two_instants_never_share_a_name(zone):
    found = pd.Series(pd.to_datetime(instants(zone), utc=True))
    said = times.period_label(found, "minute", 0, zone)
    assert said.is_unique
    assert [s[:16] for s in said] == [f"{clock(at, zone):%Y-%m-%d %H:%M}" for at in instants(zone)]


def test_the_words_of_a_zone(evening, monkeypatch):
    assert (times.place(None), times.place(NY), times.place("America/Argentina/Buenos_Aires")) == ("UTC", "New York", "Buenos Aires")
    at = datetime(2026, 3, 2, 2, 30, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(times.time, "time", lambda: at + 60)
    assert (times.as_of(at), times.as_of(at, NY)) == ("as of 02:30 UTC", "as of 21:30 New York")
    assert times.as_of(at - 86400, NY) == "as of 2026-02-28 21:30 New York"


@pytest.mark.parametrize("zone", [NY, PARIS, "Asia/Kolkata", "Australia/Lord_Howe"])
@pytest.mark.parametrize(("hours", "grain"), [(1, Grain.MINUTE), (30, Grain.HOUR), (24 * 20, Grain.HOUR), (24 * 300, Grain.HOUR), (24 * 900, None), (0, None)])
def test_the_labels_of_a_time_axis_are_round_times_of_the_clock(zone, hours, grain):
    values = pd.Series(pd.date_range("2026-02-20T03:07Z", periods=max(2, hours * 60 // 30), end=pd.Timestamp("2026-02-20T03:07Z") + pd.Timedelta(hours=hours)))
    ticks = charts.clock_ticks(values, zone, grain)
    assert 1 <= len(ticks) <= charts.MAX_TICKS and ticks == sorted(ticks)
    if values.nunique() > charts.MAX_TICKS:
        assert len(ticks) >= 3 and all(clock(t, zone).minute % 5 == 0 for t in ticks)
    said = charts.clock_text(ticks, zone)
    assert len(set(said)) == len(said)
    if hours > 24 * 100:
        assert all(len(s) == 10 for s in said)  # days, not hours


@pytest.mark.parametrize("engine", ["vega", "plotly"])
def test_a_click_on_an_hour_returns_that_hour(engine):
    report = report_in(PARIS, "s")
    df = pd.DataFrame({"ts": AUTUMN[:4], COUNT.alias: [1, 2, 3, 4]})
    name = "2026-10-25 02:00 +01:00"
    if engine == "plotly":
        figure = pytest.importorskip("yamlboard.charts_plotly").build(df, ChartType.COLUMN, report, "ts", COUNT, x_grain=Grain.HOUR)
        assert list(figure.data[0].x) == times.period_label(df["ts"], "hour", 0, PARIS).tolist()
        name = figure.data[0].customdata[2][0]
    else:
        assert name in charts.build(df, ChartType.COLUMN, report, "ts", COUNT, x_grain=Grain.HOUR).to_json()
    got = charts.picked(df, report, {"click": [{"ts": name}]}, "ts", x_grain=Grain.HOUR)
    assert got == [("ts", AUTUMN[2], Grain.HOUR)]
    assert q.pick_filter(report.field_map["ts"], got[0][1], Grain.HOUR).values[0] == datetime(2026, 10, 25, 1)


def test_the_table_of_a_chart_and_its_pivot_name_the_hours():
    from yamlboard import chart_table, report_view

    report = report_in(PARIS, "s")
    df = pd.DataFrame({"ts": AUTUMN[:4], COUNT.alias: [1, 2, 3, 4]})
    hours = times.period_label(AUTUMN[:4], "hour", 0, PARIS).tolist()
    assert chart_table.numbers(df, report, [q.Group("ts", Grain.HOUR)], [COUNT]).iloc[:, 0].tolist() == hours
    assert report_view.by_clock(df, report.field_map, {"ts": Grain.HOUR})["ts"].tolist() == hours
    assert report_view.by_clock(df, report.field_map, {"ts": Grain.DAY}) is df


# --- files ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("grain", "local", "csv", "cell"), [
    (None, False, "2026-03-02T02:30:00Z", "2026-03-01T21:30"), (Grain.HOUR, False, "2026-03-02T02:30:00Z", "2026-03-01T21:30"),
    (Grain.DAY, False, "2026-03-02", "2026-03-02T02:30"), (None, True, "2026-03-02T02:30:00", "2026-03-02T02:30"),
    (Grain.MONTH, True, "2026-03-02", "2026-03-02T02:30")])
def test_a_file_of_a_board_with_a_zone(grain, local, csv, cell):
    df = pd.DataFrame({"ts": pd.to_datetime(["2026-03-02T02:30Z", None], utc=True), "n": [1, 2]})
    field = report_in(NY, "s", local_time=local).field_map["ts"]
    columns = {"ts": (field, grain)}
    assert export.render(df, "CSV", columns=columns, zone=NY) == f"ts,n\n{csv},1\n,2\n"
    assert json.loads(export.render(df, "JSON", columns=columns, zone=NY)) == [{"ts": csv, "n": 1}, {"ts": None, "n": 2}]
    sheet = pd.read_excel(io.BytesIO(export.render(df, "XLSX", columns=columns, zone=NY)))
    assert list(sheet) == ["ts (New York)", "n"] and sheet.iloc[0, 0] == pd.Timestamp(cell)
    for fmt in ("CSV", "JSON"):  # without a zone, the file it was
        assert export.render(df, fmt, columns=columns) == export.render(df, fmt)
    assert list(pd.read_excel(io.BytesIO(export.render(df, "XLSX", columns=columns)))) == ["ts", "n"]


def test_a_date_s_file():
    field = Report.model_validate({"id": "r", "title": "R", "sql": "s", "time_zone": NY, "fields": [
        {"name": "d", "type": "date", "groupable": True, "grains": "all"}]}).field_map["d"]
    df = pd.DataFrame({"d": pd.to_datetime(["2026-03-01"], utc=True)})  # as a period of a date comes
    assert export.render(df, "CSV", columns={"d": (field, Grain.MONTH)}, zone=NY) == "d\n2026-03-01\n"
    assert list(pd.read_excel(io.BytesIO(export.render(df, "XLSX", columns={"d": (field, Grain.MONTH)}, zone=NY)))) == ["d"]


@pytest.mark.parametrize(("view", "text"), [("aggregate", "2026-03-01"), ("detail", "2026-03-02T02:30:00Z")])
def test_the_export_command(folder, view, text):
    write(folder, NIGHT)
    out = folder / "x.csv"
    assert main(["export", "r", "--reports", str(folder), "--view", view, "--format", "csv", "-o", str(out), "--log-dir", str(folder / "logs")]) == 0
    assert out.read_text().splitlines()[1].split(",")[0] == text


# --- the other places -------------------------------------------------------------------------------------------------


def test_a_gantt_chart_is_on_the_clock_of_the_board():
    report = Report.model_validate({"id": "r", "title": "R", "sql": "s", "time_zone": NY, "gantt": {
        "label": "what", "start": "a", "end": "b"}, "fields": [{"name": "what"}, {"name": "a", "type": "timestamp"}, {"name": "b", "type": "timestamp"}]})
    df = pd.DataFrame({"yb_label": ["x", "y"], "yb_start": pd.to_datetime(["2026-03-08T06:00Z", "2026-03-08T12:00Z"], utc=True),
                       "yb_end": pd.to_datetime(["2026-03-08T08:00Z", None], utc=True)})
    bars = gantt.bars(df, report, datetime(2026, 3, 8, 16))
    assert bars.rows["from"].tolist() == ["2026-03-08 01:00", "2026-03-08 08:00"]
    assert (bars.rows["to"][0], bars.rows["lasts"][0]) == ("2026-03-08 04:00", "2 h")  # the clock jumped an hour
    assert bars.now == pd.Timestamp("2026-03-08T12:00Z") and "12:00 New York" in gantt.caption(bars, report)


def test_a_bar_in_the_hour_that_comes_twice():
    """From 02:50 to the second 02:10, twenty minutes: no end before its start. One that is wrong is still refused."""
    report = Report.model_validate({"id": "r", "title": "R", "sql": "s", "time_zone": PARIS, "gantt": {
        "label": "what", "start": "a", "end": "b"}, "fields": [{"name": "what"}, {"name": "a", "type": "timestamp"}, {"name": "b", "type": "timestamp"}]})
    df = pd.DataFrame({"yb_label": ["x", "wrong"], "yb_start": pd.to_datetime(["2026-10-25T00:50Z", "2026-10-25T05:00Z"], utc=True),
                       "yb_end": pd.to_datetime(["2026-10-25T01:10Z", "2026-10-25T04:00Z"], utc=True)})
    bars = gantt.bars(df, report, datetime(2026, 11, 1))
    assert bars.rows["lasts"].tolist() == ["20 min"] and bars.refused == 1
    assert (bars.rows["end"] >= bars.rows["start"]).all()


def test_the_texts_of_a_filter_and_of_an_alert(evening):
    report = report_in(NY, "s")
    f = q.Filter("ts", "between", (datetime(2026, 3, 2, 2), datetime(2026, 3, 2, 3)))
    assert dashboards.filter_text(f, report) == "ts: 2026-03-01 21:00 to 2026-03-01 22:00"
    assert alerts.windows("last_hour", 0, NY)[0].text() == "2026-03-01 20:00 to 21:00 New York"
    assert alerts.windows("last_hour")[0].text() == "2026-03-02 01:00 to 02:00 UTC"
    before = kpi.before(report, {}, [f], datetime(2026, 5, 1))
    assert kpi.span_text(before.now) == "2026-03-01 21:00 to 2026-03-01 22:00"


# --- the page ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def board(folder, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    return AppTest.from_file(str(APP), default_timeout=60)


@pytest.mark.parametrize(("local", "days"), [(False, ["2026-03-01", "2026-03-02"]), (True, ["2026-03-02"])])
def test_the_page_counts_the_board_s_days(board, folder, local, days):
    write(folder, f"{NIGHT} union all select timestamp '2026-03-02 12:00', 1", fields=[{**FIELDS[0], "local_time": local}, FIELDS[1]])
    board.session_state["advanced"] = True
    board.run()
    board.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
    assert not board.exception and not board.error
    assert [str(v)[:10] for v in board.dataframe[0].value.reset_index()["ts"]] == days


def test_a_wrong_zone_stops_the_page(board, folder):
    write(folder, NIGHT)
    (folder / "board.yml").write_text("time_zone: Paris")
    board.run()
    assert not board.exception and "time_zone" in board.error[0].value and not charts_of(board)


def test_the_page_shows_the_time_of_the_board(board, folder):
    write(folder, NIGHT, fields=[*FIELDS, {"name": "local", "type": "timestamp", "local_time": True}])
    (folder / "r.yml").write_text((folder / "r.yml").read_text().replace("1 as n", "1 as n, timestamp '2026-03-01 08:00' as local"))
    board.session_state["advanced"] = True
    board.run()
    board.segmented_control(key="r:mode:advanced").set_value(["Detail"]).run()
    assert not board.exception and not board.error
    row = detail_of(board).iloc[0]
    assert (row["ts"], row["local"]) == ("2026-03-01 21:30:00-05:00", "2026-03-01 08:00:00")
    assert any("as of" in c.value and "New York" in c.value for c in board.caption) and not any("UTC" in c.value for c in board.caption)


def test_a_board_whose_zone_changes_counts_there_at_once(board, folder):
    """The reports are kept for a minute, and the page reads the zone's name itself: a figure must not carry the name of another."""
    write(folder, NIGHT)
    board.session_state["advanced"] = True
    board.run()
    for zone, day in ((PARIS, "2026-03-02"), (NY, "2026-03-01")):
        (folder / "board.yml").write_text(f"time_zone: {zone}")
        board.run()
        board.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
        assert not board.exception and [str(v)[:10] for v in board.dataframe[0].value.reset_index()["ts"]] == [day]


@pytest.mark.parametrize(("zone", "grain", "heads"), [
    (NY, "day", ["2026-03-01", "2026-03-02"]), (NY, "week", ["2026-W09", "2026-W10"]), (NY, "hour", ["2026-03-01 21:00", "2026-03-02 07:00"]),
    (None, "day", ["2026-03-02 00:00:00+00:00"])])  # without board.yml, as before
def test_the_headings_of_a_pivot_split_by_time(board, folder, zone, grain, heads):
    (folder / "board.yml").write_text(f"time_zone: {zone}" if zone else "")
    write(folder, f"select *, 'a' as k from ({NIGHT} union all select timestamp '2026-03-02 12:00', 1) t",
          fields=[*FIELDS, {"name": "k", "groupable": True}],
          view={"rows": ["k"], "columns": ["ts"], "grains": {"ts": grain}, "measures": [{"field": "n", "aggregation": "sum"}]})
    board.session_state["advanced"] = True
    board.run()
    board.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
    assert not board.exception and not board.error
    assert [c for c in board.dataframe[0].value.columns if c != "k"] == heads


# --- the days that stand for no start and no end ----------------------------------------------------------------------


NO_END, NO_START = datetime(9999, 12, 31, 23, 59, 59), datetime(1, 1, 1)
PANDAS_3 = pytest.mark.skipif(int(pd.__version__.split(".")[0]) < 3, reason="pandas 2 (Python 3.10) has no such date: the page stops on it without a zone too")
ENDLESS = [NO_START, datetime(2026, 3, 2, 2, 30), datetime(9999, 12, 31), NO_END]


@ON_EACH
@pytest.mark.parametrize("first", [0, SUNDAY])
@pytest.mark.parametrize("zone", [PARIS, NY, "Asia/Kolkata", None])
def test_every_database_keeps_the_days_of_no_end(name, zone, first):
    """An hour later, 9999-12-31 23:59:59 is in no year of Python's, nor of some databases."""
    engine, report = connected(name), report_in(zone, table(name, ENDLESS), first)
    for grain in Grain:
        if name == "mariadb" and grain in (Grain.QUARTER, Grain.YEAR):
            continue  # the year 1 is 2001 there, as it always was
        expected = Counter(times.period_start(at, grain, first, zone) for at in ENDLESS)
        assert counted(engine, report, [q.Group("ts", grain)]) == expected, grain
    ends = {times.period_start(NO_END, g, first, zone) for g in (Grain.DAY, Grain.WEEK)}
    assert ends == {datetime(9999, 12, 31), datetime(9999, 12, 27 if first == 0 else 26)}
    assert times.period_start(NO_START, Grain.WEEK, first, zone) == NO_START


@PANDAS_3
@pytest.mark.parametrize("engine", ["vega", "plotly"])
@pytest.mark.parametrize("grain", [None, "hour", "day", "week", "month"])
@pytest.mark.parametrize(("zone", "region_", "at"), [(PARIS, "de-DE", NO_END), (NY, "en-US", NO_END), (PARIS, "de-DE", NO_START), (NY, "en-US", NO_START)])
def test_the_page_shows_the_days_of_no_end(board, folder, monkeypatch, zone, region_, at, grain, engine):
    if engine == "plotly":
        pytest.importorskip("plotly")
    monkeypatch.setenv("YAMLBOARD_CHARTS", engine)
    (folder / "board.yml").write_text(f"time_zone: {zone}\nregion: {region_}")
    write(folder, f"{NIGHT} union all select timestamp '{at}', 1 union all select null, 1", view={
        "rows": ["ts"], "grains": {"ts": grain} if grain else {}, "measures": [{"field": "n", "aggregation": "sum"}]})
    board.session_state["advanced"] = True
    board.run()
    board.segmented_control(key="r:mode:advanced").set_value(["Chart", "Pivot", "Detail"]).run()
    assert not board.exception and not board.error
    day = "31{0}12{0}9999" if at == NO_END else "01{0}01{0}0001"
    shown = day.format(".") if zone == PARIS else "12/31/9999" if at == NO_END else "01/01/0001"
    assert any(str(v).startswith(shown) for v in detail_of(board)["ts"])


@PANDAS_3
@pytest.mark.parametrize("grain", ["day", "week", "month", "quarter", "year"])
def test_the_page_hides_the_period_of_the_day_of_no_end(board, folder, grain):
    (folder / "board.yml").write_text(f"time_zone: {PARIS}")
    write(folder, "select timestamp '2025-03-02 12:00' as ts, 1 as n union all select timestamp '9999-12-31', 1", view={
        "rows": ["ts"], "grains": {"ts": grain}, "hide_partial": True, "measures": [{"field": "n", "aggregation": "sum"}]})
    board.run()
    assert not board.exception and not board.error
    assert any("1 partial hidden" in c.value for c in board.caption)


@pytest.mark.parametrize("fmt", ["CSV", "JSON", "XLSX"])
@pytest.mark.parametrize("zone", [PARIS, NY])
def test_a_file_holds_the_days_of_no_end(zone, fmt):
    report = report_in(zone, "s")
    df = pd.DataFrame({"ts": pd.Series([NO_END, datetime(2026, 3, 2, 2, 30), None], dtype="datetime64[us]")})
    out = export.render(df, fmt, columns={"ts": (report.field_map["ts"], None)}, zone=zone)
    if fmt == "XLSX":
        assert pd.read_excel(io.BytesIO(out), dtype=str).iloc[0, 0].startswith("9999-12-31 23:59:59")
    else:
        assert "9999-12-31T23:59:59Z" in out


# --- the names of a pivot's periods -----------------------------------------------------------------------------------


@pytest.mark.parametrize("zone", [None, NY])
@pytest.mark.parametrize("grain", Grain)
def test_an_empty_date_does_not_change_the_names_of_the_others(grain, zone):
    """A quarter was 2025.0-Q4.0."""
    dates = pd.Series([datetime(2025, 12, 1), datetime(2026, 3, 2)])
    assert times.period_label(pd.concat([dates, pd.Series([None])]), grain, 0, zone).tolist() == [
        *times.period_label(dates, grain, 0, zone), "(empty)"]


SPREAD = " union all ".join(f"select timestamp '{t}' as ts, 'a' as k, 1 as n" for t in (
    "2026-02-01 12:00", "2026-03-02 02:00", "2026-11-01 05:00", "2027-01-01 12:00"))


def pivot_of(board, folder, region_, grain, **view):
    zone = PARIS if region_ == "de-DE" else NY
    (folder / "board.yml").write_text(f"time_zone: {zone}\nregion: {region_}")
    write(folder, SPREAD, fields=[*FIELDS, {"name": "k", "groupable": True}], view={
        "grains": {"ts": grain}, "measures": [{"field": "n", "aggregation": "sum"}], **view})
    board.session_state["advanced"] = True
    board.run()
    board.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
    assert not board.exception and not board.error
    return board.dataframe[0]


@pytest.mark.parametrize("down", [False, True])
@pytest.mark.parametrize(("region_", "heads"), [
    ("de-DE", ["01.02.2026 13:00", "02.03.2026 03:00", "01.11.2026 06:00", "01.01.2027 13:00"]),
    ("en-US", ["02/01/2026 07:00", "03/01/2026 21:00", "11/01/2026 01:00", "01/01/2027 07:00"])])
def test_the_hours_of_a_pivot_are_in_order(board, folder, region_, heads, down):
    """They were sorted as they are written, day or month first."""
    table_ = pivot_of(board, folder, region_, "hour", rows=["ts"] if down else ["k"], columns=["k"] if down else ["ts"])
    if not down:
        assert [c for c in table_.value.columns if c != "k"] == heads
        return
    assert table_.value["ts"].tolist() == sorted(table_.value["ts"])  # what a click on the heading sorts
    texts = table_.proto.arrow_data.styler.display_values
    found = [texts.index(h.encode()) for h in heads]
    assert found == sorted(found)


@pytest.mark.parametrize(("grain", "heads"), [
    ("day", ["02/01/2026", "03/01/2026", "11/01/2026", "01/01/2027"]), ("month", ["02/2026", "03/2026", "11/2026", "01/2027"]),
    ("hour", ["02/01/2026 07:00", "03/01/2026 21:00", "11/01/2026 01:00", "01/01/2027 07:00"])])
def test_a_pivot_that_keeps_its_split_names_its_columns_too(board, folder, grain, heads):
    """They were midnights and hours of UTC. The download has the same columns, their days in ISO."""
    shown = pivot_of(board, folder, "en-US", grain, rows=["k"], columns=["ts"], chart="column-stacked", split_first=True,
                     measures=[{"field": "n", "aggregation": "sum"}, {"field": "*", "aggregation": "count"}]).value
    assert [c for c in shown.columns if str(c)[:1].isdigit()] == heads
    r = load_reports(folder)[0]["r"]
    df = pd.DataFrame({"k": "a", "ts": pd.to_datetime(["2026-03-02 02:00", "2026-02-01 12:00"], utc=True), TOTAL.alias: [1, 2]})
    file = charts.split_table(df, pd.DataFrame({"k": ["a"], COUNT.alias: [2]}), r, "k", "ts", [TOTAL, COUNT], Grain(grain))
    names = {"day": ["2026-02-01", "2026-03-02"], "month": ["2026-02", "2026-03"], "hour": ["2026-02-01 07:00", "2026-03-01 21:00"]}
    assert list(file.columns)[1:3] == names[grain]


@ON_EACH
@pytest.mark.parametrize("zone", [None, NY, PARIS])
def test_a_filter_up_to_the_last_day_there_is(name, zone):
    """9999-12-31 has no day after: it was an OverflowError."""
    engine = connected(name)
    report = report_in(zone, table(name, [datetime(2026, 3, 2, 12), datetime(9999, 12, 31), datetime(9999, 12, 31, 23, 59, 59)]))

    def rows(op, *values):
        s = q.count(report, dialect_of(engine), {}, [q.Filter("ts", op, values)], columns_map=columns_for(engine, report, {}))
        return int(run(engine, s).iloc[0, 0])

    assert rows("between", "2026-01-01", "9999-12-31") == rows("between", None, "9999-12-31") == 3
    assert rows("between", "9999-12-31", "9999-12-31") == 2 and rows("not_between", "2026-01-01", "9999-12-31") == 0
    q.aggregate(report, DIALECTS["duckdb"], {}, [q.Filter("ts", "between", ("0001-01-01", "9999-12-31"))], rows=[q.Group("ts", Grain.DAY)])
    assert kpi.before(report, {}, [q.Filter("ts", "between", ("2026-01-01", "9999-12-31"))], datetime(2026, 5, 1)) is None


EAST = [NO_START, datetime(1, 1, 2), datetime(1950, 6, 1), datetime(1969, 6, 1), datetime(2026, 3, 2, 12), datetime(9999, 12, 31)]


@ON_EACH
@pytest.mark.parametrize("zone", [None, NY, PARIS, "Asia/Kolkata"])
def test_a_filter_from_the_first_days_there_are(name, zone):
    """East of UTC, 0001-01-03 started in 1970, with no error."""
    engine = connected(name)
    report = report_in(zone, table(name, EAST))

    def rows(f):
        s = q.count(report, dialect_of(engine), {}, [f], columns_map=columns_for(engine, report, {}))
        return int(run(engine, s).iloc[0, 0])

    assert rows(q.Filter("ts", "between", (None, "0001-01-02"))) == 2 and rows(q.Filter("ts", "between", ("0001-01-03", None))) == 4
    bars = [times.period_start(at, Grain.DAY, 0, zone) for at in EAST]
    assert [rows(q.pick_filter(report.field_map["ts"], bar, Grain.DAY)) for bar in bars] == [1] * len(EAST)


@pytest.mark.parametrize("zone", [NY, PARIS, "Asia/Kolkata", "Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC"])
def test_the_first_instants_of_the_first_and_the_last_days(zone):
    """In order, a day after the other, and each on the clock at or after the time it stands for."""
    for days in ([date(1, 1, 1) + timedelta(days=d) for d in range(8)], [date(9999, 12, 31) - timedelta(days=d) for d in range(7, -1, -1)]):
        starts = [times.day_start(d, zone) for d in days]
        assert starts == sorted(starts)
        assert all(abs(at - datetime(d.year, d.month, d.day)) <= timedelta(hours=14) for d, at in zip(days, starts, strict=True))
    for hour in range(24 * 6):  # none is without an answer
        for at in (datetime(1, 1, 1) + timedelta(hours=hour), datetime(9999, 12, 26) + timedelta(hours=hour)):
            assert times.wall(times.utc(at, zone), zone) >= at


@PANDAS_3
@pytest.mark.parametrize("zone", [None, NY, PARIS])
@pytest.mark.parametrize("grain", [Grain.DAY, Grain.WEEK, Grain.MONTH, Grain.QUARTER, Grain.YEAR])
def test_partial_periods_with_a_day_of_no_end(zone, grain):
    """The period after it is in the year 10000: the page stopped. It is not over, so it is left out."""
    found = [datetime(2025, 3, 2, 12), datetime(9999, 12, 31)]
    engine, report = connected("duckdb"), report_in(zone, table("duckdb", found))
    df = run(engine, q.aggregate(report, DIALECTS["duckdb"], {}, [], rows=[q.Group("ts", grain)], measures=[COUNT]))
    spans = run(engine, q.extents(report, DIALECTS["duckdb"], {}, q.Group("ts", grain), []))
    assert q.complete_periods(df["ts"], report, "ts", grain, {}, [], spans=spans).tolist() == [True, False]


@pytest.mark.parametrize("zone", [None, NY, PARIS])
@pytest.mark.parametrize("grain", Grain)
def test_a_click_on_the_period_of_the_day_of_no_end(zone, grain):
    """It ends with the calendar."""
    report = report_in(zone, table("duckdb", [datetime(2026, 3, 2, 12), datetime(9999, 12, 31), NO_END]))
    start = times.period_start(NO_END, grain, 0, zone)
    s = q.count(report, DIALECTS["duckdb"], {}, [q.pick_filter(report.field_map["ts"], start, grain)])
    assert run(connected("duckdb"), s).iloc[0, 0] == (1 if grain in (Grain.MINUTE, Grain.HOUR) else 2)


def test_the_last_day_there_is_on_a_date_that_holds_a_time():
    """Oracle's: the whole of that day too."""
    report = report_in(None, "select 1", type="date")
    s = q.count(report, DIALECTS["oracle"], {}, [q.Filter("ts", "between", (None, "9999-12-31"))])
    assert "<=" in s.sql and list(s.binds.values()) == [datetime(9999, 12, 31, 23, 59, 59, 999999)]
