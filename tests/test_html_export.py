"""The HTML export: one file with a report's chart and numbers, that asks nothing of any host, runs nothing but its own
scripts, and holds only what its reader may see."""

import json
import os
import re
from base64 import b64encode
from dataclasses import replace
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path

import duckdb
import pandas as pd
import pytest
import yaml

from tests.test_access import ACCESS_YML
from yamlboard import (
    audit,
    charts,
    dashboard_figures,
    dashboards,
    export,
    html_dashboard,
    html_file,
    html_report,
    i18n,
    report_view,
)
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.engine import Workspace
from yamlboard.html_file import Card, Number, Page, Table
from yamlboard.schema import Aggregation, ChartFormat, ChartType, Grain, Report

NASTY = ["</script><script>window.pwned=1</script>", '<img src=x onerror="window.pwned=2">', '=HYPERLINK("http://evil.example")',
         "a\u2028b \"quoted\" & 'single'", "<!-- <script>", None]
YAML = {
    "id": "r", "title": "T </title><script>window.pwned=3</script>", "datasource": "secret_source",
    "sql": "select * from hush_hush where v <> :skip and d between :a and :b",
    "parameters": [{"name": "skip", "label": "Left out", "default": "zz"}, {"name": "a", "type": "date", "label": "From"},
                   {"name": "b", "type": "date", "label": "To"}],
    "ranges": [{"start": "a", "end": "b"}],
    "fields": [{"name": "d", "type": "date", "label": "Day", "filterable": True, "groupable": True, "grains": "all"},
               {"name": "v", "label": "V <b>", "filterable": True, "groupable": True},
               {"name": "n", "type": "number", "label": "N", "measures": ["avg", "sum"]},
               {"name": "private", "visible": False}],
    "view": {"rows": ["d"], "grains": {"d": "month"}, "columns": ["v"], "chart": "column-stacked", "split_first": True,
             "measures": [{"field": "*"}, {"field": "n", "aggregation": "avg", "axis": "secondary"}],
             "filters": [{"field": "v", "op": "not_contains", "values": ["</dd><script>window.pwned=4</script>"]}]},
}
PARAMS = ["-p", "a=2026-01-01", "-p", "b=2026-03-31"]


class Parsed(HTMLParser):
    """The page's elements, their attributes and texts, as a browser reads them."""

    def __init__(self, text):
        super().__init__()
        self.tags, self.texts, self.scripts, self._in = [], [], [], None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self._in = tag

    def handle_endtag(self, tag):
        self._in = None

    def handle_data(self, data):
        (self.scripts if self._in == "script" else self.texts).append(data)

    def all(self, tag):
        return [a for t, a in self.tags if t == tag]


@pytest.fixture
def folder(tmp_path):
    path = str(tmp_path / "w.duckdb")
    with duckdb.connect(path) as con:
        con.execute("create table hush_hush(d date, v text, n double, private text)")
        con.executemany("insert into hush_hush values (?, ?, ?, ?)",
                        [(f"2026-0{1 + 2 * (i % 2)}-05", v, i + 0.5, f"PRIVATE{i}") for i, v in enumerate(NASTY * 2 + ["plain"])])
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"secret_source": f"duckdb:///{path}"}))
    write(tmp_path)
    return tmp_path


def write(folder, **changes):
    (folder / "r.yml").write_text(yaml.safe_dump({**YAML, **changes}, allow_unicode=True), encoding="utf-8")


def exported(folder, *extra, code=0):
    out = folder / "out.html"
    assert main(["export", "r", "--reports", str(folder), "--format", "html", "-o", str(out), *PARAMS, *extra]) == code
    return out.read_text(encoding="utf-8") if code in (0, 3) else ""


def own(text):
    """The file without the library it carries."""
    for s in html_file._library():
        assert s in text
        text = text.replace(s, "")
    return text


# --- what the file lets in and out ------------------------------------------------------------------------------------

def test_no_value_becomes_markup(folder):
    text = exported(folder)
    page = Parsed(text)
    assert {t for t, _ in page.tags} == {"html", "head", "meta", "title", "style", "body", "header", "img", "div", "h1", "p", "main",
                                         "dl", "dt", "dd", "section", "h2", "table", "thead", "tr", "th", "tbody", "td", "script"}
    assert len(page.all("script")) == 5 and not any(k.startswith("on") for _, a in page.tags for k in a)
    assert "T </title><script>window.pwned=3</script>" in page.texts
    for value in NASTY[:-1]:
        assert value in page.texts
    assert not page.all("a"), "no link, so none to refuse"


def test_the_data_cannot_end_its_script():
    text = html_file._json({"</script>": "<!--\u2028\u2029&"})
    assert text.isascii() and not re.search("[<>&]", text) and json.loads(text) == {"</script>": "<!--\u2028\u2029&"}


def test_control_characters_have_no_place():
    assert html_file._esc("a\x00\x1b\x7f<\"'") == "a\ufffd\ufffd\ufffd&lt;&quot;&#x27;"


def test_the_policy_allows_its_own_scripts_and_no_host(folder):
    text = exported(folder)
    page = Parsed(text)
    policy = dict(p.split(" ", 1) for p in page.all("meta")[1]["content"].split("; "))
    hashed = lambda s: f"'sha256-{b64encode(sha256(s.encode()).digest()).decode()}'"
    run = [s for (_, a), s in zip([t for t in page.tags if t[0] == "script"], page.scripts, strict=True) if "type" not in a]
    assert policy["default-src"] == "'none'" and policy["script-src"].split() == [hashed(s) for s in run]
    assert policy["style-src"] == hashed(re.search("<style>(.*?)</style>", text, re.DOTALL)[1])
    assert "unsafe" not in str(policy) and "http" not in str(policy) and "connect-src" not in policy
    asked = [v for _, a in page.tags for k, v in a.items() if k in ("src", "href", "action", "data", "srcset")]
    assert all(v.startswith("data:") for v in asked) and "sourceMappingURL" not in text


def test_it_holds_what_is_shown_and_nothing_else(folder):
    text = own(exported(folder))
    for hidden in ("PRIVATE", "private", "hush_hush", "secret_source", "select ", "duckdb", str(folder)):
        assert hidden not in text, hidden
    shown = Parsed(text).texts
    assert "2026-01-01 to 2026-03-31" in shown and "Left out" in shown and "zz" in shown


def test_the_readers_own_values_are_not_named():
    r = Report.model_validate({**YAML, "sql": YAML["sql"] + " and v in (:reader_team)"})
    said = html_report.context(r, {"skip": None, "a": None, "b": None, "reader_team": ("north",)}, [])
    assert said == [("From – To", "… to …")]


def test_a_named_period_has_its_dates(monkeypatch):
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-03-31")
    r = Report.model_validate(YAML)
    said = html_report.context(r, {}, [q.Filter("d", "period", ("last_7_days",))])
    assert said[-1] == ("Filter", "Day: Last 7 days (2026-03-24 to 2026-03-31)")


# --- the figures ------------------------------------------------------------------------------------------------------

def frame(rows, *names):
    return pd.DataFrame(rows, columns=names)


ROWS, AVG = q.view_measures(Report.model_validate(YAML))
REPORT = Report.model_validate(YAML)
DAY, V = q.Group("d", Grain.MONTH), q.Group("v")
SPLIT = frame([("2026-01-01", "a", 1200), ("2026-01-01", None, 3), ("2026-03-01", "a", 4)], "d", "v", ROWS.alias).assign(
    d=lambda f: pd.to_datetime(f["d"]))
