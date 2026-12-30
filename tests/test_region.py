"""``board.yml``: the first day of the board's week, the same in every command, on every database that can cut it."""

import os
from datetime import date, datetime, timedelta

import pandas as pd
import pytest
import yaml
from sqlalchemy import create_engine
from sqlalchemy import text as sql_text
from streamlit.testing.v1 import AppTest

from tests.conftest import EXAMPLES
from tests.test_app import APP, charts_of
from yamlboard import alerts, chart_table, charts, kpi, region, report_forms, times
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import DIALECTS, TimescaleDB, for_name
from yamlboard.engine import Workspace, columns_for, dialect_of, engine_for, run
from yamlboard.schema import Aggregation, ChartType, FieldType, Grain, Report, load_report, load_reports
from yamlboard.sources import engine_at

MONDAY, SATURDAY, SUNDAY = 0, 5, 6
COUNT = q.Measure("*", Aggregation.COUNT)


def week_of(day: date, first: int) -> date:
    """The first day of ``day``'s week, walked back one day at a time: no arithmetic shared with the code tested."""
    while day.weekday() != first:
        day -= timedelta(days=1)
    return day


# Around two new years, a leap day and a month's end, at the first and last second of a day.
INSTANTS = [datetime(*day) + timedelta(days=n, seconds=s) for day in ((2025, 12, 26), (2028, 2, 25), (2026, 5, 29))
            for n in range(11) for s in (0, 45_296, 86_399)]


# --- the file ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "first"), [
    ("", MONDAY), ("region: fr-FR", MONDAY), ("region: en-US", SUNDAY), ("region: EN_us", SUNDAY), ("region: ar-EG", SATURDAY),
    ("first_day: sunday", SUNDAY), ("first_day: Saturday", SATURDAY), ("region: en-US\nfirst_day: monday", MONDAY),
    ("region: fr-FR\nfirst_day: sunday", SUNDAY),
])
@pytest.mark.parametrize("name", region.BOARD_FILES)
def test_the_first_day(tmp_path, text, first, name):
    (tmp_path / name).write_text(text)
    assert region.load(tmp_path).week == first


def test_no_file_is_a_monday(tmp_path):
    assert region.load(tmp_path).week == MONDAY and region.load(tmp_path / "nowhere").week == MONDAY


WRONG = ["first_day: tuesday", "first_day: 6", "first_day: [sunday]", "region: xx-YY", "region: 3", "week: sunday", "- sunday", "sunday",
         "{", "\x00", "1: 2", "firstday: sunday"]


@pytest.mark.parametrize("text", WRONG)
def test_a_wrong_file_is_never_a_monday(tmp_path, text):
    (tmp_path / "board.yml").write_text(text)
    with pytest.raises(region.RegionError, match="board.yml"):
        region.load(tmp_path)


def test_a_file_that_is_not_utf8_and_two_files(tmp_path):
    (tmp_path / "board.yml").write_bytes(b"region: \xe9")
    with pytest.raises(region.RegionError):
        region.load(tmp_path)
    (tmp_path / "board.yml").write_text("first_day: sunday")
    (tmp_path / "board.yaml").write_text("first_day: monday")
    with pytest.raises(region.RegionError, match="both"):
        region.load(tmp_path)


REPORT = {"id": "r", "title": "R", "sql": "select * from t", "fields": [
    {"name": "ts", "type": "timestamp", "filterable": True, "groupable_rows": True, "groupable_columns": True, "grains": ["day", "week"]},
    {"name": "day", "type": "date", "filterable": True, "groupable_rows": True, "grains": ["day", "week"]}]}


def test_a_report_named_board_stays_a_report(tmp_path):
    (tmp_path / "board.yml").write_text(yaml.safe_dump({**REPORT, "id": "board"}))
    reports, errors = load_reports(tmp_path)
    assert list(reports) == ["board"] and not errors and reports["board"].first_day == MONDAY
    (tmp_path / "board.yml").write_text("first_day: sunday")
    assert load_reports(tmp_path) == ({}, {})  # the settings are not a report that fails


