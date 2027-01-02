"""The pages read ahead of their readers: ``prepare`` in ``board.yml`` (docs/design/fresh-data.md)."""

import json
import pickle
import shutil
import sqlite3
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from streamlit.testing.v1 import AppTest

import yamlboard
from tests.conftest import db_url
from tests.test_fresh_data import VERSION, Data
from yamlboard import board, cli, dashboards, dialects, logs, metrics, names, prepare, results, times, versions
from yamlboard.engine import TimeLimit, Workspace, engine_for
from yamlboard.region import Prepare
from yamlboard.version_query import look_failure

APP = Path(yamlboard.__file__).with_name("app.py")

# --- the list -----------------------------------------------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path):
    made = Data(tmp_path / "reports")
    (made.root / "dashboards").mkdir()
    return made


def board_yml(folder, **keys):
    (folder.root / "board.yml").write_text(yaml.safe_dump(keys))


def dashboard(folder, name, *reports, file="", **more):
    path = folder.root / "dashboards" / (file or f"{name}.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"yamlboard_dashboard": 1, "name": name, "cells": [
        r if isinstance(r, dict) else {"report": r} for r in reports], **more}))


def validate(folder, capsys):
    code = cli.main(["validate", str(folder.root)])
    said = capsys.readouterr()
    return code, said.out + said.err


def test_a_list_that_can_be_prepared(folder, capsys):
    dashboard(folder, "D", "sales")
    board_yml(folder, prepare={"dashboards": ["D"], "reports": ["sales"]})
    code, said = validate(folder, capsys)
    assert code == 0 and said.count("without a `cache`") == 2 and "prepare: dashboards: 'D': report 'sales': without" in said
    folder.datasource(version=VERSION, cache="1d")
    code, said = validate(folder, capsys)
    assert code == 0 and "prepare" not in said


@pytest.mark.parametrize(("asked", "said"), [
    ({"reports": ["sale"]}, "prepare: reports: 'sale': no such report"),
    ({"reports": ["old"]}, "prepare: reports: 'old': not active"),
    ({"dashboards": ["E"]}, "prepare: dashboards: 'E': no such dashboard"),
    ({"dashboards": ["Twin"]}, "prepare: dashboards: 'Twin': several dashboards have this name"),
    ({"pages": ["sales"]}, "prepare.pages"),
    ({"reports": ["plain"]}, "prepare: reports: 'plain': it has no `version`, nor has its datasource"),
    ({"dashboards": ["Plain"]}, "prepare: dashboards: 'Plain': none of its reports has a `version`")])
def test_validate_refuses_a_wrong_list(folder, capsys, asked, said):
    folder.report("old", active=False)
    folder.report("plain", version="off")
    dashboard(folder, "D", "sales")
    dashboard(folder, "Twin", "sales", file="a/t.json")
    dashboard(folder, "Twin", "sales", file="b/t.json")
    dashboard(folder, "Plain", "plain")
    board_yml(folder, prepare=asked)
    code, found = validate(folder, capsys)
    assert code == 1 and said in found, found


def test_the_folder_tells_two_dashboards_of_one_name(folder, capsys):
    for d in ("a", "b"):
        dashboard(folder, "Twin", "sales", file=f"{d}/t.json")
    board_yml(folder, prepare={"dashboards": ["a - Twin", "b/t.json"]})
    assert validate(folder, capsys)[0] == 0


@pytest.mark.parametrize(("more", "why"), [
    ({"parameters": [{"name": "team", "required": True}], "sql": "select region, amount from sales where region = :team"},
     "it shows nothing before a reader fills in its parameters (team is required)"),
    ({"cache": "off"}, "its `cache` is off"), ({"version": "off"}, "it has no `version`"),
    ({"sql": "select region, amount from sales where region in (:reader_regions)"}, "it binds a reader's values")])