TOTALS = frame([("2026-01-01", 2.5), ("2026-03-01", 4.0)], "d", AVG.alias).assign(d=lambda f: pd.to_datetime(f["d"]))


def test_the_table_has_a_column_per_split_value():
    t = html_report.table(REPORT, SPLIT, TOTALS, [DAY], [V], [ROWS, AVG])
    assert t.columns == [("Day (month)", False), ("a", True), ("(empty)", True), ("Row count", True)][:3] + [("Average of N", True)]
    assert t.rows == [["2026-01", "1,200", "3", "2.50"], ["2026-03", "4", "", "4.00"]] and t.total == 2


def test_the_table_has_a_line_per_value_when_they_are_many(monkeypatch):
    monkeypatch.setattr(html_report, "MAX_ACROSS", 1)
    t = html_report.table(REPORT, SPLIT, TOTALS, [DAY], [V], [ROWS, AVG])
    assert [c for c, _ in t.columns] == ["Day (month)", "V <b>", "Row count", "Average of N"]
    assert t.rows[1] == ("2026-01", "(empty)", "3", "2.50") and len(t.rows) == 3


def test_a_long_table_is_cut_and_says_so():
    df = frame([(f"v{i:04}", i) for i in range(2500)], "v", ROWS.alias)
    card = html_report.card(REPORT, ChartType.COLUMN, df, [V], [], [ROWS], ChartFormat())
    assert html_report.is_cut(card) and len(card.table.rows) == html_report.MAX_ROWS
    text = html_file.render(Page("T", [card]))
    assert "This table is cut: the first 2,000 of 2,500 rows." in text
    assert "v2499" in text and "<td>v2499" not in text  # the chart has them all


@pytest.mark.parametrize(("values", "said"), [([1.0, 2000.0, None], ["1", "2,000", ""]), ([1.0, 2.345], ["1.00", "2.35"]),
                                              ([0.00123, 0.0], ["0.00123", "0.00"]),
                                              ([0.00529, -0.00543, 0.00557, 0.5, 0.9996], ["0.00529", "-0.00543", "0.00557", "0.50", "1.00"]),
                                              ([-0.0, 1.5], ["0.00", "1.50"]), ([-0.0, 1.0], ["0", "1"])])
def test_a_measures_numbers_in_the_table(values, said):
    assert html_report._numbers(REPORT, ROWS, pd.Series(values)) == said


def test_the_chart_in_words():
    said = html_report.alternative(REPORT, ChartType.COLUMN_STACKED, SPLIT, TOTALS, [DAY], [V], [ROWS, AVG], "Heading")
    assert said == ("Stacked column chart: Heading. Day: 2 values, from 2026-01 to 2026-03. Row count: 3 at the lowest (2026-01, "
                    "(empty)), 1,200 at the highest (2026-01, a). Average of N: 2.50 at the lowest (2026-01), 4 at the highest "
                    "(2026-03). The table below has the figures.")


@pytest.mark.parametrize("kind", [k for k in ChartType if not k.cards])
def test_every_chart_carries_its_data_and_its_types(kind):
    """Altair would take the types from the frame, and the data through a transformer that Streamlit changes meanwhile."""
    import altair as alt

    with alt.data_transformers.enable("json"):  # what another session may have set: it would write a file
        spec = html_report.specification(SPLIT.assign(extra="LEAK"), kind, REPORT, DAY, [ROWS], None if kind.one_dimension else V,
                                         None, ChartFormat(), None)
    text = json.dumps(spec)
    assert "LEAK" not in text and '"url"' not in text and "1200" in text and "$schema" not in spec
    # A date in a tooltip is text: Vega-Lite writes one in the browser's zone.
    assert not re.search(r'"tooltip": \[[^]]*"temporal"', text)


def test_a_day_is_in_utc_on_a_time_axis():
    spec = html_report.specification(SPLIT, ChartType.LINE, REPORT, q.Group("d"), [ROWS], V, None, ChartFormat(), None)
    values = json.dumps(spec)
    assert "2026-01-01T00:00:00+00:00" in values and "'%b %d, %Y')" in values


@pytest.mark.parametrize("label, shown", [("Path C:\\", r"Path C:\\"), ('a\\"b', r'a\\"b'), ("a\u2028b\nc", "a b c")])
def test_a_label_does_not_break_the_charts_expressions(label, shown):
    """Vega-Lite escapes a title's quotes and nothing else (``charts.drawable``)."""
    r = Report.model_validate({**YAML, "fields": [{**f, "label": label} for f in YAML["fields"]]})
    for kind in (ChartType.COLUMN, ChartType.PIE):
        spec = html_report.specification(SPLIT, kind, r, DAY, [ROWS], None if kind.one_dimension else V, None, ChartFormat(), None)
        assert spec["encoding"]["tooltip"][0]["title"] == shown and spec["mark"]["description"] == ""
    assert "description" not in html_report.specification(SPLIT, kind, REPORT, DAY, [ROWS], None, None, ChartFormat(), None)["mark"]
    assert "\u2028" not in charts.measure_label(r, AVG) and "\n" not in charts.measure_label(r, AVG)


def test_a_chart_that_would_mislead_is_not_drawn():
    p90 = q.Measure("n", q.Aggregation.P90)
    card = html_report.card(REPORT, ChartType.PIE, frame([("a", 1.0)], "v", p90.alias), [V], [], [p90], ChartFormat())
    assert card.chart is None and "cannot be added up" in card.notes[0] and card.table.rows


# --- the command ------------------------------------------------------------------------------------------------------

def test_the_command_writes_the_report_as_it_opens(folder):
    page = Parsed(exported(folder))
    assert "Row count by Day (week), split by V <b>, with Average of N" in page.texts
    assert any(t.startswith("Figures read on 20") for t in page.texts)
    data = json.loads(next(s for (_, a), s in zip([t for t in page.tags if t[0] == "script"], page.scripts, strict=True) if "type" in a))
    assert len(data["charts"]) == 1 and charts.WHOLE_ROW in json.dumps(data["charts"])


def test_cards_and_an_empty_result_need_no_library(folder):
    write(folder, view={"chart": "kpi", "measures": [{"field": "*"}]})
    text = exported(folder)
    assert "<b>11</b>" in text and "<script" not in text and "script-src 'none'" in text
    write(folder, view={**YAML["view"], "filters": [{"field": "v", "op": "in", "values": ["nobody"]}]})
    text = exported(folder)
    assert "No rows." in text and "<script" not in text


def test_the_detail_is_refused(folder, capsys):
    exported(folder, "--view", "detail", code=2)
    assert "opening view only" in capsys.readouterr().err


def test_a_report_of_the_readers_rows_is_refused(folder):
    write(folder, sql=YAML["sql"] + " and v in (:reader_team)")
    exported(folder, code=4)
    assert not (folder / "out.html").exists()


def test_the_audit_trail_has_it(folder, tmp_path):
    trail = tmp_path / "audit.jsonl"
    exported(folder, "--audit", str(trail))
    line = json.loads(trail.read_text().splitlines()[-1])
    assert (line["event"], line["outcome"], line["report"], line["format"], line["channel"]) == ("export", "ok", "r", "html", "command")
    audit.start("")


