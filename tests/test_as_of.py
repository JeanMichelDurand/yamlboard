"""When a result was read from its database: kept with it in the cache, and said beside it on the pages."""

import re
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
import yaml
from streamlit.testing.v1 import AppTest

import yamlboard
from yamlboard import board, sources, times
from yamlboard import query as q
from yamlboard.engine import Workspace, engine_for, run

APP = Path(yamlboard.__file__).with_name("app.py")
MEMORY = "duckdb:///:memory:"
SAID = re.compile(r"(^| · )as of \d\d:\d\d UTC$")


def test_a_run_says_when_it_asked():
    before = time.time()
    df = run(engine_for(MEMORY), q.Statement("select 1 as n", {}))
    assert before <= df.attrs["read_at"] <= time.time()


def test_the_words(monkeypatch):
    at = datetime(2026, 3, 2, 0, 5, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(times.time, "time", lambda: at)
    monkeypatch.setenv(times.TODAY_VAR, "2020-01-01")  # the board's day is not the clock's
    assert times.as_of(at) == "as of 00:05 UTC"
    assert times.as_of(at - 600) == "as of 2026-03-01 23:55 UTC"
    assert times.as_of(None) == ""


def test_the_cache_keeps_the_time(monkeypatch, midday):
    monkeypatch.setattr(board.st, "session_state", {})
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.st.cache_data.clear()
    first = board.fetch(MEMORY, "select 41 as n", {}, 86400).attrs["read_at"]
    time.sleep(0.02)
    assert board.fetch(MEMORY, "select 41 as n", {}, 86400).attrs["read_at"] == first
    board.refresh()
    assert board.fetch(MEMORY, "select 41 as n", {}, 86400).attrs["read_at"] > first
    a = board.fetch(MEMORY, "select 41 as n", {}, 0).attrs["read_at"]
    time.sleep(0.02)
    assert board.fetch(MEMORY, "select 41 as n", {}, 0).attrs["read_at"] > a


def test_a_joined_report_says_when_its_sources_were_read(tmp_path):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": MEMORY}))
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "sql": "select n from s", "fields": [{"name": "n", "type": "integer"}],
        "sources": {"s": {"datasource": "db", "sql": "select 1 as n"}}}))
    ws = Workspace.open(tmp_path)
    before = time.time()
    engine = sources.engine_at(q.place(ws.reports["r"], ws.url(ws.reports["r"]), {}))
    loaded = time.time()
    time.sleep(0.02)
    df = run(engine, q.Statement("select n from s", {}))  # later, on rows loaded before
    assert before <= df.attrs["read_at"] <= loaded


# --- on the pages -------------------------------------------------------------

ROWS = """select * from (values
  (date '2026-01-01', date '2026-01-03', 'a', 'b', 1.0, 48.8, 2.3),
  (date '2026-01-02', date '2026-01-05', 'b', 'c', 2.0, 45.7, 4.8)) t(day, done, src, dst, v, lat, lon)"""


@pytest.fixture
def app(tmp_path, monkeypatch):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"default": MEMORY}))
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "sql": ROWS, "view": {"rows": ["src"]},
        "fields": [{"name": "day", "type": "date"}, {"name": "done", "type": "date"},
                   {"name": "src", "groupable_rows": True, "groupable_columns": True}, {"name": "dst"},
                   {"name": "v", "type": "number", "measures": ["sum"]},
                   {"name": "lat", "type": "number"}, {"name": "lon", "type": "number"}],
        "map": {"lat": "lat", "lon": "lon"}, "graph": {"source": "src", "target": "dst"},
        "gantt": {"start": "day", "end": "done", "label": "src"}}))
    (tmp_path / "dashboards").mkdir()
    (tmp_path / "dashboards" / "d.json").write_text(
        '{"yamlboard_dashboard": 1, "name": "D", "grid": {"columns": 3, "height": 200}, "cells": [{"report": "r"}, '
        '{"report": "r", "view": {"views": {"basic": ["Map"]}}}, {"report": "r", "view": {"views": {"basic": ["Gantt"]}}}, '
        '{"report": "r", "view": {"views": {"basic": ["Graph"]}}}]}')
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    return AppTest.from_file(str(APP), default_timeout=60)


def said(at):
    return [c.value for c in at.caption if SAID.search(c.value)]


def test_every_view_of_a_report_says_it(app, midday):
    app.session_state["r:mode:basic"] = ["Chart", "Map", "Graph", "Gantt", "Detail"]
    app.run()
    assert not app.exception and not app.error
    assert len(said(app)) == len(app.session_state["r:mode:basic"]), [c.value for c in app.caption]


def test_every_chart_of_a_dashboard_says_it_on_its_own_line(app, midday):
    app.run()
    app.switch_page("board_pages/dashboard.py").run()
    assert not app.exception and not app.error
    lines = said(app)
    assert len(lines) == 4 and all(" · as of " in line for line in lines)


def test_a_result_without_a_time_says_nothing():
    assert times.as_of(pd.DataFrame({"n": [1]}).attrs.get("read_at")) == ""