def test_a_new_report_does_not_take_its_name(tmp_path):
    assert report_forms.new_file(tmp_path, "Board", set())[1] == "board-2.yml"


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    (tmp_path / "board.yml").write_text("region: en-US\n")
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep" / "r.yml").write_text(yaml.safe_dump({**REPORT, "sql": """
        select ts, cast(ts as date) as day from (
          select timestamp '2026-03-01 08:00' as ts union all select timestamp '2026-03-02 08:00' union all
          select timestamp '2026-03-07 23:59' union all select timestamp '2026-03-08 00:00' union all
          select timestamp '2026-03-08 09:00') t""", "view": {
              "rows": ["ts"], "grains": {"ts": "week"}}}))
    return tmp_path


def test_every_way_to_load_a_report_has_the_board_s_week(folder):
    (folder / "deep" / "r.yml").write_text(f"first_day: 3\n{(folder / 'deep' / 'r.yml').read_text()}")  # a report has no say
    assert Workspace.open(folder).reports["r"].first_day == SUNDAY
    assert load_report(folder / "deep" / "r.yml").first_day == SUNDAY
    (folder / "datasources.yml").unlink()  # elsewhere, with --datasources
    assert load_report(folder / "deep" / "r.yml").first_day == SUNDAY
    report = load_report(folder / "deep" / "r.yml")
    assert Report.model_validate_json(report.model_dump_json()).first_day == SUNDAY  # as the board's caches hand it over


def broken(folder, command):
    (folder / "board.yml").write_text("first_day: friday\n")
    return main(command)


@pytest.mark.parametrize("command", [["validate"], ["validate", "--format", "github"], ["check"], ["test"], ["alert"], ["run"], ["sql"],
                                     ["export"]])
def test_a_wrong_file_stops_every_command(folder, capsys, monkeypatch, command):
    started = []
    monkeypatch.setattr("yamlboard.cli._call", lambda *a: started.append(a) or 0)
    name, *rest = command
    where = str(folder / "deep" / "r.yml") if name == "sql" else str(folder)
    if name == "alert":
        (folder / "channels.yml").write_text("{}")
    argv = [name, where, *rest]
    if name == "run":
        argv += ["--log-dir", str(folder / "logs")]
    if name == "export":
        argv = [name, "r", "--reports", where, "--format", "csv", "-o", str(folder / "x.csv"), "--log-dir", str(folder / "logs")]
    try:
        code = broken(folder, argv)
        said = "".join(capsys.readouterr())
    except SystemExit as e:
        code, said = e.code, str(e.code)
    assert code not in (0, None) and "board.yml" in said and "first_day" in said
    assert not started and not (folder / "x.csv").exists()


def test_validate_says_the_first_day(folder, capsys):
    assert main(["validate", str(folder)]) == 0
    assert "ok     board.yml: weeks start on Sunday (region: en-US)" in capsys.readouterr().out


def test_validate_says_a_key_of_the_board_in_a_report(folder, capsys):
    """It was ignored, and the report said ok."""
    report = folder / "deep" / "r.yml"
    assert main(["validate", str(folder)]) == 0 and "ignored" not in "".join(capsys.readouterr())
    report.write_text(report.read_text() + "\ntime_zone: Europe/Paris\nfirst_day: sunday\n")
    assert main(["validate", str(folder)]) == 0
    said = "".join(capsys.readouterr())
    assert all(f"{k} is ignored in a report: write it in board.yml" in said for k in ("time_zone", "first_day"))
    assert main(["validate", str(folder), "--strict"]) == 1
    said = "".join(capsys.readouterr())
    assert said.count("time_zone is ignored") == said.count("first_day is ignored") == 1


def test_validate_says_why_a_report_named_board_yml_is_not_the_settings(folder, capsys):
    """It said to write the key in board.yml: the file it is in."""
    (folder / "board.yml").write_text("id: b\ntitle: B\nsql: select 1 as n\nfields: [{name: n}]\nfirst_day: sunday\n")
    assert main(["validate", str(folder)]) == 0
    said = "".join(capsys.readouterr())
    assert "first_day is ignored: this file has `sql`, so it is read as a report" in said and "write it in board.yml" not in said


def test_validate_refuses_a_week_the_database_does_not_cut(folder, capsys):
    (folder / "datasources.yml").write_text("default: 'snowflake://u:p@a/d'\n")
    assert main(["validate", str(folder)]) == 1
    said = "".join(capsys.readouterr())
    assert "Sunday" in said and "snowflake" in said and "ts, day" in said
    (folder / "board.yml").write_text("region: fr-FR")
    assert main(["validate", str(folder)]) == 0


# --- the weeks, in Python ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("first", range(7))
def test_python_s_weeks(first):
    for at in INSTANTS:
        start = datetime.combine(week_of(at.date(), first), datetime.min.time())
        assert times.period_start(at, "week", first) == start
        assert times.period_index(at, "week", first) == times.period_index(start, "week", first)
        assert times.period_index(start - timedelta(seconds=1), "week", first) == times.period_index(start, "week", first) - 1
        later = at + timedelta(days=30)
        starts = times.period_starts(at, later, "week", first)
        assert starts[0] == start and {s.weekday() for s in starts} == {first}
        assert len(starts) == times.period_count(at, later, "week", first)


def test_a_week_is_named_by_its_first_day_unless_that_is_monday():
    values = pd.Series([datetime(2026, 3, 1, 8), datetime(2026, 3, 2), pd.NaT])
    assert times.period_label(values, "week", 0, None).tolist() == ["2026-W09", "2026-W10", "(empty)"]
    assert times.period_label(values, "week", SUNDAY, None).tolist() == ["2026-03-01", "2026-03-01", "(empty)"]
    assert times.period_label(values, "month", SUNDAY, None).tolist() == ["2026-03", "2026-03", "(empty)"]


def test_a_name_without_the_board_s_week_is_refused():
    with pytest.raises(TypeError, match="first_day"):
        charts._text(pd.Series([datetime(2026, 3, 1)]), True, Grain.WEEK)


def test_a_date_s_text_without_its_zone_is_refused():
    """Forgotten, it would write an hour of UTC on a board of another zone."""
    day = pd.Series([datetime(2026, 3, 1)])
    for grain in (None, Grain.HOUR):
        with pytest.raises(TypeError, match="zone"):
            charts._text(day, True, grain, 0)
    with pytest.raises(TypeError, match="zone"):
        times.period_label(day, "hour", 0)
    assert charts._text(pd.Series(["a"]), False, None).tolist() == ["a"]


# --- the weeks, in SQL ------------------------------------------------------------------------------------------------


def instants_sql(name: str) -> str:
    """The instants as a table, each database in its own words, with an empty one."""
    row = {"sqlite": "select '{0}' as ts, '{1}' as day", "oracle": "select timestamp '{0}' as ts, date '{1}' as day from dual",
           "mariadb": "select cast('{0}' as datetime) as ts, cast('{1}' as date) as day"}.get(
               name, "select timestamp '{0}' as ts, date '{1}' as day")
    if name == "timescale":
        row = "select timestamptz '{0}+00' as ts, date '{1}' as day"
    none = {"oracle": "select cast(null as timestamp), cast(null as date) from dual", "mariadb": "select cast(null as datetime), cast(null as date)",
            "sqlite": "select null, null"}.get(name, "select cast(null as timestamp), cast(null as date)")
    return " union all ".join([row.format(at, at.date()) for at in INSTANTS] + [none])


URLS = {"duckdb": "duckdb:///:memory:", "sqlite": "sqlite://", "postgres": "YAMLBOARD_TEST_PG_URL", "mariadb": "YAMLBOARD_TEST_MARIADB_URL",
        "oracle": "YAMLBOARD_TEST_ORACLE_URL", "timescale": "YAMLBOARD_TEST_TIMESCALE_URL"}
SERVERS = ("postgres", "mariadb", "oracle", "timescale")


@pytest.mark.parametrize("first", range(7))
@pytest.mark.parametrize("field", ["ts", "day"])
@pytest.mark.parametrize("name", [n if n not in SERVERS else pytest.param(n, marks=pytest.mark.db(n)) for n in URLS])
def test_every_database_cuts_the_weeks_python_does(name, field, first):
    url = os.environ[URLS[name]] if name in SERVERS else URLS[name]
    if name == "timescale":
        with create_engine(url, isolation_level="AUTOCOMMIT").connect() as con:
            con.execute(sql_text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
    engine = engine_for(url)
    report = Report.model_validate({**REPORT, "sql": instants_sql(name), "first_day": first})
    dialect = dialect_of(engine)
    if name == "timescale":
        assert isinstance(dialect, TimescaleDB)
    got = run(engine, q.aggregate(report, dialect, {}, rows=[q.Group(field, Grain.WEEK)], measures=[COUNT],
                                  columns_map=columns_for(engine, report, {})))
    found = {None if pd.isna(k) else pd.Timestamp(k).tz_localize(None): int(n)
             for k, n in zip(got[field], got[COUNT.alias], strict=True)}
    expected: dict = {None: 1}
    for at in INSTANTS:
        start = pd.Timestamp(week_of(at.date(), first))
        expected[start] = expected.get(start, 0) + 1
    assert found == expected


MONDAYS = {"duckdb": "date_trunc('week', x)", "postgresql": "date_trunc('week', x)", "oracle": "GREATEST(TRUNC(x, 'IW'), DATE '0001-01-01')",
           "sqlite": "date(x, 'weekday 0', '-6 days')", "mssql": "DATETRUNC(iso_week, x)", "snowflake": "date_trunc('week', x)"}


@pytest.mark.parametrize("name", sorted(MONDAYS))
def test_a_monday_s_sql_is_the_one_before(name):
    assert for_name(name).bucket(Grain.WEEK, "x", FieldType.TIMESTAMP, MONDAY) == MONDAYS[name]


def test_time_bucket_is_moved_too():
    sql = TimescaleDB("public", "2.32.3").bucket(Grain.WEEK, "x", FieldType.TIMESTAMP, SUNDAY)
    assert "(\"public\".time_bucket(INTERVAL '1 week', (x - INTERVAL '6' DAY)) + INTERVAL '6' DAY)" in sql


@pytest.mark.parametrize("name", sorted(DIALECTS))
def test_a_database_not_tried_refuses_rather_than_cut_on_monday(name):
    dialect = DIALECTS[name]
    report = Report.model_validate({**REPORT, "first_day": SUNDAY})

    def ask(grain):
        return q.aggregate(report, dialect, {}, rows=[q.Group("ts", grain)], measures=[COUNT])

    assert dialect.first_days == (name in ("duckdb", "sqlite", "postgresql", "oracle", "mariadb", "mysql"))
    ask(Grain.DAY)  # the other grains stay
    if dialect.first_days:
        ask(Grain.WEEK)
        return
    with pytest.raises(q.NotAllowed, match="Sunday"):
        ask(Grain.WEEK)
    with pytest.raises(ValueError, match="Monday"):
        dialect.bucket(Grain.WEEK, "x", FieldType.TIMESTAMP, SUNDAY)


def test_joined_sources_cut_the_board_s_weeks(tmp_path):
    (tmp_path / "datasources.yml").write_text("one: 'duckdb:///:memory:'\ntwo: 'sqlite://'\n")
    (tmp_path / "board.yml").write_text("first_day: sunday")
    (tmp_path / "j.yml").write_text(yaml.safe_dump({
        "id": "j", "title": "J", "sources": {
            "a": {"datasource": "one", "sql": instants_sql("duckdb")},
            "b": {"datasource": "two", "sql": "select 1 as one"}},
        "sql": "select a.ts, a.day from a cross join b", "fields": REPORT["fields"]}))
    ws = Workspace.open(tmp_path)
    assert not ws.errors
    report = ws.reports["j"]
    engine = engine_at(q.place(report, ws.url(report), {}))
    got = run(engine, q.aggregate(report, dialect_of(engine), {}, rows=[q.Group("ts", Grain.WEEK)], measures=[COUNT]))
    starts = {pd.Timestamp(v).date() for v in got["ts"].dropna()}
    assert starts == {week_of(at.date(), SUNDAY) for at in INSTANTS}


# --- what is made of them ---------------------------------------------------------------------------------------------


def test_the_gaps_of_a_chart_are_filled_with_the_board_s_weeks():
    report = Report.model_validate({**REPORT, "first_day": SUNDAY})
    df = pd.DataFrame({"ts": pd.to_datetime(["2026-03-01", "2026-03-22"], utc=True), COUNT.alias: [2, 5]})
    full = charts.fill(df, ChartType.COLUMN, report, "ts", [COUNT], x_grain=Grain.WEEK)
    assert [str(v.date()) for v in full["ts"]] == ["2026-03-01", "2026-03-08", "2026-03-15", "2026-03-22"]


def test_a_click_on_a_week_keeps_its_seven_days():
    report = Report.model_validate({**REPORT, "first_day": SUNDAY})
    picked = q.pick_filter(report.field_map["day"], datetime(2026, 3, 1), Grain.WEEK)
    assert picked.values == (date(2026, 3, 1), date(2026, 3, 7))


def test_the_week_before_a_sunday_week():
    """A KPI on a week clicked is compared with the seven days before, which are the board's week before."""
    report = Report.model_validate({**REPORT, "first_day": SUNDAY})
    picked = q.pick_filter(report.field_map["day"], datetime(2026, 3, 1), Grain.WEEK)
    before = kpi.before(report, {}, [picked], datetime(2026, 5, 15, 10))
    assert kpi.span_text(before.was) == "2026-02-22 to 2026-02-28"
    assert before.was[0].weekday() == SUNDAY