# --- the page's download ----------------------------------------------------------------------------------------------

def test_a_reports_formats_decide():
    assert export.formats([]) == ["CSV", "JSON", "XLSX", "HTML"]
    assert export.formats(["csv"]) == ["CSV"] and export.formats(["html"]) == ["HTML"]


def popovers(at):
    return [b.proto.popover.label for b in at.main.get("popover")]


def test_the_page_offers_it_with_the_chart_not_with_the_rows(folder, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from yamlboard import board

    built = []
    monkeypatch.setattr(html_report, "render", lambda page: built.append(page) or "")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    at = AppTest.from_file(str(Path(export.__file__).parent / "app.py"), default_timeout=60)
    at.session_state["advanced"] = True
    at.run()
    assert not at.exception
    offered = [b.proto.id for b in at.main.get("download_button") if b.proto.label == "HTML page"]
    assert len(offered) == 1 and "aggregate" in offered[0]
    at.segmented_control(key="r:mode:advanced").set_value(["Detail"]).run()
    assert not [b for b in at.main.get("download_button") if b.proto.label == "HTML page"]
    assert not built, "built on a click, not on every run"
    assert "Download" in popovers(at)
    write(folder, formats=["HTML"])
    board._workspace.clear()
    at.run()
    assert not at.exception and "Download" not in popovers(at), "a menu with nothing in it"


def pivot_page(folder, monkeypatch, row):
    """The page of the Pivot view alone, by ``row``, as the board offers it."""
    from streamlit.testing.v1 import AppTest

    from yamlboard import board, ui

    built = {}
    on_click = ui.on_click
    monkeypatch.setattr(ui, "on_click", lambda shown, name, build: on_click(shown, name, built.setdefault(name, build)))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    board._workspace.clear()
    at = AppTest.from_file(str(Path(export.__file__).parent / "app.py"), default_timeout=60)
    at.session_state["advanced"] = True
    at.run()
    built.clear()
    at.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
    if at.selectbox(key="r:row").value is None:
        built.clear()
        at.selectbox(key="r:row").set_value(row).run()
    assert not at.exception
    return Parsed(built["aggregate.HTML"]())


@pytest.mark.parametrize("kind", list(ChartType))
def test_a_pivot_has_each_groups_number(folder, monkeypatch, kind):
    """In a report whose chart is KPI cards too, which have no group: the file had the first one's number alone."""
    write(folder, **{**OPEN, "sql": "select * from (values ('a', 925), ('b', 950), ('c', 975)) t(v, n)"},
          fields=[YAML["fields"][1], YAML["fields"][2]],
          view={"rows": ["v"], "chart": kind.value, "measures": [{"field": "n", "aggregation": "sum"}]})
    page = pivot_page(folder, monkeypatch, "v")
    assert len(page.all("table")) == 1
    cells = [t for t in page.texts if t in ("a", "b", "c", "925", "950", "975", "2,850")]
    assert cells == ["a", "925", "b", "950", "c", "975"]


def periods(folder, **view):
    """75 days from 2026-01-10, one row each: February alone is whole."""
    write(folder, sql="select d::date as d, 1.0 as n from range(date '2026-01-10', date '2026-03-26', interval 1 day) t(d) "
                      "where d between :a and :b", parameters=YAML["parameters"][1:],
          fields=[YAML["fields"][0] | {"grains": ["month"]}, YAML["fields"][2]],
          view={"rows": ["d"], "grains": {"d": "month"}, "chart": "column", "hide_partial": True,
                "measures": [{"field": "n", "aggregation": "sum"}], **view})
    return ["-p", "a=2026-01-10", "-p", "b=2026-03-25"]


def test_the_partial_periods_left_out_are_said(folder, monkeypatch):
    dates = periods(folder)
    page = Parsed(exported(folder, *dates))
    assert "2 partial hidden" in page.texts and {"2026-02", "28"} <= set(page.texts) and "2026-01" not in page.texts
    dashboard(folder, {"report": "r"}, settings={"period": "custom", "start": "2026-01-10", "end": "2026-03-25"})
    assert "2 partial hidden" in Parsed(exported_dashboard(folder)).texts
    r = yaml.safe_load((folder / "r.yml").read_text())
    write(folder, **{**r, **OPEN, "sql": r["sql"].split(" where")[0]})
    assert "2 partial hidden" in pivot_page(folder, monkeypatch, "d").texts
    periods(folder, hide_partial=False)
    assert not any("partial" in t for t in Parsed(exported(folder, *dates)).texts)


@pytest.mark.parametrize("split_first", [False, True])
def test_empty_cells_not_drawn_are_said(folder, monkeypatch, split_first):
    said = "With its empty cells, the chart would pass 10,000 groups: they are not drawn. Use a coarser date step."
    view = {**YAML["view"], "chart": "line", "split_first": split_first, "measures": YAML["view"]["measures"][:1 + split_first]}
    write(folder, view=view)
    assert said not in Parsed(exported(folder)).texts
    monkeypatch.setattr(charts, "fill", lambda *_, **__: None)
    assert said in Parsed(exported(folder)).texts


# --- a dashboard ------------------------------------------------------------------------------------------------------

def dashboard(folder, *cells, name="Week", **more):
    (folder / "dashboards").mkdir(exist_ok=True)
    (folder / "dashboards" / "week.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": name, "cells": cells, **more}))


def exported_dashboard(folder, *extra, name="Week", code=0):
    out = folder / "out.html"
    assert main(["export", "--dashboard", name, "--reports", str(folder), "--format", "html", "-o", str(out), *extra]) == code
    return out.read_text(encoding="utf-8") if out.exists() else ""


OPEN = {"sql": "select * from hush_hush", "parameters": [], "ranges": []}  # no parameter to give


@pytest.fixture
def week(folder):
    write(folder, **OPEN)
    dashboard(folder, {"report": "r", "title": "First </h2><script>window.pwned=5</script>"}, {"report": "r", "title": "Second"},
              description="About <b>")
    return folder


def test_a_dashboard_is_one_page(week, tmp_path):
    trail = tmp_path / "audit.jsonl"
    text = exported_dashboard(week, "--audit", str(trail))
    audit.start("")
    page = Parsed(text)
    assert len(page.all("section")) == 2 and {"Week", "About <b>", "Second"} <= set(page.texts)
    assert len(page.all("script")) == len(html_file._library()) + 2, "the library once, and no script of a title"
    for hidden in ("hush_hush", "secret_source", "PRIVATE", "private"):
        assert hidden not in own(text)
    lines = [json.loads(x) for x in trail.read_text().splitlines()]
    assert [(x["event"], x["outcome"], x["report"], x["view"], x["dashboard"], x["format"]) for x in lines] == [
        ("export", "ok", "r", "Dashboard", "Week", "html")] * len(lines) and len(lines) >= 1
    assert all(x["run_id"] and x["rows"] for x in lines)


def test_a_dashboards_chart_says_which_filter_it_cannot_take(week):
    (week / "whole.yml").write_text(yaml.safe_dump({**YAML, **OPEN, "id": "whole", "fields": [
        {**f, "filterable": False} for f in YAML["fields"]], "view": {"rows": ["v"], "measures": [{"field": "*"}]}}, allow_unicode=True), encoding="utf-8")
    dashboard(week, {"report": "r"}, {"report": "whole"}, variables=[{"field": "v", "values": ["plain"]}])
    texts = Parsed(exported_dashboard(week)).texts
    assert sum("Dashboard filter not applied: V <b>" in t for t in texts) == 1


