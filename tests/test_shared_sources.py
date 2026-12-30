"""``sources: shared``: the sources of ``snippets/sources.yml``, for every report of the folder that asks for them."""

import json
import re
import sqlite3
from pathlib import Path

import pytest
import yaml

from yamlboard import alerts, board, cli, engine, sources, yaml_edit
from yamlboard import query as q
from yamlboard import report_forms as forms
from yamlboard.engine import Workspace, run
from yamlboard.schema import ReportError, load_report, parse_report
from yamlboard.snippets import SOURCES, shared

SRC = Path(__file__).parents[1] / "src" / "yamlboard"
SHARED = {"tickets": {"datasource": "desk", "sql": "select id, region, day from ticket", "types": {"day": "date"}},
          "logged": {"datasource": "desk", "sql": "select ticket_id, hours from entry"}}
OWN = {"tickets": {"datasource": "desk", "sql": "select id, region, day from ticket where region in (:reader_regions)"}}


@pytest.fixture(autouse=True)
def fresh():
    sources.forget()
    board.st.cache_data.clear()
    board.st.cache_resource.clear()
    yield
    sources.forget()


@pytest.fixture
def folder(tmp_path):
    with sqlite3.connect(tmp_path / "desk.db") as con:
        con.execute("create table ticket (id integer, region text, day text)")
        con.executemany("insert into ticket values (?, ?, ?)",
                        [(i, "North" if i % 3 else "South", f"2026-01-{1 + i:02}") for i in range(9)])
        con.execute("create table entry (ticket_id integer, hours real)")
        con.executemany("insert into entry values (?, ?)", [(i % 9, 1.5) for i in range(18)])
    con.close()
    (tmp_path / "datasources.yml").write_text(f"desk: sqlite:///{tmp_path}/desk.db\n")
    (tmp_path / "snippets").mkdir()
    share(tmp_path, SHARED)
    report(tmp_path, "count", "select region, count(*) as n from tickets group by region")
    report(tmp_path, "hours", "select t.region, sum(l.hours) as n from logged l join tickets t on t.id = l.ticket_id group by 1")
    return tmp_path


def share(folder, content):
    (folder / SOURCES).write_text(content if isinstance(content, str) else yaml.safe_dump(content, sort_keys=False))


def document(rid, sql, **over) -> dict:
    return {"id": rid, "title": rid, "sources": "shared", "sql": sql,
            "result_columns": [{"name": "region", "groupable": True, "filterable": True},
                               {"name": "n", "type": "number", "measures": ["sum"]}],
            "view": {"rows": ["region"], "measures": [{"field": "n", "aggregation": "sum"}], "chart": "bar"}, **over}


def report(folder, rid, sql, **over):
    (folder / f"{rid}.yml").write_text(yaml.safe_dump(document(rid, sql, **over), sort_keys=False))


def place(folder, rid="count", **readers):
    ws = Workspace.open(folder)
    assert not ws.errors
    return q.place(ws.reports[rid], ws.url(ws.reports[rid]), q.reader_params(readers))


def rows(at) -> dict:
    df = run(sources.engine_at(at), q.Statement("select region, count(*) as n from tickets group by 1", {}))
    return dict(zip(df["region"], df["n"], strict=True))


@pytest.fixture
def loads(monkeypatch):
    """The sources loaded, by name, in order."""
    seen, load = [], sources._load_source
    monkeypatch.setattr(sources, "_load_source", lambda s, notes: seen.append(s.name) or load(s, notes))
    return seen


# --- the same as sources of its own --------------------------------------------------------------------------------

def test_a_report_is_the_one_that_lists_the_same_sources(folder):
    mine = load_report(folder / "count.yml")
    own = parse_report(yaml.safe_dump(document("count", mine.sql, sources=SHARED), sort_keys=False), "r")
    assert mine == own
    assert place(folder).key == q.place(own, Workspace.open(folder).url(own), {}).key


def test_reports_share_one_load_of_every_source(folder, loads):
    assert rows(place(folder)) == rows(place(folder, "hours")) == {"North": 6, "South": 3}
    assert loads == ["tickets", "logged"]   # `count` does not read `logged`: it is loaded all the same