@pytest.mark.parametrize(("today", "first", "last", "previous"), [
    ("2026-03-04", MONDAY, "2026-02-23 to 2026-03-01", "2026-02-16 to 2026-02-22"),
    ("2026-03-04", SUNDAY, "2026-02-22 to 2026-02-28", "2026-02-15 to 2026-02-21"),
    ("2026-03-01", SUNDAY, "2026-02-22 to 2026-02-28", "2026-02-15 to 2026-02-21"),  # the first day of a week
    ("2026-02-28", SUNDAY, "2026-02-15 to 2026-02-21", "2026-02-08 to 2026-02-14"),  # its last: the week is not over
    ("2026-03-04", SATURDAY, "2026-02-21 to 2026-02-27", "2026-02-14 to 2026-02-20"),
])
def test_an_alert_s_last_week(monkeypatch, today, first, last, previous):
    monkeypatch.setenv("YAMLBOARD_TODAY", today)
    assert tuple(w.text() for w in alerts.windows("last_week", first)) == (last, previous)


def test_the_alert_command_reads_the_board_s_week(folder, monkeypatch):
    """Three rows from Sunday 1 to Saturday 7 March 2026; from Monday 2 to Sunday 8, four."""
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-03-10")
    report = yaml.safe_load((folder / "deep" / "r.yml").read_text())
    report["alerts"] = [{"name": "a", "period": "last_week", "date": "day", "notify": "team", "when": {"above": 2}}]
    (folder / "deep" / "r.yml").write_text(yaml.safe_dump(report))
    seen = {}
    for board in ("first_day: sunday", "first_day: monday"):
        (folder / "board.yml").write_text(board)
        ws = Workspace.open(folder)
        r = ws.reports["r"]
        seen[board] = [reading.value for reading in alerts.evaluate(r, r.alerts[0], ws.url(r), {}).values()]
    assert seen == {"first_day: sunday": ["3"], "first_day: monday": ["4"]}