def test_a_dashboards_chart_says_that_it_cannot_take_the_period(week):
    dashboard(week, {"report": "r"}, settings={"period": "last_hour"})
    assert any("Period not applied: Last hour" in t for t in Parsed(exported_dashboard(week)).texts)


def test_a_dashboard_by_its_file(week):
    assert "Second" in exported_dashboard(week, name="week.json")


def test_a_dashboards_usage_errors(week, capsys):
    out = str(week / "out.html")
    exported_dashboard(week, name="nope", code=2)
    exported_dashboard(week, "-p", "a=1", code=2)
    exported_dashboard(week, "--view", "detail", code=2)
    folder = ["--reports", str(week)]
    assert main(["export", "r", "--dashboard", "Week", *folder, "--format", "html", "-o", out]) == 2
    assert main(["export", *folder, "--format", "html", "-o", out]) == 2
    assert main(["export", "--dashboard", "Week", *folder, "--format", "csv", "-o", str(week / "out.csv")]) == 2
    assert not Path(out).exists() and "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("change", [{"rights": ["dba"]}, {"sql": "select * from hush_hush where v in (:reader_team)"}])
def test_a_dashboard_with_a_refused_report_is_not_written(week, change, capsys):
    (week / "access.yml").write_text(ACCESS_YML)
    (week / "s.yml").write_text(yaml.safe_dump({**YAML, **OPEN, "id": "s", "title": "S", **change}))
    dashboard(week, {"report": "r"}, {"report": "s"})
    assert not exported_dashboard(week, code=4)
    assert "'s'" in capsys.readouterr().err, "the refusal names the report"
    if "rights" in change:
        assert exported_dashboard(week, "--rights", "dba")


def test_a_dashboard_with_a_failed_chart_leaves_the_last_file(week, capsys):
    before = exported_dashboard(week)
    (week / "s.yml").write_text(yaml.safe_dump({**YAML, **OPEN, "id": "s", "title": "S", "sql": "select * from gone"}))
    dashboard(week, {"report": "r"}, {"report": "s", "title": "Broken"})
    assert exported_dashboard(week, code=1) == before
    assert "Broken" in capsys.readouterr().err


def test_a_file_has_so_many_points(week, monkeypatch):
    text = exported_dashboard(week)
    drawn = json.loads(next(s for s in Parsed(text).scripts if s.startswith("{")))["charts"]
    rows = [sum(map(len, spec["datasets"].values())) for spec in drawn]
    assert len(rows) == 2 and rows[0] == rows[1] > 5 and [html_report._points(spec) for spec in drawn] == rows
    monkeypatch.setattr(html_report, "MAX_POINTS", 2 * rows[0])
    assert exported_dashboard(week) and html_report.UNDRAWN not in exported_dashboard(week), "both fit"
    monkeypatch.setattr(html_report, "MAX_POINTS", 2 * rows[0] - 1)
    text = exported_dashboard(week, code=3)
    data = json.loads(next(s for s in Parsed(text).scripts if s.startswith("{")))
    assert len(data["charts"]) == 1 and html_report.UNDRAWN in Parsed(text).texts and len(Parsed(text).all("table")) == 2


def test_the_points_of_a_chart_are_its_rows():
    def points(df, measures, color):
        return html_report._points(html_report.specification(df, ChartType.COLUMN, REPORT, DAY if color else V, measures, color, None,
                                                             ChartFormat(), None))

    assert points(SPLIT, [ROWS], V) == len(SPLIT) == 3
    # The lines over a split measure: two layers, the line and its points, name one set of rows, a row for each month.
    assert points(SPLIT.merge(TOTALS, on="d"), [ROWS, AVG], V) == len(SPLIT) + len(TOTALS) == 5
    both = frame([("a", 1, 2.0), ("b", 3, 4.0), ("c", 5, 6.0)], "v", ROWS.alias, AVG.alias)
    assert points(both, [ROWS, AVG], None) == 2 * len(both), "a row for each measure"
    assert html_report._points({"layer": [{"data": {"values": [{}, {}]}}, {"data": {"name": "x"}}]}) == 2  # its own


def test_an_infinite_number_is_said():
    def card(value):
        df = frame([("a", 1.0), ("b", value)], "v", AVG.alias)
        return html_report.card(REPORT, ChartType.COLUMN, df, [V], [], [AVG], ChartFormat())

    assert html_report.INFINITE in card(float("inf")).notes and html_report.INFINITE in card(float("-inf")).notes
    assert not card(2.0).notes and not card(None).notes
    assert "Infinity" not in html_file.render(Page("T", [card(float("inf"))]))


# --- no false total ---------------------------------------------------------------------------------------------------

AVERAGE = {"rows": ["d"], "grains": {"d": "month"}, "columns": ["v"], "chart": "column-stacked",
           "measures": [{"field": "n", "aggregation": "avg"}]}
ASIDE = "Average of N does not add up: compare the parts, their sum is not a real total."


def first_chart(text):
    return json.loads(next(s for s in Parsed(text).scripts if s.startswith("{")))["charts"][0]


def test_a_stack_of_averages_has_a_warning_in_a_reports_file(folder):
    write(folder, view=AVERAGE)
    text = exported(folder)
    assert ASIDE in Parsed(text).texts and "xOffset" not in first_chart(text)["encoding"]
    assert first_chart(text)["encoding"]["y"]["stack"] is True


def test_a_stack_of_averages_has_a_warning_in_a_dashboards_file(week):
    write(week, **OPEN, view=AVERAGE)
    text = exported_dashboard(week)
    assert Parsed(text).texts.count(ASIDE) == 2 and "xOffset" not in first_chart(text)["encoding"]


def test_a_stack_of_averages_has_a_warning_in_the_boards_file(downloads, folder):
    write(folder, **{**OPEN, "sql": "select * from hush_hush where v in (:reader_team)"}, view=AVERAGE)
    # one value of the split: a stack of one part has no total, and stays
    (text,), _ = downloads("ana@example.com", report=YAML["title"])
    assert ASIDE not in Parsed(text).texts
    (folder / "s.yml").write_text(yaml.safe_dump({**YAML, **OPEN, "id": "s", "title": "S", "rights": ["dba"], "view": AVERAGE}))
    (text,), _ = downloads("ana@example.com", report="S")
    assert ASIDE in Parsed(text).texts and "xOffset" not in first_chart(text)["encoding"]
    (text,), _ = downloads("ana@example.com", "board_pages/dashboard.py")
    assert Parsed(text).texts.count(ASIDE) == 1


def test_a_text_in_a_number_column_names_the_field(folder, capsys):
    with duckdb.connect(str(folder / "w.duckdb")) as con:
        con.execute("create table odd as select date '2026-01-01' as d, 'a' as v, 'SECRET' as n, '' as private")
    write(folder, **{**OPEN, "sql": "select * from odd"}, view={"rows": ["v"], "measures": [{"field": "n", "aggregation": "max"}]},
          fields=[*YAML["fields"][:2], {"name": "n", "type": "number", "label": "N", "measures": ["max"]}])
    out = folder / "out.html"
    assert main(["export", "r", "--reports", str(folder), "--format", "html", "-o", str(out)]) == 2
    said = capsys.readouterr().err
    assert "N" in said and "SECRET" not in said and not out.exists()