def test_validate_warns_of_a_chart_that_is_not_prepared(folder, capsys, more, why):
    (folder.root / "access.yml").write_text("""
providers: [google]
allow: {domains: [example.com]}
reader:
  regions:
    - {values: [North], emails: [ana@example.com]}
""")
    folder.report("other", **more)
    dashboard(folder, "D", "sales", "other")
    board_yml(folder, prepare={"dashboards": ["D"]})
    code, found = validate(folder, capsys)
    assert code == 0, found
    assert f"prepare: dashboards: 'D': report 'other' is not prepared: {why}" in found, found
    assert "report 'sales' is not prepared" not in found


def test_a_chart_that_gives_the_parameters_itself_is_prepared(folder, capsys, monkeypatch):
    """The report's own page opens on dates that its rule refuses; the dashboard's dates are right."""
    old = {"sql": "select region, amount from sales where date '2026-01-15' between :since and :until", "cache": "1d", "parameters": [
        {"name": "since", "type": "date"}, {"name": "until", "type": "date"}], "ranges": [{"start": "since", "end": "until"}],
        "rules": [{"param": "until", "rule": "max", "value": "2026-01-31"}]}
    folder.report("old", **old)
    dates = {"period": "custom", "start": "2026-01-01", "end": "2026-01-31"}
    dashboard(folder, "D", "old", settings=dates)
    board_yml(folder, prepare={"dashboards": ["D"], "reports": ["old"]})
    code, found = validate(folder, capsys)
    assert code == 0 and "prepare: reports: 'old': not prepared: it shows nothing" in found and "dashboards: 'D'" not in found, found
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder.root))
    _, pages = board.pages_to_prepare(None)
    assert [(one.page, one.dashboard is not None) for one, _ in pages] == [("D", True)]
    dashboard(folder, "D", "old", {"report": "old", "settings": {"period": "last_month"}}, settings=dates)
    assert "dashboards: 'D': report 'old' is not prepared" in validate(folder, capsys)[1], "one chart of the two"
    dashboard(folder, "D", {"report": "old", "settings": dates}, variables=[{"field": "region", "values": []}])
    folder.report("old", **{**old, "result_columns": [{"name": "region", "filterable": True, "groupable": True}, {"name": "amount", "type": "integer"}]})
    found = validate(folder, capsys)[1]
    assert "its filter on 'region': the values that come from report 'old' are not prepared: " in found and "report 'old' is not prepared" not in found, found


@pytest.mark.parametrize("size", ["0", "-5", "abc", "1.5", "64MB", "9999999", "²"])
def test_a_wrong_memory_is_the_default_when_no_command_checked_it(monkeypatch, size):
    """As in Streamlit Cloud, where the entry file starts the board."""
    said = []
    monkeypatch.setenv("YAMLBOARD_RESULTS_MB", size)
    monkeypatch.setattr(logs.logging.getLogger(logs.LOGGER), "handle", lambda r: said.append(r.getMessage()))
    board._say_memory.cache_clear()
    for _ in range(2):  # a page of each of two readers
        board.settle()
    board._say_memory.cache_clear()
    assert names.megabytes(size) is None and len(said) == 1 and "64 is used" in said[0]
    assert names.megabytes(" 128 ") == 128 and names.megabytes("") is None


def test_a_joined_report_is_prepared_when_each_source_has_a_version(folder, capsys):
    source = {"datasource": "default", "sql": "select region, amount from sales"}
    folder.report("joined", sql="select * from s", cache="1d", sources={"s": source})
    board_yml(folder, prepare={"reports": ["joined"]})
    code, found = validate(folder, capsys)
    assert code == 0 and "prepare" not in found
    folder.report("joined", sql="select s.* from s join t using (region)", cache="1d", sources={"s": source, "t": {**source, "version": "off"}})
    code, found = validate(folder, capsys)
    assert code == 0 and "prepare: reports: 'joined': not prepared: its source 't' has no `version`" in found, found
    folder.report("joined", sql="select * from s", cache="1d", sources={"s": {**source, "version": "off"}})
    code, found = validate(folder, capsys)
    assert code == 1 and "prepare: reports: 'joined': it has no `version`" in found


