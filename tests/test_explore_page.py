"""The Explore page of a report: its period, its search, its bars and its rows, as the board draws them."""

import json
import re
from datetime import date, datetime, time, timedelta

import duckdb
import pyarrow as pa
import pytest
import yaml
from streamlit.testing.v1 import AppTest

from tests.test_app import APP, detail_of
from tests.test_explore import folder, text
from tests.test_rls import ANA
from yamlboard import board, times

NOW = datetime(2026, 12, 20, 14, 32)
LINES = 1000  # one every 30 seconds, back from now


@pytest.fixture
def asked(monkeypatch):
    """The statements sent, with their binds."""
    real, seen = board._query, []
    monkeypatch.setattr(board, "_query", lambda place, sql, binds: seen.append((sql, binds, place)) or real(place, sql, binds))
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "0")
    return seen


@pytest.fixture
def page(tmp_path, monkeypatch, asked):
    """Opens the board on a log, at ``NOW``."""
    monkeypatch.setattr(times, "now", lambda zone=None: NOW)
    file = tmp_path / "log.duckdb"
    con = duckdb.connect(str(file))
    con.execute(f"""create table app_log as select timestamp '{NOW}' - to_seconds(i * 30 + 1) as logged, 5000000 - i as id, i % 7 as customer, 'service-' || i % 4 as service,
                    case when i % 10 = 0 then 'timeout at 50% of order ' || i else 'done ' || i end as message, 'hush' as secret, 'north' as region from range({LINES}) t(i)""")
    con.close()

    def opened(session=(), **more):
        where = folder(tmp_path, f"duckdb:///{file}?access_mode=read_only", **more)
        board._workspace.clear()
        monkeypatch.setenv("YAMLBOARD_REPORTS", where)
        at = AppTest.from_file(str(APP), default_timeout=60)
        for k, v in dict(session).items():
            at.session_state[k] = v
        at.run()
        assert not at.exception
        return at

    return opened


def words(at) -> str:
    return "\n".join(str(e.value) for e in [*at.markdown, *at.caption, *at.info, *at.warning, *at.error])


def press(at, label):
    return next(b for b in at.button if b.label == label).click().run()


def test_it_opens_on_the_last_hour_the_newest_first(page, asked):
    at = page()
    df = detail_of(at)
    assert list(df.columns) == ["logged", "id", "customer", "service", "message"]  # not the hidden one
    assert len(df) == 100 and df["id"][0] == "5000000" and df["logged"][0] == "2026-12-20 14:31:59"
    assert "**120** rows in this period" in words(at) and "a bar is 1 minute" in words(at) and "2026-12-20 13:32 to 2026-12-20 14:32, UTC" in words(at)
    assert len(asked) == 2 and "LIMIT 101" in asked[0][0] and "GROUP BY" in asked[1][0]  # the rows first
    assert all(place.timeout == 10 for _, _, place in asked)
    assert not at.sidebar.subheader and len(at.get("vega_lite_chart")) == 1


def test_older_and_newer_read_each_row_once(page):
    at = page(session={"app_log:explore_period": "last_day"})
    seen = []
    while True:
        seen += list(detail_of(at)["id"])
        if next(b for b in at.button if b.label == "Older").disabled:
            break
        press(at, "Older")
    assert [int(i) for i in seen] == list(range(5_000_000, 5_000_000 - LINES, -1))
    assert "rows 901 to 1,000, the newest first" in words(at)
    press(at, "Newer")
    assert detail_of(at)["id"][0] == str(5_000_000 - 800)


def write(tmp_path, sql):
    con = duckdb.connect(str(tmp_path / "log.duckdb"))
    con.execute(sql)
    con.close()


def test_rows_of_one_instant_over_several_pages_come_once(page, tmp_path):
    page(title="Made first, for its file")
    write(tmp_path, f"update app_log set logged = timestamp '{NOW}' - interval 30 minute where id between 4999700 and 4999930")
    at = page(session={"app_log:explore_period": "last_day"})
    seen = list(detail_of(at)["id"])
    while not next(b for b in at.button if b.label == "Older").disabled:
        seen += list(detail_of(press(at, "Older"))["id"])
    assert len(seen) == len(set(seen)) == LINES