# --- the page's downloads, by who asks --------------------------------------------------------------------------------

@pytest.fixture
def downloads(monkeypatch, folder, tmp_path):
    """``downloads(email, page)``: the HTML files offered to who is signed in, built as a click does."""
    from streamlit.elements.widgets.button import ButtonMixin
    from streamlit.testing.v1 import AppTest

    from yamlboard import board as b

    for name in b.AUTH_PACKAGES:
        pytest.importorskip(name)
    (folder / "access.yml").write_text(ACCESS_YML + """
reader:
  team:
    - {values: [plain], emails: [ana@example.com]}
    - {values: ['=HYPERLINK("http://evil.example")'], emails: [bob@example.com]}
""")
    write(folder, **{**OPEN, "sql": "select * from hush_hush where v in (:reader_team)"},
          view={"rows": ["v"], "chart": "column", "measures": [{"field": "*"}]})
    (folder / "s.yml").write_text(yaml.safe_dump({**YAML, **OPEN, "id": "s", "title": "S", "rights": ["dba"]}))
    (folder / "c.yml").write_text(yaml.safe_dump({**YAML, **OPEN, "id": "c", "title": "C", "formats": ["CSV"]}))
    dashboard(folder, {"report": "r", "title": "Mine"}, {"report": "s", "title": "Rights"}, {"report": "c", "title": "Only CSV"})
    trail = tmp_path / "audit.jsonl"
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setenv(audit.VAR, str(trail))
    monkeypatch.setattr(audit, "_target", None)
    monkeypatch.setattr(b, "missing_providers", lambda names: [])
    built, button = [], ButtonMixin._download_button

    def spy(self, label, data, *args, **known):
        if "html" in str(label).lower():
            built.append(data)
        return button(self, label, data, *args, **known)

    monkeypatch.setattr(ButtonMixin, "_download_button", spy)

    def make(email, page=None, **address):
        built.clear()
        b._access.clear()
        b._workspace.clear()
        monkeypatch.setattr(b, "claims", lambda: {"sub": email, "email": email, "email_verified": True, "name": email})
        at = AppTest.from_file(str(Path(export.__file__).parent / "app.py"), default_timeout=60)
        for key, value in address.items():
            at.query_params[key] = value
        at.run()
        if page:
            built.clear()
            at.switch_page(page).run()
        assert not at.exception
        before = len(trail.read_text().splitlines())
        texts = [data() for data in built]
        return texts, [json.loads(x) for x in trail.read_text().splitlines()[before:]]

    yield make
    audit.start("")


@pytest.mark.parametrize("email, sees, other", [("ana@example.com", "plain", "HYPERLINK"), ("bob@example.com", "HYPERLINK", "plain")])
def test_a_report_downloaded_has_its_readers_rows(downloads, email, sees, other):
    (text,), lines = downloads(email, report="T </title><script>window.pwned=3</script>")
    assert sees in own(text) and other not in own(text) and email not in text
    assert [(x["event"], x["report"], x["email"], x["format"]) for x in lines] == [("export", "r", email, "html")]


def test_the_pages_downloads_are_written_as_the_board_does(downloads, folder):
    (folder / "board.yml").write_text("{region: de-DE, time_zone: America/New_York}")
    report = yaml.safe_load((folder / "r.yml").read_text())
    report["fields"][2]["currency"] = "EUR"
    report["view"]["measures"] = [{"field": "n", "aggregation": "avg"}]
    (folder / "r.yml").write_text(yaml.safe_dump(report))
    for page, address in ((None, {"report": YAML["title"]}), ("board_pages/dashboard.py", {})):
        (text,), _ = downloads("ana@example.com", page, **address)
        assert ["plain", "12,50\u00a0€"] in cells(text)
        assert re.search(r"Figures read on \d\d\.\d\d\.20\d\d at \d\d:\d\d New York", own(text))


@pytest.mark.parametrize("email, sees, other, drawn", [("ana@example.com", "plain", "HYPERLINK", ["r", "s"]),
                                                       ("bob@example.com", "HYPERLINK", "plain", ["r"])])
def test_a_dashboard_downloaded_has_its_readers_reports_and_rows(downloads, email, sees, other, drawn):
    (text,), lines = downloads(email, "board_pages/dashboard.py")
    mine = own(text).split("<section>")[1]
    assert sees in mine and other not in mine and email not in text
    assert ("Rights" in own(text)) == ("s" in drawn), "a report the reader may not see is not even named"
    assert "This chart&#x27;s report is not offered as an HTML page." in text
    assert [(x["event"], x["report"], x["email"], x["dashboard"], x["view"]) for x in lines] == [
        ("export", r, email, "Week", "Dashboard") for r in drawn]


def test_a_report_without_html_has_no_button(downloads):
    assert downloads("ana@example.com", report="C") == ([], [])


def test_a_page_clicked_as_the_dashboard_reruns_is_the_one_shown(week, monkeypatch):
    """``ui.on_click``; tests/test_app.py has a report's."""
    from streamlit.elements.widgets import button
    from streamlit.testing.v1 import AppTest

    given = []
    monkeypatch.setattr(button, "marshall_file", lambda _, data, proto, mime, name, **more: given.append((name, data)))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(week))
    at = AppTest.from_file(str(Path(export.__file__).parent / "app.py"), default_timeout=60).run()
    at.switch_page("board_pages/dashboard.py").run()
    shown = dict(given)["Week.html"]
    before = shown()
    assert "Day (month)" in before
    grain = next(s for s in at.selectbox if s.key.startswith("dash:Week:") and s.key.endswith(":grain") and s.key.count(":") == 3)
    grain.set_value(Grain.YEAR).run()
    assert not at.exception
    assert "Day (year)" in dict(given)["Week.html"]() and own(shown()) == own(before)


# --- as the board writes ----------------------------------------------------------------------------------------------

EUR, USD = q.Measure("a", Aggregation.SUM), q.Measure("b", Aggregation.SUM)
SALES = {
    "id": "r", "title": "Sales", "datasource": "secret_source", "sql": "select * from sales where moment < :until and a > :least - 1234.5",
    "parameters": [{"name": "until", "type": "timestamp", "label": "Until", "default": "2026-04-01T04:00:00Z"},
                   {"name": "least", "type": "number", "label": "At least", "default": 1234.5}],
    "fields": [{"name": "moment", "type": "timestamp", "label": "At", "filterable": True, "groupable": True, "grains": "all"},
               {"name": "a", "type": "number", "label": "Amount", "currency": "EUR", "measures": ["sum"]},
               {"name": "b", "type": "number", "label": "Amount", "currency": "USD", "measures": ["sum"]}],
    "view": {"rows": ["moment"], "grains": {"moment": "week"}, "chart": "column",
             "measures": [{"field": "a", "aggregation": "sum"}, {"field": "b", "aggregation": "sum"}]}}


