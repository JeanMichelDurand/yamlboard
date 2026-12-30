"""A column declared a number that holds a text: the page, a dashboard, the exports, the alerts and ``yamlboard check``
name it, never its value, and what does not need it goes on."""

import json
import logging
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
import yaml
from streamlit.testing.v1 import AppTest

import yamlboard
from yamlboard import alerts, export_cmd, settings
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dashboard_figures import Reads, panels, seen_by
from yamlboard.dashboards import load as load_dashboard
from yamlboard.engine import Workspace
from yamlboard.schema import Aggregation, CustomAggregation, Report

APP = Path(yamlboard.__file__).with_name("app.py")
# SQLite keeps a text in any column, and max() ranks it over every number.
SQL = ("select 'north' as region, 1 as amount, 2 as fine, '2026-01-05' as day, 48.8 as lat, 2.3 as lon "
       "union all select 'south', 'zorro', 3, '2026-01-06', 43.3, 5.4 "
       "union all select 'south', 5, 4, '2026-01-07', 43.4, 5.5")
FIELDS = [{"name": "region", "filterable": True, "groupable": True},
          {"name": "amount", "type": "number", "filterable": True, "measures": ["max", "sum"]},
          {"name": "fine", "type": "integer", "measures": ["max", "sum"]},
          {"name": "day", "type": "date", "groupable": True, "grains": ["day"]},
          {"name": "lat", "type": "number"}, {"name": "lon", "type": "number"}]
CELLS = {"lat": "lat", "lon": "lon", "mode": "aggregate"}
AMOUNT, FINE = {"field": "amount", "aggregation": "max"}, {"field": "fine", "aggregation": "max"}
SAID = "the field 'amount' is declared `type: number`, but its column holds a value that is not a number"


def folder(tmp_path, view, sql=SQL, **more):
    (tmp_path / "datasources.yml").write_text('default: "sqlite://"', encoding="utf-8")
    (tmp_path / "bad.yml").write_text(yaml.safe_dump({
        "id": "bad", "title": "Bad", "sql": sql, "fields": FIELDS, "view": view, **more}), encoding="utf-8")
    return tmp_path


def page(monkeypatch, path, **params):
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(path))
    at = AppTest.from_file(str(APP), default_timeout=60)
    for k, v in {"report": "Bad", **params}.items():
        at.query_params[k] = v
    at.session_state["advanced"] = True
    return at.run()


def named(at):
    """The page did not crash, and named the column alone."""
    assert not at.exception, at.exception[0].stack_trace
    assert len(at.error) == 1 and SAID in at.error[0].value and "zorro" not in at.error[0].value
    assert "type: string" in at.error[0].value  # what to change
    return at


def modes(at, *picked):
    return at.segmented_control(key="bad:mode:advanced").set_value(list(picked)).run()


VIEWS = {
    "chart": {"rows": ["region"], "measures": [AMOUNT], "chart": "bar"},
    "split": {"rows": ["region"], "columns": ["day"], "measures": [AMOUNT], "chart": "column-stacked"},
    "total": {"measures": [AMOUNT], "chart": "bar"},
    "card": {"measures": [AMOUNT, FINE], "chart": "kpi"},
    "beside a split": {"rows": ["region"], "columns": ["day"], "measures": [FINE, AMOUNT], "chart": "column",
                       "split_first": True},
}


@pytest.mark.parametrize("engine", ["vega", "plotly"])
@pytest.mark.parametrize("view", VIEWS.values(), ids=VIEWS)
def test_the_page_names_the_column_and_shows_the_rows(monkeypatch, tmp_path, view, engine):
    monkeypatch.setenv("YAMLBOARD_CHARTS", engine)
    at = named(page(monkeypatch, folder(tmp_path, view)))
    for picked in (["Pivot", "Detail"], ["Detail", "Chart"]):
        named(modes(at, *picked))
        assert "3 rows found" in [c.value for c in at.caption]  # the detail, with the text in its cell


def test_another_measure_is_drawn(monkeypatch, tmp_path):
    at = named(page(monkeypatch, folder(tmp_path, VIEWS["chart"])))
    at.multiselect(key="bad:measures").set_value(["max_fine"]).run()
    assert not at.exception and not at.error


GROUPED = [{**f, "groupable": True} if f["name"] == "amount" else f for f in FIELDS]


@pytest.mark.parametrize("engine", ["vega", "plotly"])
@pytest.mark.parametrize("view", [
    {"rows": ["region"], "columns": ["amount"], "measures": [FINE], "chart": "column"},
    {"rows": ["amount"], "measures": [{"field": "fine", "aggregation": "sum"}], "chart": "pie"},
    {"rows": ["amount"], "columns": ["region"], "measures": [FINE, {"field": "*"}], "chart": "column", "split_first": True},
], ids=["split by it", "its slices", "its rows, split"])
def test_groups_that_have_no_order(monkeypatch, tmp_path, view, engine):
    monkeypatch.setenv("YAMLBOARD_CHARTS", engine)
    at = named(page(monkeypatch, folder(tmp_path, view, fields=GROUPED)))
    at = modes(at, "Pivot")
    if view.get("split_first"):  # its table is in the order of its rows too
        named(at)
    else:  # the values as they are
        assert not at.exception and not at.error