# --- ready means ready ----------------------------------------------------------------------------------------------------

EXAMPLES = Path(__file__).parent.parent / "examples"
PACKS = ("reports", "project-activity", "dbt-runs", "embedding/reports", "streamlit-cloud/reports")


@pytest.fixture
def looks(monkeypatch, midday):
    """The board's versions, looked at by ``turn`` alone."""
    made = versions.Versions(look_failure, threads=False)
    monkeypatch.setattr(board, "VERSIONS", made)
    monkeypatch.setattr(board, "KEPT", results.Results(10**9))
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.st.cache_data.clear()
    return made


@pytest.fixture
def asked(monkeypatch):
    """Each question that reaches a database."""
    out, ran, columns = [], board.run, board.columns_for
    monkeypatch.setattr(board, "run", lambda engine, stmt: out.append(stmt.sql) or ran(engine, stmt))
    monkeypatch.setattr(board, "columns_for", lambda engine, report, params: out.append(f"columns of {report.id}") or columns(engine, report, params))
    return out


def prepared(root, looks, kind):
    """The folder's reports, or its dashboards, read ahead: the names of those that can be."""
    ws = Workspace.open(root)
    found = dashboards.load_dir(root / "dashboards")[0]
    can = [r.id for r in ws.reports.values() if r.active and prepare.why_not(r, ws.url(r)) is None]
    whole = [d.label for d in found if all(c.report in can for c in d.cells)]
    names = can if kind == "report" else whole
    every, wrong = prepare.openings(Prepare(**{f"{kind}s": names}), ws.reports, found)
    assert can and not wrong
    for one in every:
        board.versions_now(ws.url(one.report))
    looks.turn()
    for one in every:
        place = ws.url(one.report)
        board.read_ahead(one, place, board.versions_now(place))
    return names


def opened(asked, **query):
    """A page opened by a new reader, and in ``asked`` what it asked."""
    at = AppTest.from_file(str(APP), default_timeout=60)
    for k, v in query.items():
        at.session_state[k] = v
    asked.clear()
    at.run()
    if "dashboard" in query:
        asked.clear()  # the Reports page came first, on another report
        at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception, at.exception
    return at


def what_they_ask(kind, names, asked):
    left = {}
    for name in names:
        at = opened(asked, **{kind: name})
        assert not at.error, (name, [e.value for e in at.error])
        if asked:
            left[name] = list(asked)
    return left


KINDS = pytest.mark.parametrize("kind", ["report", "dashboard"])