@pytest.fixture
def sales(folder, monkeypatch):
    """``sales(view, board)``: the file of a report on two instants that are the evening before in New York."""
    with duckdb.connect(str(folder / "w.duckdb")) as con:
        con.execute("create table sales(moment timestamp, a double, b double)")
        con.execute("insert into sales values ('2026-03-02 02:30', 1234.5, -5), ('2026-03-08 04:59', 10, 2000), "
                    "('2026-03-08 05:00', 1, 1)")

    def make(board="{region: de-DE, first_day: sunday, time_zone: America/New_York}", **view):
        (folder / "board.yml").write_text(board)
        (folder / "r.yml").write_text(yaml.safe_dump({**SALES, "view": {**SALES["view"], **view}}))
        monkeypatch.setattr("tests.test_html_export.PARAMS", [])
        return exported(folder)

    return make


def cells(text):
    return [re.findall(r"<td[^>]*>(.*?)</td>", row) for row in re.findall(r"<tr>(.*?)</tr>", own(text).partition("<tbody>")[2])]


def test_the_file_is_written_as_the_board_does(sales):
    text = sales()
    # Weeks from Sunday, of New York's days; each amount in the currency of its own field, though the labels are the same.
    assert cells(text) == [["01.03.2026", "1.244,50\u00a0€", "1.995\u00a0$"], ["08.03.2026", "1,00\u00a0€", "1\u00a0$"]]
    page = Parsed(text)
    assert [t for t in page.texts if re.fullmatch(r"Figures read on \d\d\.\d\d\.20\d\d at \d\d:\d\d New York", t)]
    assert {"01.04.2026 00:00", "1.234,5", "Sum of Amount (a)", "Sum of Amount (b)"} <= set(page.texts)
    words = next(t for t in page.texts if t.startswith("Column chart"))
    assert "from 01.03.2026 to 08.03.2026" in words
    assert "Sum of Amount (a): 1\u00a0€ at the lowest (08.03.2026), 1.244,50\u00a0€ at the highest (01.03.2026)" in words
    assert "Sum of Amount (b): 1\u00a0$ at the lowest" in words
    assert first_chart(text)["config"] == {"locale": {"number": {"decimal": ",", "thousands": ".", "grouping": [3], "currency": ["", ""]}}}


def test_without_a_setting_the_file_is_as_yamlboard_writes(sales):
    text = sales("{}")
    assert cells(text) == [["2026-W10", "€1,245.50", "$1,996"]]
    assert "2026-04-01 04:00" in Parsed(text).texts and "config" not in first_chart(text)
    assert any(t.startswith("Figures read on 20") and t.endswith(" UTC") for t in Parsed(text).texts)


@pytest.mark.parametrize(("grain", "said"), [
    ("day", ["01.03.2026", "07.03.2026", "08.03.2026"]),
    ("hour", ["01.03.2026 21:00", "07.03.2026 23:00", "08.03.2026 00:00"]),
    (None, ["01.03.2026 21:30", "07.03.2026 23:59", "08.03.2026 00:00"])])
def test_a_time_is_the_boards_clock(sales, grain, said):
    text = sales(grains={"moment": grain} if grain else {})
    assert [row[0] for row in cells(text)] == said


def test_the_hour_that_comes_twice_is_two_lines():
    report = Report.model_validate({**SALES, "time_zone": "Europe/Paris"})
    at = pd.to_datetime(pd.Series(["2026-10-25 00:30", "2026-10-25 01:30", None]))
    assert html_report._when(at, report, report.field_map["moment"], None).tolist() == [
        "2026-10-25 02:30", "2026-10-25 02:30 +01:00", "(empty)"]


def test_the_cards_have_the_boards_figures(sales):
    page = Parsed(sales(rows=[], grains={}, chart="kpi"))
    assert {"Sum of Amount (a)", "1.245,50\u00a0€", "Sum of Amount (b)", "1.996\u00a0$"} <= set(page.texts)


def test_a_dashboards_file_is_written_as_the_board_does(sales, folder):
    sales()
    dashboard(folder, {"report": "r", "title": "One"})
    text = exported_dashboard(folder)
    assert cells(text)[0] == ["01.03.2026", "1.244,50\u00a0€", "1.995\u00a0$"]
    assert any("Until: 01.04.2026 00:00" in t and t.endswith("New York") for t in Parsed(text).texts)


def test_a_named_period_has_the_boards_days(monkeypatch):
    """At 02:00 UTC, New York is still the day before."""
    from datetime import datetime

    from yamlboard import times

    monkeypatch.setattr(times, "now", lambda zone=None: datetime(2026, 3, 2, 2))
    fields = [{"name": "moment", "type": "timestamp", "filterable": True}, {"name": "d", "type": "date", "filterable": True},
              {"name": "local", "type": "timestamp", "local_time": True, "filterable": True}]
    report = Report.model_validate({**SALES, "fields": fields, "view": {}, "time_zone": "America/New_York", "dates": "31/12/2026"})
    said = [html_report.context(report, {}, [q.Filter(f, "period", ("last_7_days",))])[0][1] for f in ("moment", "d", "local")]
    assert "(22/02/2026 21:00 to 01/03/2026 21:00)" in said[0] and said[2].endswith(said[0].partition(":")[2])
    assert "(22/02/2026 to 01/03/2026)" in said[1]


# --- in the reader's language ----------------------------------------------------------------------------------------

def test_the_command_writes_in_the_boards_language_and_speaks_english(week, monkeypatch, capsys):
    monkeypatch.setenv(i18n.VAR, "fr")
    monkeypatch.setattr(html_dashboard, "MAX_ROWS", 1)
    page = Parsed(exported_dashboard(week, code=3))
    assert page.all("html") == [{"lang": "fr"}] and any(re.search(r"Chiffres lus le ../../20.. à ..:.. UTC", t) for t in page.texts)
    assert any(t.startswith("Ce tableau est coupé") for t in page.texts)
    assert "cut: the file says where" in capsys.readouterr().err
    exported_dashboard(week, name="nope", code=2)
    assert "no dashboard 'nope'" in capsys.readouterr().err
    monkeypatch.setenv(i18n.VAR, "auto")  # no browser asks: English
    assert Parsed(exported_dashboard(week, code=3)).all("html") == [{"lang": "en"}]


def test_a_download_is_in_the_language_of_who_clicked(downloads, monkeypatch):
    """Built in a thread that knows no browser: here, one that says no language by then."""
    monkeypatch.setenv(i18n.VAR, "auto")
    said = ["fr-CA"]
    monkeypatch.setattr(i18n, "_reader_locale", lambda: said[0])
    later = i18n.later

    def then(build):
        told = later(build)

        def thread():
            said[0] = None
            try:
                return told()
            finally:
                said[0] = "fr-CA"
        return thread

    monkeypatch.setattr(i18n, "later", then)
    monkeypatch.setattr(report_view, "later", then)
    for page, address in ((None, {"report": YAML["title"]}), ("board_pages/dashboard.py", {})):
        (text,), _ = downloads("ana@example.com", page, **address)
        assert Parsed(text).all("html") == [{"lang": "fr"}] and any("Nombre de lignes" in t for t in Parsed(text).texts)