def test_check_warns_of_such_groups(tmp_path, capsys):
    folder(tmp_path, {"rows": ["amount"], "measures": [FINE]}, fields=GROUPED)
    assert main(["check", str(tmp_path)]) == 0
    out = "".join(capsys.readouterr())
    assert f"warn   report 'bad': {SAID}" in out and "zorro" not in out


def test_the_map_and_the_graph(monkeypatch, tmp_path):
    folder(tmp_path, VIEWS["chart"], map=CELLS,
           graph={"source": "region", "target": "day"})
    at = page(monkeypatch, tmp_path)
    for picked in ("Map", "Graph"):
        named(modes(at, picked))


def test_the_other_charts_of_a_dashboard_are_drawn(monkeypatch, tmp_path):
    folder(tmp_path, VIEWS["chart"], map=CELLS,
           graph={"source": "region", "target": "day"})
    fine = {**yaml.safe_load((tmp_path / "bad.yml").read_text(encoding="utf-8")), "id": "good", "title": "Good",
            "view": {"measures": [FINE], "chart": "kpi"}}
    (tmp_path / "good.yml").write_text(yaml.safe_dump(fine), encoding="utf-8")
    (tmp_path / "dashboards").mkdir()
    cells = [{"report": "bad", "view": v} for v in (
        {}, {"views": {"basic": ["Map"]}}, {"views": {"basic": ["Graph"]}}, {"chart": "kpi"})]
    (tmp_path / "dashboards" / "d.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "D", "cells": [*cells, {"report": "good"}]}), encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception, at.exception[0].stack_trace
    assert len(at.error) == len(cells) and all(SAID in e.value and "zorro" not in e.value for e in at.error)
    assert [m.value for m in at.metric] == ["4"]


def test_the_period_before_leaves_the_card_alone(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(logging.getLogger("yamlboard"), "propagate", True)
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-01-07")
    params = [{"name": n, "type": "date", "required": True} for n in ("a", "b")]
    folder(tmp_path, {"measures": [AMOUNT], "chart": "kpi"}, parameters=params,
           ranges=[{"start": "a", "end": "b", "field": "day"}])
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["bad:period:a"], day = settings.CUSTOM, date(2026, 1, 7)
    at.session_state["bad:range:a"] = (day, day)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    at.run()
    assert not at.exception and not at.error
    assert [m.value for m in at.metric] == ["5"]
    said = [c.value for c in at.caption if "No comparison" in c.value]
    assert len(said) == 1 and "holds a value that is not a number" in said[0] and "zorro" not in said[0]
    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING" and "no comparison" in r.getMessage()]
    assert warned and SAID in warned[0] and "zorro" not in warned[0]


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_the_exports(tmp_path, fmt):
    folder(tmp_path, VIEWS["chart"])
    out = tmp_path / f"out.{fmt}"
    code, text = export_cmd.export_report(str(tmp_path), "bad", view="aggregate", fmt=fmt, out=str(out))
    assert code == export_cmd.USAGE and SAID in text and "zorro" not in text and not out.exists()
    code, text = export_cmd.export_report(str(tmp_path), "bad", view="detail", fmt=fmt, out=str(out))
    assert (code, text) == (export_cmd.OK, "") and out.stat().st_size  # the rows as they are


def test_an_alert(tmp_path):
    alert = {"name": "high", "measure": AMOUNT, "when": {"above": 3}, "notify": ["ops"]}
    ws = Workspace.open(str(folder(tmp_path, VIEWS["chart"], alerts=[alert])))
    report = ws.reports["bad"]
    with pytest.raises(q.ColumnMismatch) as e:
        alerts.evaluate(report, report.alerts[0], ws.url(report), {})
    assert SAID in str(e.value) and "zorro" not in str(e.value) and e.value.__cause__ is None


def test_check_reports_it(tmp_path, capsys):
    folder(tmp_path, VIEWS["chart"])
    assert main(["check", str(tmp_path)]) == 1
    out = "".join(capsys.readouterr())
    assert f"report 'bad': {SAID}" in out and "zorro" not in out and out.count("report 'bad'") == 1
    assert main(["check", str(tmp_path), "--probe-only"]) == 0  # reads no row


def test_check_takes_numbers_written_as_text(tmp_path, capsys):
    folder(tmp_path, VIEWS["chart"], sql=SQL.replace("zorro", "12.5"))
    assert main(["check", str(tmp_path)]) == 0


def test_the_conversion():
    fields = [*FIELDS, {"name": "score", "type": "number", "measures": ["last"]}]
    r = Report.model_validate({"id": "r", "title": "R", "sql": "select 1", "fields": fields,
                               "aggregations": {"last": {"function": "last", "fields": ["score"]}}})
    most = q.Measure("amount", Aggregation.MAX)
    out = q.numbers(r, pd.DataFrame({"max_amount": ["2", None, Decimal("1.5")], "region": ["a", "b", "c"]}),
                    [most, q.Measure()])
    assert out["max_amount"].dtype == float and out["region"].tolist() == ["a", "b", "c"]
    with pytest.raises(q.ColumnMismatch, match="the field 'amount' is declared") as e:
        q.numbers(r, pd.DataFrame({"yb_m": [b"zorro"]}), [most], ["yb_m"])  # any other value than a number
    assert "zorro" not in str(e.value)
    with pytest.raises(q.ColumnMismatch, match=r"`aggregations.last` \(last\) returned a value .* on 'score'"):
        q.numbers(r, pd.DataFrame({"last_score": ["zorro"]}), [q.Measure("score", CustomAggregation("last"))])


@pytest.mark.parametrize("view", VIEWS.values(), ids=VIEWS)
def test_an_emailed_dashboard_says_which_chart_and_logs_the_column_never_the_value(tmp_path, caplog, view):
    folder(tmp_path, view)
    (tmp_path / "good.yml").write_text(yaml.safe_dump({
        "id": "good", "title": "Good", "sql": SQL, "fields": FIELDS,
        "view": {"rows": ["region"], "measures": [FINE], "chart": "column"}}), encoding="utf-8")
    ws = Workspace.open(tmp_path)
    d = seen_by(load_dashboard(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": [
        {"report": "bad"}, {"report": "good"}]})), ws, ())
    bad, good = panels(d, ws, {}, Reads())
    assert bad.failed and bad.note == "This chart cannot be shown." and good.rows and not good.failed
    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]  # a run's SQL is there too, as INFO
    assert len(warned) == 1 and SAID in warned[0] and "zorro" not in warned[0]