def test_the_cells_of_a_dashboard_share_one_load(folder, loads, monkeypatch):
    from streamlit.testing.v1 import AppTest

    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps(
        {"yamlboard_dashboard": 1, "name": "D", "cells": [{"report": "count"}, {"report": "hours"}]}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    at = AppTest.from_file(str(SRC / "app.py"), default_timeout=60)
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error
    assert loads == ["tickets", "logged"]


def test_a_limit_of_a_shared_source_holds(folder):
    share(folder, SHARED | {"tickets": SHARED["tickets"] | {"max_rows": 5}})
    with pytest.raises(engine.SourceError, match="'tickets'.*5 rows"):
        rows(place(folder))


def test_a_shared_source_calls_the_folder_s_snippets_and_binds_a_parameter(folder):
    (folder / "snippets" / "recent.sql").write_text("day >= :since")
    share(folder, SHARED | {"tickets": {"datasource": "desk", "sql": "select id, region from ticket where {{ snippet('recent') }}"}})
    ws = Workspace.open(folder)
    assert "undeclared parameters: since" in ws.errors[str(folder / "count.yml")]   # that report's own mistake
    for rid in ("count", "hours"):
        report(folder, rid, "select region, 1 as n from tickets", parameters=[{"name": "since", "type": "date"}])
    ws = Workspace.open(folder)
    r = ws.reports["count"]
    assert sum(rows(q.place(r, ws.url(r), {"since": "2026-01-07"})).values()) == 3


# --- a reader's own rows -------------------------------------------------------------------------------------------

def test_a_reader_value_in_a_shared_source_is_refused_without_the_reader(folder, capsys):
    share(folder, OWN)
    report(folder, "hours", "select region, 1 as n from tickets")
    ws = Workspace.open(folder)
    r = ws.reports["count"]
    assert r.reader_values == ["regions"]
    with pytest.raises(q.NotAllowed):
        q.place(r, ws.url(r), {})
    assert cli.main(["validate", str(folder)]) == 1   # nobody signs in: the board refuses it
    assert "binds reader values (regions)" in capsys.readouterr().err


def test_two_readers_never_share_the_rows_of_a_shared_source(folder, loads, monkeypatch):
    share(folder, OWN)
    report(folder, "hours", "select region, 1 as n from tickets")
    monkeypatch.setattr(board.st, "session_state", {})
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    for _ in range(2):
        for region, n in (("North", 6), ("South", 3)):
            for rid in ("count", "hours"):
                at = place(folder, rid, regions=(region,))
                assert rows(at) == {region: n}
                got = board.fetch(at, "select distinct region from tickets", {}, 60)
                assert got["region"].tolist() == [region]
    assert loads == ["tickets"] * 4   # a reader's, once without a cache and once for the board's, for both reports
    assert rows(place(folder, regions=())) == {}


# --- mistakes ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("content", "message"), [
    ("tickets: [", "invalid YAML"),
    ("", "it is empty"),
    ("- tickets", "expected the sources by table name"),
    ({"sources": SHARED}, "write the table names at the top level"),
    ({"tickets": {"sql": "select 1"}}, "tickets.datasource"),
    ({"tickets": "desk"}, "tickets: "),
    ({"my table": {"datasource": "desk", "sql": "select 1"}}, "not a table name"),
    ({"tickets": {"datasource": "desk", "sql": "select {{ snippet('nope') }}"}}, "no snippet 'nope'"),
    ({"tickets": {"datasource": "nowhere", "sql": "select 1"}}, "unknown datasource 'nowhere' (source 'tickets')"),
])
def test_a_mistake_in_the_file_is_said_once_and_names_it(folder, capsys, content, message):
    share(folder, content)
    report(folder, "alone", "select 'x' as region, 1 as n", sources={"t": SHARED["logged"]})
    ws = Workspace.open(folder)
    assert list(ws.errors) == [str(folder / SOURCES)] and list(ws.reports) == ["alone"]
    said = ws.errors[str(folder / SOURCES)]
    assert message in said and str(folder / SOURCES) in said
    assert re.search(r"not loaded without it: count(\.yml)?, hours(\.yml)?\)", said)
    assert cli.main(["validate", str(folder)]) == 1
    err = capsys.readouterr().err
    assert err.count(message) == 1 and err.count("error  ") == 1


def test_no_file_and_a_report_of_that_name(folder):
    (folder / SOURCES).unlink()
    ws = Workspace.open(folder)
    assert set(ws.errors) == {str(folder / "count.yml"), str(folder / "hours.yml")}
    assert f"there is none in {folder}" in ws.errors[str(folder / "count.yml")]
    # a report there before this existed stays one
    share(folder, document("old", "select 'x' as region, 1 as n", sources={"t": SHARED["logged"]}))
    ws = Workspace.open(folder)
    assert list(ws.reports) == ["old"] and "that file is a report" in ws.errors[str(folder / "count.yml")]