@pytest.mark.parametrize(("pack", "kind"), [(p, k) for p in PACKS for k in ("report", "dashboard") if (p, k) != ("embedding/reports", "dashboard")])
def test_a_prepared_page_asks_nothing_when_it_opens(pack, kind, tmp_path, looks, asked, monkeypatch):
    """What keeps the pages and what is read ahead of them from drifting apart."""
    root = tmp_path / "reports"
    shutil.copytree(EXAMPLES / pack, root)
    (root / "access.yml").unlink(missing_ok=True)
    (root / "datasources.yml").write_text(yaml.safe_dump({key: {"url": "duckdb:///:memory:", "version": {"sql": "select 1 as v"}} for key in yaml.safe_load((root / "datasources.yml").read_text())}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(root))
    monkeypatch.chdir(tmp_path)
    names = prepared(root, looks, kind)
    assert asked and names
    assert not what_they_ask(kind, names, asked)


EVENTS = ("select timestamp '{day}' - to_hours(i * 5) as seen, (timestamp '{day}' - to_hours(i * 5))::date as day, 'T' || i % 3 as team, "
          "'K' || i % 7 as kind, i as n, i % 4 as weight from range(200) t(i)").format(day=f"{date.today()} 11:00")
COLUMNS = [{"name": "seen", "type": "timestamp", "filterable": True, "groupable": True, "grains": ["hour", "day", "week", "month"]},
           {"name": "day", "type": "date", "filterable": True, "groupable": True, "grains": ["day", "week", "month"]},
           {"name": "team", "filterable": True, "groupable": True}, {"name": "kind", "filterable": True, "groupable": True},
           {"name": "n", "type": "integer", "measures": ["sum", "max", "median"]}, {"name": "weight", "type": "integer"}]
RANGE = {"sql": f"select * from ({EVENTS}) e where seen between :since and :until",
         "parameters": [{"name": "since", "type": "timestamp"}, {"name": "until", "type": "timestamp"}],
         "ranges": [{"start": "since", "end": "until"}]}
TWO = [{"field": "n", "aggregation": "sum"}, {"field": "n", "aggregation": "max"}]
REPORTS = {
    "line": {**RANGE, "view": {"rows": ["seen"], "columns": ["team"], "chart": "line", "hide_partial": True}},
    "split": {"view": {"rows": ["day"], "columns": ["team"], "chart": "column", "split_first": True, "measures": TWO}},
    "both": {"view": {"rows": ["team"], "columns": ["kind"], "chart": "column", "measures": TWO}},
    "pie": {"view": {"rows": ["team"], "columns": ["kind"], "chart": "pie", "measures": TWO}},
    "cards": {**RANGE, "view": {"chart": "kpi", "measures": TWO}},
    "hour": {"view": {"rows": ["kind"], "filters": [{"field": "seen", "op": "period", "values": ["last_hour"]}]}},
    "total": {"view": {}},
    "month": {"sql": f"select * from ({EVENTS}) e where day >= :since and n >= :least and (:all or team = :team)", "view": {"rows": ["day"]},
              "parameters": [{"name": "since", "type": "date"}, {"name": "least", "type": "integer", "default": 3},
                             {"name": "all", "type": "boolean", "default": True}, {"name": "team", "default": "T1"}]},
    "links": {"graph": {"source": "team", "target": "kind"}},
    "links_as_bars": {"graph": {"source": "team", "target": "kind"}, "view": {"rows": ["kind"], "chart": "bar"}},
    "median": {"view": {"rows": ["team"], "measures": [{"field": "n", "aggregation": "median"}]}},
    "named": {"view": {"rows": ["kind"], "filters": [{"field": "team", "op": "in", "values": ["T1", "T2"]}, {"field": "seen", "op": "period", "values": ["last_day"]}]},
              "result_columns": [{**c, "choices": {"sql": "select * from (values ('T1', 'One'), ('T2', 'Two')) t(team, name)", "value": "team",
                                                   "label": "name", "search": {"name": "anywhere"}}} if c["name"] == "team" else c for c in COLUMNS]},
    "searched": {"sql": f"select * from ({EVENTS}) e where team in (:team)", "view": {"rows": ["kind"]}, "parameters": [
        {"name": "team", "required": True, "multiple": True, "default": ["T1", "T2"], "choices": {
            "sql": "select * from (values ('T1', 'One'), ('T2', 'Two'), ('T3', 'Three')) t(team, name)", "value": "team", "label": "name",
            "search": {"name": "anywhere", "team": "start"}, "min_length": 0, "limit": 2}}]},
    "small": {"datasource": "lite", "sql": "select 'T1' as team, 3 as n", "view": {"rows": ["team"]}, "result_columns": [
        {"name": "team", "groupable": True}, {"name": "n", "type": "integer"}], "translations": {"fr": {"title": "Petit"}}},
    "joined": {"view": {"rows": ["team"], "filters": [{"field": "team", "op": "in", "values": ["T1"]}]}, "sql": "select e.team, e.n + s.n as n from e join s using (team)",
               "result_columns": [{"name": "team", "groupable": True, "filterable": True}, {"name": "n", "type": "integer", "measures": ["sum"]}],
               "parameters": RANGE["parameters"], "ranges": RANGE["ranges"], "sources": {
                   "e": {"datasource": "default", "sql": RANGE["sql"]}, "s": {"datasource": "lite", "sql": "select 'T1' as team, 3 as n"}}},
    "words": {"view": {"rows": ["team"]}, "translations": {"fr": {"title": "Mots", "fields": {"team": {"label": "Equipe"}}}}}}
BOARDS = {
    "D": {"cells": [{"report": r} for r in REPORTS if r not in ("links", "small")] + [
        {"report": "links", "view": {"views": {"basic": ["Graph"]}}}, {"report": "small"}]},
    "Filtered": {"settings": {"period": "last_day", "grain": "hour", "hide_partial": True},
                 "variables": [{"field": "team", "values": ["T1"]}, {"field": "kind", "values": []}, {"field": "day", "values": []}],
                 "cells": [{"report": "line"}, {"report": "hour", "settings": {"period": "last_hour", "chart": "donut"}},
                           {"report": "both", "view": {"chart": "line", "row": "seen", "column": None, "grains": {"seen": "day"}}}, {"report": "cards"}]}}


@pytest.fixture
def every_kind(tmp_path, monkeypatch):
    root = tmp_path / "reports"
    (root / "dashboards").mkdir(parents=True)
    version = {"sql": "select 1 as v"}
    sqlite3.connect(tmp_path / "s.sqlite").close()
    (root / "datasources.yml").write_text(yaml.safe_dump({
        "default": {"url": "duckdb:///:memory:", "version": version}, "lite": {"url": f"sqlite:///{tmp_path / 's.sqlite'}", "version": version}}))
    for rid, more in REPORTS.items():
        (root / f"{rid}.yml").write_text(yaml.safe_dump({"id": rid, "title": rid, "result_columns": COLUMNS, **more,
                                                         "sql": f"select * from ({more.get('sql', EVENTS)}) o where '{rid}' <> ''"}))  # no two alike
    for name, doc in BOARDS.items():
        (root / "dashboards" / f"{name}.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": name, **doc}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(root))
    return root