def test_a_whole_day_has_its_last_instant(page, tmp_path):
    page()
    write(tmp_path, "update app_log set logged = timestamp '2026-12-19 23:59:59.999999' where id = 5000000")
    assert detail_of(page(session={"app_log:explore_period": "yesterday"}))["id"][0] == "5000000"


def test_a_bar_of_a_day_has_the_name_of_that_day_there(page, tmp_path):
    (tmp_path / "board.yml").write_text("time_zone: America/New_York\n")
    page()
    write(tmp_path, "update app_log set logged = timestamp '2026-12-03 03:00:00'")  # the 2nd, 22:00 there
    at = page(session={"app_log:explore_period": "last_3_months"}, over={"longest": "120d", "longest_for": None})
    spec = json.loads(at.get("vega_lite_chart")[0].proto.spec)
    days = spec["encoding"]["x"]["scale"]["domain"]
    assert "a bar is 1 day" in words(at) and "**1,000** rows" in words(at) and (days[0], days[-1]) == ("2026-09-20", "2026-12-20")
    shown = pa.ipc.open_stream(at.get("vega_lite_chart")[0].proto.datasets[0].data.data).read_all().to_pandas()
    assert list(shown[shown["count"] > 0]["logged"]) == ["2026-12-02"]


def test_a_search_is_in_both_and_starts_from_the_first_page(page, asked):
    at = page(session={"app_log:explore_period": "last_day"})
    press(at, "Older")
    asked.clear()
    at.text_input(key="app_log:explore_text").set_value(" 50% OF ").run()
    assert "**100** rows in this period" in words(at) and "rows 1 to 100" in words(at)
    assert all("ILIKE" in s and "50" not in s for s, _, _ in asked) and len(asked) == 2
    at.text_input(key="app_log:explore_text").set_value("nowhere").run()
    assert "No row with “nowhere” in this period." in words(at) and "**0** rows" in words(at) and not at.get("vega_lite_chart")


def test_the_period_stays_where_it_was_until_it_is_moved(page, monkeypatch):
    at = page()
    monkeypatch.setattr(times, "now", lambda zone=None: NOW + timedelta(minutes=10))
    press(at, "Older")
    assert "13:32 to 2026-12-20 14:32" in words(at)
    press(at, "Up to now")
    assert "13:42 to 2026-12-20 14:42" in words(at) and "rows 1 to 100" in words(at)


def test_up_to_now_reads_the_rows_of_this_very_minute(page, monkeypatch):
    """A click that showed nothing new: the end was cut to the minute, and the row written a second ago had to wait."""
    at, late = page(), timedelta(seconds=40)
    monkeypatch.setattr(times, "since_the_minute", lambda: late)
    press(at, "Up to now")
    assert "13:32:40 to 2026-12-20 14:32:40" in words(at)


def test_a_report_to_be_retired_says_so(page):
    assert "Use the new log" in words(page(deprecated="Use the new log"))


def test_a_period_of_hours_and_minutes(page, asked):
    at = page(session={"app_log:explore_period": "custom"})
    asked.clear()
    at.time_input(key="app_log:explore_since:time").set_value(time(14, 5))
    at.time_input(key="app_log:explore_until:time").set_value(time(14, 20))
    press(at, "Apply")
    assert "2026-12-20 14:05 to 2026-12-20 14:20" in words(at) and "**30** rows" in words(at)
    at.date_input(key="app_log:explore_since:day").set_value(date(2026, 12, 1))
    asked.clear()
    press(at, "Apply")
    assert "This period is too long: this report shows 7 days at most." in words(at) and not asked
    at.date_input(key="app_log:explore_since:day").set_value(date(2026, 12, 21))
    press(at, "Apply")
    assert "The period ends before it begins." in words(at) and not asked