def test_an_emailed_chart_that_breaks_on_a_date_logs_where_never_the_value(tmp_path, caplog):
    """SQLite keeps days and timestamps in one column: pandas quotes the one it cannot read."""
    days = ["2026-01-03", "2026-02-03 10:17:42", "2026-03-04", "2026-05-03"]
    (tmp_path / "datasources.yml").write_text(f"default: sqlite:///{tmp_path}/d.db\n", encoding="utf-8")
    with sqlite3.connect(tmp_path / "d.db") as con:
        con.execute("CREATE TABLE t (own TEXT, day TEXT, amount INTEGER)")
        con.executemany("INSERT INTO t VALUES ('zorro', ?, 1)", [(d,) for d in days])
    con.close()
    (tmp_path / "r.yml").write_text(yaml.safe_dump({
        "id": "r", "title": "R", "sql": "SELECT * FROM t WHERE own IN (:reader_groups)",
        "fields": [{"name": "day", "type": "date", "groupable": True, "grains": ["month"]},
                   {"name": "amount", "type": "integer", "measures": ["max"]}],
        "view": {"rows": [{"field": "day", "grain": "month"}], "measures": [AMOUNT], "chart": "column",
                 "hide_partial": True}}), encoding="utf-8")
    ws = Workspace.open(tmp_path)
    d = load_dashboard(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": [{"report": "r"}]}))
    (panel,) = panels(d, ws, {"groups": ("zorro",), "email": ()}, Reads())
    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert panel.failed and len(warned) == 1 and "ValueError at query.py:" in warned[0], (panel, warned)
    assert "10:17" not in warned[0] and "zorro" not in warned[0]


@pytest.mark.parametrize(("url", "sources", "said"), [
    ("nosuch://db/x", None, "nosuch"),
    ("nosuch://db/x", {"a": {"datasource": "default", "sql": "select 1 as amount", "types": {"amount": "integer"}}}, "source 'a'"),
    ("duckdb:///${YB_NOT_SET}", {"a": {"datasource": "default", "sql": "select 1 as amount", "types": {"amount": "integer"}}}, "YB_NOT_SET"),
])
def test_the_log_of_an_emailed_chart_says_why_its_datasource_is_not_opened(tmp_path, caplog, url, sources, said):
    (tmp_path / "datasources.yml").write_text(f"default: {url}\n", encoding="utf-8")
    raw = {"id": "r", "title": "R", "fields": [{"name": "amount", "type": "integer", "measures": ["max"]}],
           "sql": "select * from a", "view": {"measures": [AMOUNT], "chart": "kpi"}}
    (tmp_path / "r.yml").write_text(yaml.safe_dump(raw | ({"sources": sources} if sources else {})), encoding="utf-8")
    d = load_dashboard(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": [{"report": "r"}]}))
    (panel,) = panels(d, Workspace.open(tmp_path), {}, Reads())
    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert panel.failed and said not in panel.note and said in warned[-1], (panel, warned)