@KINDS
@pytest.mark.parametrize("language", ["en", "fr"])
def test_so_does_each_kind_of_chart(every_kind, looks, asked, monkeypatch, language, kind):
    """Opened two minutes after they were read, and on a database that has no median."""
    monkeypatch.setenv("YAMLBOARD_LANGUAGE", language)
    monkeypatch.setattr(dialects.for_name("sqlite"), "default_median", False, raising=False)
    (every_kind / "board.yml").write_text("time_zone: America/New_York\nfirst_day: sunday\n")
    later, now = [1], times.now
    monkeypatch.setattr(times, "now", lambda zone=None: now(zone) + timedelta(minutes=later[0]))
    names = prepared(every_kind, looks, kind)
    assert set(names) == set(REPORTS if kind == "report" else BOARDS)
    later[0] = 3
    assert not what_they_ask(kind, names, asked)


def test_a_page_that_was_not_prepared_asks(every_kind, looks, asked):
    """The test above can fail."""
    prepared(every_kind, looks, "dashboard")
    board.KEPT.clear()
    opened(asked, dashboard="Filtered")
    assert len(asked) > 8


def test_a_report_that_binds_a_reader_is_never_read_for_nobody(folder, looks, asked):
    folder.report("own", sql="select region, amount from sales where region in (:reader_regions)")
    ws = Workspace.open(folder.root)
    one, place = prepare.Opening("own", ws.reports["own"]), ws.url(ws.reports["own"])
    board.versions_now(place)
    looks.turn()
    with pytest.raises(board.q.NotAllowed):
        board.read_ahead(one, place, board.versions_now(place))
    assert asked == [] and not board.KEPT._kept