def test_a_source_may_be_named_sql(folder):
    share(folder, SHARED | {"sql": SHARED["logged"]})
    assert not Workspace.open(folder).errors


@pytest.mark.parametrize(("over", "message"), [
    ({"sources": "all"}, "neither tables by name nor the word shared"),
    ({"datasource": "desk"}, "datasource and sources"),
])
def test_a_wrong_report(folder, over, message):
    report(folder, "count", "select 1", **over)
    with pytest.raises(ReportError, match=message):
        load_report(folder / "count.yml")


# --- the commands, the editor, the pages that open a report alone --------------------------------------------------

def test_the_commands_read_them(folder, capsys):
    report(folder, "count", "select region, count(*) as n from tickets group by region", tests=[{"not_null": ["region"]}])
    for command in ("validate", "check", "test"):
        assert cli.main([command, str(folder)]) == 0, capsys.readouterr()
    capsys.readouterr()
    assert cli.main(["sql", str(folder / "count.yml")]) == 0
    out = capsys.readouterr().out
    assert "-- source tickets, on the datasource desk" in out and "-- source logged" in out


def test_what_a_shared_source_warns_about_is_said_once(folder, capsys, monkeypatch):
    monkeypatch.setattr(sources, "notes_of", lambda e: ["source 'tickets': look at its paging"])
    for command in ("check", "test"):
        report(folder, "count", "select region, 1 as n from tickets", tests=[{"not_null": ["region"]}])
        assert cli.main([command, str(folder)]) == 0
        err = capsys.readouterr().err
        assert err.count("look at its paging") == 1 and f"{SOURCES}: source 'tickets'" in err
    report(folder, "alone", "select region, 1 as n from t", sources={"t": SHARED["tickets"]})
    assert cli.main(["check", str(folder)]) == 0
    assert "report 'alone': source 'tickets': look at its paging" in capsys.readouterr().err


def test_an_alert_reads_them(folder):
    report(folder, "count", "select region, count(*) as n from tickets group by region", alerts=[
        {"name": "Many", "measure": {"field": "n", "aggregation": "sum"}, "when": {"above": 5}, "notify": ["ops"]}])
    ws = Workspace.open(folder)
    r = ws.reports["count"]
    found = alerts.evaluate(r, r.alerts[0], ws.url(r), {})
    assert len(found) == 1


def test_the_editor_writes_back_the_word_and_not_the_sources(folder, monkeypatch):
    from streamlit.testing.v1 import AppTest

    text = (folder / "count.yml").read_text()
    new = yaml_edit.rewrite(text, forms.load(text) | {"title": "Tickets"})
    assert yaml.safe_load(new) == yaml.safe_load(text) | {"title": "Tickets"}
    assert set(forms.without_view(forms.load(text), shared(folder)).sources) == set(SHARED)

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    at = AppTest.from_file(str(SRC / "app.py"), default_timeout=60)
    at.session_state["report"] = "count"
    at.run()
    at.button(key="yb:edit_open").click().run()
    assert not at.exception and not at.error
    area = next(t for t in at.text_area if t.label == "YAML")
    area.input(area.value.replace("title: count", "title: Tickets"))
    at.button(key="yb:edit_save").click().run()
    assert not at.exception and not at.error
    saved = (folder / "count.yml").read_text()
    assert "title: Tickets" in saved and "sources: shared" in saved and "datasource" not in saved


def test_a_report_open_without_its_folder_says_so(folder):
    from streamlit.testing.v1 import AppTest

    text = (folder / "count.yml").read_text()
    with pytest.raises(ReportError, match="open on its own, without its folder"):
        parse_report(text)

    def page(text):   # the dev app's and lite's
        import streamlit as st

        from yamlboard import board, report_page
        for k, v in {"yaml_text": text, "yaml_version": 0, "tested_params": {}}.items():
            st.session_state.setdefault(k, v)
        report_page.draw(lambda t: None, lambda r, t: None, "duckdb", board.SOURCE, lambda: None, "x")

    at = AppTest.from_function(page, args=(text,)).run()
    assert not at.exception
    assert any("without its folder" in e.value for e in at.error)