def test_a_file_has_no_text_left_in_english(week, monkeypatch):
    """In the made-up language of tests/test_i18n.py: what is outside its brackets is the author's, a value or a date."""
    monkeypatch.setattr(html_report, "MAX_POINTS", 0)
    monkeypatch.setattr(html_dashboard, "MAX_ROWS", 1)
    ws, d = Workspace.open(str(week)), dashboards.load_dir(week / "dashboards")[0][0]
    with i18n.spoken(i18n.PSEUDO):
        found = html_dashboard.made(d, ws, None, dashboard_figures.Reads())
        parsed = Parsed(html_file.render(html_dashboard.page(d, [m.card for m in found])))
    left = set()
    for text in parsed.texts:
        while (less := re.sub(r"⟦[^⟦⟧]*⟧", " ", text)) != text:
            text = less
        left |= set(re.findall(r"[^\W\d_]{3,}", text))
    # The titles, the labels and the values of the reports.
    ours = left - set(re.findall(r"[^\W\d_]+", " ".join([json.dumps(YAML), *map(str, NASTY), "plain empty Week About Second First yamlboard",
                                                   html_file._css(html_file.look())])))
    assert not ours


def test_measures_called_alike_are_told_apart(folder):
    fields = [*YAML["fields"][:2], {"name": "n", "type": "number", "label": "Same", "measures": ["sum"]},
              {"name": "m", "type": "number", "label": "Same", "measures": ["sum"]}]
    write(folder, **{**OPEN, "sql": "select *, n * 2 as m from hush_hush"}, fields=fields,
          view={"rows": ["d"], "grains": {"d": "month"}, "chart": "column",
                "measures": [{"field": "n", "aggregation": "sum"}, {"field": "m", "aggregation": "sum"}]})
    out = folder / "out.html"
    assert main(["export", "r", "--reports", str(folder), "--format", "html", "-o", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert {"Sum of Same (n)", "Sum of Same (m)"} <= set(Parsed(text).texts)
    assert first_chart(text) and "Sum of Same (m)" in json.dumps(first_chart(text))


# --- in another application's page ------------------------------------------------------------------------------------

def test_a_framed_report_has_it_until_its_reader_leaves(downloads, monkeypatch):
    from yamlboard import board, ui

    here = [True]

    def while_here(build):
        def checked():
            if not here[0]:
                raise PermissionError("the reader's session has ended")
            return build()
        return checked

    given = {}
    on_click = ui.on_click
    monkeypatch.setattr(ui, "on_click", lambda shown, name, build: given.setdefault(name, on_click(shown, name, build)))
    monkeypatch.setattr(board, "SOURCE", replace(board.SOURCE, framed=True, download=while_here))
    (text,), _ = downloads("ana@example.com", report=YAML["title"])
    assert "plain" in own(text)
    here[0] = False
    with pytest.raises(PermissionError):
        given["aggregate.HTML"]()


def test_a_framed_dashboard_has_no_download(downloads, monkeypatch):
    from yamlboard import embedding

    assert len(downloads("ana@example.com", "board_pages/dashboard.py")[0]) == 1
    monkeypatch.setattr(embedding, "framed", lambda: True)
    assert downloads("ana@example.com", "board_pages/dashboard.py") == ([], [])


def test_rules_that_do_not_read_refuse_a_dashboard(week):
    (week / "access.yml").mkdir()  # as Docker makes one, when the file to mount is missing
    assert not exported_dashboard(week, code=2)


# --- the library it carries -------------------------------------------------------------------------------------------

LISTED = json.loads((Path(html_file.__file__).parent / "vega" / "library.json").read_text())


def test_the_library_is_the_one_listed():
    import altair

    folder = Path(html_file.__file__).parent / "vega"
    assert [c["file"] for c in LISTED] == list(html_file.LIBRARY) and {p.name for p in folder.glob("*.js")} == set(html_file.LIBRARY)
    licences = (folder / "LICENSES.txt").read_text(encoding="utf-8")
    for c in LISTED:
        data = (folder / c["file"]).read_bytes()
        assert sha256(data).hexdigest() == c["sha256"], c["file"]
        assert f"{c['name']} {c['version']}".lower() in licences.lower()
        assert c["name"] == "vega-interpreter" or c["version"].encode() in data
        assert b"sourceMappingURL" not in data
    ours = next(c["version"] for c in LISTED if c["name"] == "vega-lite").split(".")
    asked = altair.VEGALITE_VERSION.lstrip("v").split(".")
    # An older Altair writes for an older major version: test_every_kind_is_drawn holds that these charts are drawn.
    assert [*map(int, ours)] >= [*map(int, asked)] and int(ours[0]) - int(asked[0]) <= 1, "it must draw what Altair writes"


def test_each_part_has_its_notice_in_the_file():
    """What Vega's and Vega-Lite's builds hold of others' code: the licences ask for the notice in every copy."""
    text = html_file.render(Page("T", [Card("C", chart={"data": {"values": []}, "mark": "bar"})]))
    notices = text[text.rindex("<!--"):]
    assert re.search(r"--!?>", notices).end() == len(notices) - len("\n</body>\n</html>\n"), "one comment, whole"
    for held in ("Interactive Data Lab", "Copyright 2010-2026 Mike Bostock", "Copyright 2001 Robert Penner",
                 "Copyright 2008-2012 Charles Karney", "Copyright 2015 Ricky Reusser", "Cynthia Brewer", "Observable, Inc.",
                 "Mapbox", "robust-predicates", "internmap", "topojson-client", "d3-contour", "Vladimir Agafonkin",
                 "Copyright (c) 2013, Jason Davies", "Copyright (c) 2011, Jason Davies", "Copyright (c) 2019-2026, Harry Stevens",
                 "Tom Alexander", "Dominic Tarr", "2013-2016, Michael Bostock", "Paul Rosenzweig", "Ariya Hidayat", "Cure53",
                 "Copyright 2001-2016 The Apache Software Foundation", "Evgeny Poberezkin", "fast-deep-equal",
                 "fast-json-stable-stringify", "TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION"):
        assert held in notices, held


def test_the_lists_of_components_have_it(tmp_path):
    import subprocess
    import sys

    path = tmp_path / "x.cdx.json"
    path.write_text(json.dumps({"bomFormat": "CycloneDX", "components": [{"bom-ref": "pkg:pypi/a@1", "name": "a"}]}))
    for _ in range(2):  # twice: listed once
        subprocess.run([sys.executable, str(Path(__file__).parents[1] / "packaging" / "bundled.py"), str(path)], check=True)
    got = json.loads(path.read_text())["components"]
    assert [c["name"] for c in got] == ["a", *(c["name"] for c in LISTED)]
    assert [c["hashes"][0]["content"] for c in got[1:]] == [c["sha256"] for c in LISTED]


# --- the look ---------------------------------------------------------------------------------------------------------

def test_a_look_cannot_add_rules():
    to = html_file.look()
    for bad in ({"primary": "red;} body{display:none"}, {"fonts": {**to.fonts, "text": "x</style><script>"}},
                {"fonts": {**to.fonts, "headings": "x; background: url(//h)"}}, {"font_css": "</style><script>"},
                {"series": ("red",)}, {"mode": "x;}"}):
        with pytest.raises(ValueError, match="not "):
            html_file.render(Page("T", []), replace(to, **bad))


def test_the_look_is_the_boards_theme(folder):
    (folder / "theme.yml").write_text("title: Acme <b>\nlogo: logo.svg\nlight: {primary: '#7A1FA2', charts: ['#123456']}\n")
    (folder / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><rect width="1" height="1"/></svg>')
    text = exported(folder)
    assert "--primary: #7A1FA2;" in text or "--primary: #7a1fa2;" in text
    assert "#123456" in json.dumps(first_chart(text)).lower() and Parsed(text).all("img")[0]["alt"] == "Acme <b>"
    assert "YAMLBOARD_THEME" not in os.environ


def test_the_look_has_the_themes_fonts(folder):
    (folder / "sans.woff2").write_bytes(b"wOF2" + b"\0" * 60)
    (folder / "theme.yml").write_text("fonts: {text: sans.woff2}\ncorners: none\nlight: {borders: '#ABCDEF'}\n"
                                      "footer: Internal\nhelp: {text: Ask us, link: 'https://help.example/'}\n")
    text = exported(folder)
    face = b64encode(b"wOF2" + b"\0" * 60).decode()
    assert '@font-face { font-family: "yb-text"' in text and f"src: url(data:font/woff2;base64,{face})" in text
    assert 'font: 14px/1.45 "yb-text", system-ui' in text and '"font":"\\"yb-text\\", system-ui' in text
    assert "--borders: #abcdef;" in text and "--radius: 0px;" in text and any("Internal" in t for t in Parsed(text).texts)
    assert Parsed(text).all("a") == [{"href": "https://help.example/", "rel": "noopener noreferrer"}]
    assert not re.search(r"url\((?!data:)|@import", html_file._css(html_file.look()) + own(text).partition("</style>")[0])


def test_a_theme_that_does_not_load_is_refused(folder, capsys):
    (folder / "theme.yml").write_text("logo: gone.svg\n")
    exported(folder, code=2)
    assert "gone.svg" in capsys.readouterr().err


def test_a_dark_theme_makes_a_dark_page():
    from yamlboard import theme

    to = html_file.look(theme.Theme.model_validate({"dark": {}}))
    assert to.mode == "dark" and to.background == theme.PAGE["dark"]["background"].lower()
    assert list(to.series) == [c.lower() for c in theme.SERIES["dark"]]
    both = theme.Theme.model_validate({"dark": {}, "light": {}})
    assert html_file.look(both).mode == "light" and html_file.look(both, "dark").mode == "dark"
    for one in (to, html_file.look(both)):
        assert all(theme.contrast(c, one.background) >= 4.5 for c in (one.text, one.soft, one.link, one.states["good"], one.states["bad"]))


def test_a_look_is_escaped_and_its_link_is_safe():
    to = replace(html_file.look(), title='<b>"', footer="<i>Internal", help=("Ask <us>", "https://h.example/?a=1&b=\"2"),
                 font_css="@font-face{font-family:x;src:url(data:font/woff2;base64,AA==)}", series=("#112233",))
    card = Card("C", chart={"data": {"values": []}, "mark": "bar"})
    text = html_file.render(Page("T", [card]), to)
    page = Parsed(text)
    assert not page.all("b") and not page.all("i") and "Ask <us>" in page.texts and any("<i>Internal" in x for x in page.texts)
    assert page.all("a") == [{"href": 'https://h.example/?a=1&b="2', "rel": "noopener noreferrer"}]
    assert page.all("img")[0]["alt"] == '<b>"' and "font-src data:;" in text and '"category":["#112233"]' in text
    for address in ("javascript:alert(1)", " javascript:alert(1)", "data:text/html,x", "//h.example"):
        page = Parsed(html_file.render(Page("T", []), replace(to, help=("Ask", address))))
        assert not page.all("a") and any("Ask" in x for x in page.texts)


def test_a_page_of_several_cards():
    cards = [Card("One", numbers=[Number("L", "1", "+1", True, "Before: 0")]), Card("Two", table=Table([("A", False)], [["x"]], 1))]
    page = Parsed(html_file.render(Page("T", cards)))
    assert len(page.all("section")) == 2 and {"One", "Two", "L", "x"} <= set(page.texts)


@pytest.mark.browser
def test_every_kind_is_drawn(tmp_path):
    """The library draws what the installed Altair writes."""
    from playwright.sync_api import sync_playwright

    kinds = [k for k in ChartType if not k.cards]
    hostile = Report.model_validate({**YAML, "fields": [{**f, "label": 'a\u2028"\\"\n\\'} for f in YAML["fields"]]})
    both = frame([("C:\\", 1, 2.0), ("a\u2028b", 3, 4.0)], "v", ROWS.alias, AVG.alias)
    cards = [Card(k.value, alternative="In words", chart=html_report.specification(
        SPLIT, k, hostile, DAY, [ROWS], None if k.one_dimension else V, None, ChartFormat(), None)) for k in kinds]
    cards.append(Card("Side by side", alternative="In words", chart=html_report.specification(
        both, ChartType.COLUMN, hostile, V, [ROWS, AVG], None, None, ChartFormat(), None)))
    (tmp_path / "all.html").write_text(html_file.render(Page("All", cards)), encoding="utf-8")
    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        page, said = browser.new_page(), []
        page.on("console", lambda m: said.append(m.text))
        page.goto((tmp_path / "all.html").as_uri())
        page.locator("[role=img] svg").nth(len(cards) - 1).wait_for(timeout=30_000)
        marks = "[...document.querySelectorAll('.chart')].map(c => c.querySelectorAll('.mark-rect path, .mark-arc path, "
        marks += ".mark-line path, .mark-area path, .mark-symbol path').length)"
        assert min(page.evaluate(marks)) > 0 and not said
        browser.close()


@pytest.mark.browser
def test_it_opens_with_no_network(folder):
    from playwright.sync_api import sync_playwright

    exported(folder)
    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        context = browser.new_context(offline=True, timezone_id="America/New_York")
        page = context.new_page()
        asked, said = [], []
        page.on("request", lambda r: asked.append(r.url))
        page.on("console", lambda m: said.append(m.text))
        page.on("pageerror", lambda e: said.append(str(e)))
        page.goto((folder / "out.html").as_uri())
        page.locator("[role=img] svg").wait_for(timeout=30_000)
        assert page.locator("[role=img]").get_attribute("aria-label").startswith("Stacked column chart")
        page.locator(".chart path[aria-roledescription=bar]").first.hover(force=True)
        assert page.locator("#tip").inner_text().startswith("Day: 2026-W")
        assert page.evaluate("window.pwned") is None and len(asked) == 1 and not said
        browser.close()


@pytest.mark.browser
@pytest.mark.parametrize(("grain", "axis", "tip"), [
    ("week", "01.03.2026", "1.244,5\u00a0€"), ("hour", "01.03.2026 21:00", "1.234,5\u00a0€")])
def test_the_chart_drawn_has_the_boards_formats(sales, folder, grain, axis, tip):
    """In a browser of another language and zone, with no network."""
    from playwright.sync_api import sync_playwright

    sales(grains={"moment": grain}, measures=[{"field": "a", "aggregation": "sum"}])
    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        page, said = browser.new_context(offline=True, timezone_id="Asia/Tokyo", locale="en-US").new_page(), []
        page.on("console", lambda m: said.append(m.text))
        page.goto((folder / "out.html").as_uri())
        page.locator("[role=img] svg").wait_for(timeout=30_000)
        texts = page.evaluate("[...document.querySelectorAll('.chart svg text')].map(t => t.textContent)")
        assert any(axis in t for t in texts) and any(re.fullmatch(r"1\.\d00\u00a0€", t) for t in texts), texts
        page.locator(".chart path[aria-roledescription=bar]").first.hover(force=True)
        assert page.locator("#tip").inner_text().startswith(f"At: {axis}\n") and tip in page.locator("#tip").inner_text()
        assert not said
        browser.close()