def test_the_log_tells_what_was_prepared_from_what_was_read(folder, looks, asked, monkeypatch, caplog):
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder.root))
    caplog.set_level("INFO", "yamlboard")
    lines = []
    monkeypatch.setattr(logs.logging.getLogger("yamlboard"), "handle", lambda r: lines.append((r.getMessage(), logs.current())))
    prepared(folder.root, looks, "report")
    runs = [c for m, c in lines if m.startswith("run ")]
    assert runs and all(c == {"report": "sales", "view": "Chart", "prepared": "yes"} for c in runs)
    lines.clear()
    opened(asked, report="sales")
    served = [c for m, c in lines if "served from the cache" in m]
    assert served and not any("prepared" in c for c in served) and not asked


def test_what_is_read_ahead_lets_the_readers_go_first(folder, looks, monkeypatch):
    ws = Workspace.open(folder.root)
    place, order, on, go = ws.url(ws.reports["sales"]), [], threading.Event(), threading.Event()
    board.versions_now(place)
    looks.turn()
    known = board.versions_now(place)

    def reader():
        with board.READERS.asking(place):
            on.set()
            go.wait(5)
            order.append("reader")

    monkeypatch.setattr(board, "columns_for", lambda *a: order.append("ahead") or {"region": "region", "amount": "amount"})
    threads = [threading.Thread(target=reader)]
    threads[0].start()
    on.wait(5)
    threads.append(threading.Thread(target=lambda: board._Ahead(known, None).columns(place, "{}", {})))
    monkeypatch.setattr(board.Report, "model_validate_json", lambda text: ws.reports["sales"])
    threads[1].start()
    time.sleep(0.2)
    assert order == []
    go.set()
    for t in threads:
        t.join(5)
    assert order == ["reader", "ahead"]
    with board.READERS.asking(place):  # a board that is always read
        start = time.monotonic()
        board.READERS.first(place, 0.2)
        assert time.monotonic() - start >= 0.2


def test_a_result_that_is_not_kept_is_not_ready(folder, looks, monkeypatch):
    """Too large for the store, or pushed out by the next ones; then past the report's `cache`."""
    clock = [0.0]
    monkeypatch.setattr(board, "KEPT", results.Results(10**6, clock=lambda: clock[0]))
    ws = Workspace.open(folder.root)
    one, place = prepare.Opening("sales", ws.reports["sales"]), ws.url(ws.reports["sales"])
    board.versions_now(place)
    looks.turn()
    read = lambda: board.read_ahead(one, place, board.versions_now(place))
    there = read()
    assert there() == ""
    clock[0] = 601
    assert there() == results.OLD
    again = read()
    assert again() == there() == "", "it is the same question"
    size = board.KEPT._used
    monkeypatch.setattr(board, "KEPT", results.Results(size))
    there = read()
    assert there() == ""
    board.KEPT.get("another", {"x": 1}, 60, 0, lambda: "x" * (size // 2))
    assert there() == results.ROOM
    assert read()() == there() == ""
    board.KEPT._moved({v: k.number + 1 for v, k in board.versions_now(place).items()})
    assert there() == results.OLD, "its version is over, whatever happened to it before"
    monkeypatch.setattr(board, "KEPT", results.Results(10))
    assert read()() == results.ROOM


def test_a_card_whose_period_before_fails_is_not_ready(every_kind, looks, monkeypatch):
    """The page shows it without the change; read ahead, it is read again."""
    ws = Workspace.open(every_kind)
    one, place = prepare.Opening("cards", ws.reports["cards"]), ws.url(ws.reports["cards"])
    board.versions_now(place)
    looks.turn()
    asked, real = [], board.run

    def second(engine, stmt):
        asked.append(1)
        if len(asked) == 2:
            raise TimeLimit(1)
        return real(engine, stmt)

    monkeypatch.setattr(board, "run", second)
    with pytest.raises(TimeLimit):
        board.read_ahead(one, place, board.versions_now(place))


# --- on the board ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def started(folder, monkeypatch):
    """A board on the folder whose first page starts the preparing; ``started()`` opens it, and the fixture stops it."""
    made = versions.Versions(look_failure)
    monkeypatch.setattr(board, "VERSIONS", made)
    monkeypatch.setattr(board, "KEPT", results.Results(10**8))
    monkeypatch.setattr(board, "PREPARING", None)
    monkeypatch.setattr(prepare, "REST", 0.05)
    monkeypatch.setattr(prepare, "TICK", 0.05)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder.root))
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    stop = threading.Event()
    follow = board._follow_pages
    monkeypatch.setattr(board, "_follow_pages", lambda rounds: follow(rounds, stop))
    yield lambda: opened([])
    stop.set()
    if board.PREPARING:
        board.PREPARING.show([])
    for looker in made._lookers.values():
        looker.versions.clear()