def test_hours_are_those_of_the_board_s_clock(page, tmp_path):
    (tmp_path / "board.yml").write_text("time_zone: Europe/Paris\n")
    at = page(session={"app_log:explore_period": "custom"})
    assert "2026-12-20 14:32 to 2026-12-20 15:32, Paris" in words(at)
    assert at.time_input(key="app_log:explore_until:time").value == time(15, 32)
    at.time_input(key="app_log:explore_since:time").set_value(time(15, 2))
    press(at, "Apply")
    assert "**60** rows" in words(at) and detail_of(at)["logged"][0].startswith("2026-12-20 15:31:59")


def test_a_report_with_a_chart_of_its_own_opens_on_it_and_has_explore_beside(page):
    view = {"chart": "column", "rows": ["service"]}
    doc = yaml.safe_load(text())
    doc["result_columns"][3]["groupable"] = True
    at = page(view=view, result_columns=doc["result_columns"])
    assert at.sidebar.subheader[0].value == "Parameters"  # its own page, as ever
    at.segmented_control(key="app_log:explore_page").set_value("explore").run()
    assert not at.exception and "rows in this period" in words(at) and detail_of(at) is not None


def test_a_query_that_is_stopped_says_what_to_do(page, monkeypatch):
    from yamlboard.engine import TimeLimit

    def stopped(place, sql, binds):
        raise TimeLimit(10)

    monkeypatch.setattr(board, "_query", stopped)
    at = page()
    assert words(at).count("Stopped after 10 s, without an answer: nothing is known of these rows. Choose a shorter period.") == 2
    assert "No row" not in words(at) and "rows in this period" not in words(at)


def test_an_older_page_that_is_stopped_has_a_way_back_and_another_try(page, monkeypatch):
    from yamlboard.engine import TimeLimit

    at, real, slow = page(), board._query, [True]

    def query(place, sql, binds):
        if slow[0]:
            raise TimeLimit(10)
        return real(place, sql, binds)

    monkeypatch.setattr(board, "_query", query)
    press(at, "Older")
    assert "Stopped after 10 s" in words(at) and not next(b for b in at.button if b.label == "Newer").disabled
    slow[0] = False
    press(at, "Try again")
    assert "rows 101 to" in words(at)


def test_a_report_on_request_waits_for_run(page, asked):
    at = page(run="on_request")
    assert not asked and "This report runs when you ask for it." in words(at)
    press(at, "Run")
    assert len(asked) == 2 and len(detail_of(at)) == 100
    press(at, "Older")
    assert len(detail_of(at)) == 20
    at.text_input(key="app_log:explore_text").set_value("timeout").run()
    assert "This report runs when you ask for it." in words(at)


def test_each_reader_has_their_own_rows_and_one_shut_out_reads_no_more(tmp_path, page, asked, monkeypatch, rerun_fragment):
    pytest.importorskip("authlib")
    monkeypatch.setattr(board, "claims", lambda: ANA)
    monkeypatch.setattr(board, "_auth_secrets", lambda: {"google": {}}, raising=False)
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    access = "providers: {google: Google}\nallow: {emails: [ana@example.com]}\nreader: {regions: [{values: [south], emails: [ana@example.com]}]}\n"
    at = page(sql="select * from app_log where logged >= :since and logged < :until and region in (:reader_regions)", access=access)
    assert asked and all(b["yb_r_regions_0"] == "south" for _, b, _ in asked) and "**0** rows" in words(at)
    (tmp_path / "access.yml").write_text(access.replace("allow: {emails: [ana@", "allow: {emails: [bob@"))
    board._access.clear()
    board._workspace.clear()
    asked.clear()
    rerun_fragment(at)
    assert not asked


def test_the_sql_is_for_the_advanced_mode(page):
    assert not page().code
    shown = page(session={"advanced": True}).code
    assert len(shown) == 2 and all("FROM (" in c.value for c in shown)


def test_in_french(page, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_LANGUAGE", "fr")
    said = words(page())
    assert "lignes dans cette période" in said and not re.search(r"rows|newest|a bar", said)


def test_with_plotly_too(page, monkeypatch):
    pytest.importorskip("plotly")
    monkeypatch.setenv("YAMLBOARD_CHARTS", "plotly")
    at = page()
    assert len(at.get("plotly_chart")) == 1 and "rows in this period" in words(at)