def test_the_sql_command(folder, capsys):
    assert main(["sql", str(folder / "deep" / "r.yml")]) == 0
    assert "date_trunc('week', (ts - INTERVAL '6' DAY)) + INTERVAL '6' DAY" in capsys.readouterr().out
    assert main(["sql", str(folder / "deep" / "r.yml"), "--dialect", "bigquery"]) == 1
    assert "Sunday" in capsys.readouterr().err


# --- the pages --------------------------------------------------------------------------------------------------------


@pytest.fixture
def board(folder, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    return AppTest.from_file(str(APP), default_timeout=60)


def test_the_page_shows_the_board_s_weeks(board):
    board.run()
    assert not board.exception and not board.error
    assert "%G-W%V" not in str(charts_of(board)[0].proto)


def test_a_chart_and_its_table_name_the_weeks_by_their_first_day():
    report = Report.model_validate({**REPORT, "first_day": SUNDAY})
    df = pd.DataFrame({"ts": pd.to_datetime(["2026-03-01", "2026-03-08"], utc=True), COUNT.alias: [3, 2]})
    week = q.Group("ts", Grain.WEEK)
    assert chart_table.numbers(df, report, [week], [COUNT]).iloc[:, 0].tolist() == ["2026-03-01", "2026-03-08"]
    assert charts.axis_format(report, Grain.WEEK) == "%Y-%m-%d"
    monday = Report.model_validate(REPORT)
    assert chart_table.numbers(df, monday, [week], [COUNT]).iloc[:, 0].tolist() == ["2026-W09", "2026-W10"]
    assert charts.axis_format(monday, Grain.WEEK) == "%G-W%V"


def test_a_wrong_file_stops_the_page(board, folder):
    (folder / "board.yml").write_text("first_day: friday")
    board.run()
    assert not board.exception and "board.yml" in board.error[0].value and "first_day" in board.error[0].value
    assert not charts_of(board)


def test_the_dev_app_follows_the_board_of_its_file(folder, monkeypatch):
    file = folder / "deep" / "r.yml"
    monkeypatch.setenv("YAMLBOARD_DEV_YAML", str(file))
    monkeypatch.setenv("YAMLBOARD_DEV_URL", "duckdb:///:memory:")
    at = AppTest.from_file(str(APP.with_name("dev.py")), default_timeout=60).run()
    at.switch_page("dev_pages/report.py").run()
    assert not at.exception and not at.error
    assert any("weeks start on Sunday" in c.value for c in at.caption)
    (folder / "board.yml").write_text("first_day: friday")
    at.run()
    assert "first_day" in at.error[0].value


def test_the_examples_have_none():
    assert region.find(EXAMPLES) is None