def until(true, seconds=10):
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        time.sleep(0.02)
    assert true()


def test_the_board_reads_its_list_at_the_start_and_when_the_data_or_the_folder_changes(folder, started, asked):
    folder.report("first")
    dashboard(folder, "D", "sales")
    started()
    assert board.PREPARING is None, "no list, no thread"
    board_yml(folder, prepare={"reports": ["sales"]})
    started()
    until(lambda: board.PREPARING and board.PREPARING.figures() == {"default": (1, 0)})
    assert not what_they_ask("report", ["sales"], asked)
    folder.load(100)
    until(lambda: board.PREPARING.figures()["default"][0] >= 2)
    assert not what_they_ask("report", ["sales"], asked)
    board_yml(folder, prepare={"reports": ["sales"], "dashboards": ["D"]})
    until(lambda: board.PREPARING.figures()["default"][0] >= 3)
    assert not what_they_ask("dashboard", ["D"], asked)


def test_a_new_version_wakes_the_rounds_at_once(folder, started, monkeypatch):
    board_yml(folder, prepare={"reports": ["sales"]})
    started()
    until(lambda: board.PREPARING and board.PREPARING.figures() == {"default": (1, 0)})
    monkeypatch.setattr(prepare, "TICK", 60)
    time.sleep(0.3)  # the wait that has begun is the short one
    folder.load(100)
    until(lambda: board.PREPARING.figures()["default"][0] >= 2)


def test_a_folder_that_breaks_keeps_what_there_was(folder, started, caplog):
    board_yml(folder, prepare={"reports": ["sales"]})
    started()
    until(lambda: board.PREPARING and board.PREPARING.figures() == {"default": (1, 0)})
    (folder.root / "board.yml").write_text("prepare: [")
    time.sleep(0.3)
    folder.load(7)
    until(lambda: board.PREPARING.figures()["default"][0] >= 2)


def test_a_deployed_copy_is_read_again_with_each_version_of_it(folder, monkeypatch):
    board_yml(folder, prepare={"reports": ["sales"]})
    copies = [board.deployed.Version(folder.root, "same", False) for _ in range(2)]
    monkeypatch.setattr(board.deployed, "on", lambda: True)
    monkeypatch.setattr(board.deployed, "follower", lambda: SimpleNamespace(current=lambda: copies[0]))
    monkeypatch.delenv("YAMLBOARD_DATASOURCES", raising=False)
    seen, pages = board.pages_to_prepare(None)
    assert seen is copies[0] and [one.page for one, _ in pages] == ["sales"]
    assert board.pages_to_prepare(seen) is None
    copies.pop(0)
    assert board.pages_to_prepare(seen)[0] is copies[0]


def test_the_metrics_count_the_rounds_by_datasource(monkeypatch):
    monkeypatch.setattr(board, "PREPARING", SimpleNamespace(figures=lambda: {"default": (5, 2)}))
    said = metrics.render()
    assert 'yamlboard_prepare_rounds_total{datasource="default",outcome="ok"} 3' in said
    assert 'yamlboard_prepare_rounds_total{datasource="default",outcome="not_ready"} 2' in said


@pytest.mark.parametrize(("size", "fine"), [("128", True), ("", True), ("0", False), ("64MB", False), ("-1", False)])
def test_the_memory_of_the_results_is_a_number_of_megabytes(folder, monkeypatch, size, fine):
    monkeypatch.setenv("YAMLBOARD_RESULTS_MB", size)
    monkeypatch.setattr(cli, "_call", lambda cmd, env: 0)
    if fine:
        assert cli.main(["run", str(folder.root)]) == 0
    else:
        with pytest.raises(SystemExit, match="a number of megabytes"):
            cli.main(["run", str(folder.root)])


def test_the_command_starts_it_before_anybody_opens_a_page(folder, monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    assert cli.main(["run", str(folder.root)]) == 0
    assert "YAMLBOARD_PREPARE" not in seen["env"]
    board_yml(folder, prepare={"reports": ["sales"]})
    assert cli.main(["run", str(folder.root)]) == 0
    assert seen["env"]["YAMLBOARD_PREPARE"] == "1" and seen["cmd"][1:4] == ["-m", "yamlboard", "streamlit"]
    board_yml(folder)
    monkeypatch.setenv("YAMLBOARD_PREPARE", "1")
    assert cli.main(["run", str(folder.root)]) == 0
    assert "YAMLBOARD_PREPARE" not in seen["env"], "from the folder, whatever the shell says"


# --- on a server ----------------------------------------------------------------------------------------------------------

ON_A_SERVER = pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.db(n)) for n in ("postgres", "mariadb")])


@ON_A_SERVER
def test_new_data_on_a_server_is_read_and_its_page_asks_nothing(name, folder, started, asked):
    url = db_url(name)

    def write(*statements):
        with engine_for(url).connect() as con:
            for s in statements:
                con.exec_driver_sql(s)
            con.commit()

    write("drop table if exists yb_prepare", "create table yb_prepare (region varchar(20), amount integer)", "insert into yb_prepare values ('North', 1)")
    try:
        folder.datasource(url=url, cache="1d", timeout="10s", version={"sql": "select count(*) as n, sum(amount) as total from yb_prepare", "every": "1s"})
        folder.report("sales", sql="select region, amount from yb_prepare")
        board_yml(folder, prepare={"reports": ["sales"]})
        started()
        until(lambda: board.PREPARING and board.PREPARING.figures() == {"default": (1, 0)})
        assert asked and not what_they_ask("report", ["sales"], asked)
        write("insert into yb_prepare values ('South', 41)")
        until(lambda: board.PREPARING.figures() == {"default": (2, 0)})
        assert asked and not what_they_ask("report", ["sales"], asked)
        kept = [pickle.loads(x.data) for x in board.KEPT._kept.values()]
        assert [int(df["count"].sum()) for df in kept if "count" in df] == [2], "the new rows, and the old ones are gone"
    finally:
        write("drop table yb_prepare")


@ON_A_SERVER
def test_a_query_that_hangs_ends_with_its_timeout_and_stops_no_other_datasource(name, folder, started, asked):
    sleep = "pg_sleep(20)::text" if name == "postgres" else "sleep(20)"
    (folder.root / "datasources.yml").write_text(yaml.safe_dump({
        "default": {"url": f"duckdb:///{folder.file}", "version": VERSION},
        "server": {"url": db_url(name), "timeout": "3s", "version": {"sql": "select 1 as v", "every": "1s"}}}))
    folder.report("waits", datasource="server", sql=f"select {sleep} as region, 1 as amount")
    board_yml(folder, prepare={"reports": ["waits", "sales"]})
    started()
    until(lambda: board.PREPARING and board.PREPARING.figures().get("default") == (1, 0))
    assert board.PREPARING.figures()["server"] == (0, 0), "it still waits"
    until(lambda: board.PREPARING.figures()["server"][1] >= 1)
