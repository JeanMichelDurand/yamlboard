import json
import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from tests.conftest import EXAMPLES
from yamlboard import charts, dashboards, first_screen, settings
from yamlboard import query as q
from yamlboard.dashboard_editor import Card
from yamlboard.dashboards import Cell, DashboardError, Settings, Variable
from yamlboard.engine import Workspace
from yamlboard.schema import ChartType, Grain, parse_report

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"
DASHBOARDS = EXAMPLES / "dashboards"


@pytest.fixture(scope="module")
def reports():
    return Workspace.open(EXAMPLES).reports


def doc(**over) -> str:
    return json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": [{"report": "sales"}], **over})


def test_the_example_dir_holds_one_dashboard_its_view_files_are_not_dashboards():
    found, errors = dashboards.load_dir(DASHBOARDS)
    assert errors == {}
    assert [d.label for d in found] == ["Overview"]
    first, second, third = found[0].cells
    assert first.report == "sales" and first.view["chart"] == "column-stacked"   # read from views/
    assert second.title == "Orders by product" and third.width == 2


def test_a_missing_directory_has_no_dashboard(tmp_path):
    assert dashboards.load_dir(tmp_path / "none") == ([], {})


def test_sub_directories_are_folders_and_a_bad_file_an_error(tmp_path):
    (tmp_path / "team").mkdir()
    (tmp_path / "team" / "a.json").write_text(doc(name="Costs"))
    (tmp_path / "b.json").write_text("{not json")
    found, errors = dashboards.load_dir(tmp_path)
    assert [d.label for d in found] == ["team - Costs"]
    assert list(errors) == [str(tmp_path / "b.json")]


@pytest.mark.parametrize("text, message", [
    ("[]", "not a yamlboard dashboard"),
    (json.dumps({"yamlboard_dashboard": 2, "cells": [{}]}), "not a yamlboard dashboard"),
    (doc(cells=[]), "no cells"),
    (doc(grid={"columns": 0}), "grid columns"),
    (doc(grid={"columns": True}), "grid columns"),
    (doc(grid={"height": 50}), "grid height"),
    (doc(grid=[2]), "not a mapping"),
])
def test_what_is_not_a_dashboard(text, message):
    with pytest.raises(DashboardError, match=message):
        dashboards.load(text)


def test_a_bad_cell_is_an_error_in_its_cell_only(tmp_path):
    (tmp_path / "secret.json").write_text("{}")
    d = dashboards.load(doc(grid={"columns": 2}, cells=[
        {"report": "sales", "width": 9}, "x", {"view": "../secret.json"}, {"view": "missing.json"},
        {"view": 3}, {"title": "no report"}]), base=tmp_path / "sub")
    sales, x, outside, missing, bad, none = d.cells
    assert sales.error is None and sales.width == 2                    # clamped to the grid
    assert "not a cell" in x.error
    assert "outside" in outside.error
    assert "missing.json" in missing.error
    assert "neither a file nor a view" in bad.error
    assert none.error == "no report"


def test_a_dashboard_opened_from_a_disk_reads_no_view_file():
    cell = dashboards.load(doc(cells=[{"view": "views/sales-by-region.json"}])).cells[0]
    assert "written in" in cell.error


def test_cells_fill_the_grid_row_by_row():
    a, b, c, d = Cell("a"), Cell("b"), Cell("c", width=2), Cell("d")
    assert dashboards.grid_rows([a, b, c, d], 2) == [[a, b], [c], [d]]
    assert dashboards.grid_rows([a, c, b], 3) == [[a, c], [b]]


def test_the_plan_takes_the_view_over_the_report(reports):
    cell = dashboards.load_dir(DASHBOARDS)[0][0].cells[0]
    p = dashboards.plan(cell, reports["sales"])
    assert (p.kind, p.row, p.column, [m.alias for m in p.measures]) == (ChartType.COLUMN_STACKED, "order_date",
                                                                         "region", ["sum_amount"])
    assert p.grains == {"order_date": Grain.MONTH} and p.colors == {"region": {"North": "#d00000"}}
    assert p.period.startswith("Last 12 months (") and p.skipped == []
    assert p.keys["sales:chart"] is ChartType.COLUMN_STACKED                  # to open it on the Reports page


def test_no_view_is_the_report_own_and_a_pie_has_no_split(reports):
    r = reports["sales"]
    p = dashboards.plan(Cell("sales"), r)
    assert (p.kind, p.row, p.column) == (r.view.chart, r.view.rows[0], r.view.columns[0])
    pie = dashboards.plan(Cell("sales", view={"chart": "pie", "row": "region"}), r)
    assert pie.column is None


def test_what_the_report_no_longer_allows_is_skipped(reports):
    p = dashboards.plan(Cell("sales", view={"row": "gone", "measure": "nope", "periods": {"start": "custom"}}),
                        reports["sales"])
    assert len(p.skipped) == 2 and p.row == reports["sales"].view.rows[0]
    assert p.period  # custom dates are not saved: the period the report opens on


def test_the_grain_follows_the_period_when_the_view_sets_none(reports):
    r = reports["sales"]
    p = dashboards.plan(Cell("sales", view={"row": "order_date", "periods": {"start": "last_7_days"}}), r)
    assert p.grains == {"order_date": None}
    from yamlboard import query as q
    params = q.coerce_parameters(r, p.raw_params)
    assert dashboards.with_grains(p, r, params).grains == {"order_date": Grain.DAY}


def test_the_clock_set_to_a_day_ends_the_period_on_it(reports, monkeypatch):
    from yamlboard import times

    monkeypatch.setenv(times.TODAY_VAR, "2026-08-17")
    p = dashboards.plan(Cell("sales", view={"periods": {"start": "last_3_months"}}), reports["sales"])
    assert (p.raw_params["start"], p.raw_params["end"]) == (date(2026, 5, 17), date(2026, 8, 17))
    assert p.period == "Last 3 months (2026-05-17 to 2026-08-17)"


def test_a_dashboard_made_from_saved_views():
    view = (DASHBOARDS / "views" / "sales-by-region.json").read_bytes()
    made, skipped = dashboards.skeleton("Mine", [("a.json", view), ("b.json", b"{}"), ("c.json", b"no")], 3)
    assert made["grid"]["columns"] == 3 and [c["report"] for c in made["cells"]] == ["sales"]
    assert [s.split(":")[0] for s in skipped] == ["b.json", "c.json"]
    d = dashboards.load(settings.dumps(made))                                  # it opens as it is
    assert d.name == "Mine" and d.cells[0].view["row"] == "order_date"


# --- the page ------------------------------------------------------------------

@pytest.fixture
def board(monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(EXAMPLES))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    at.switch_page("board_pages/dashboard.py")
    return at


def charts_of(app):
    return app.get("arrow_vega_lite_chart") or app.get("vega_lite_chart")


def test_the_dashboard_page_draws_every_cell(board):
    board.run()
    # The sidebar warns that the examples name `rights` without an access.yml: the page itself warns of nothing.
    assert not board.exception and not board.error and not board.main.warning
    assert board.title[0].value == "Overview"
    specs = [json.loads(c.proto.spec) for c in charts_of(board)]
    assert len(specs) == 3
    scale = specs[0]["encoding"]["color"]["scale"]
    assert scale["range"][scale["domain"].index("North")] == "#d00000"        # the view's colour
    assert all(s["height"] == 300 for s in specs)


def test_the_cells_queries_run_side_by_side(board, monkeypatch):
    """Each query waits until all three cells' are running: one after the other, the first would never return."""
    import threading

    from yamlboard import board as yb

    real, ready = yb.fetch, threading.Barrier(3, timeout=10)

    def together(*args):
        ready.wait()
        return real(*args)

    monkeypatch.setattr(yb, "fetch", together)
    board.run()
    assert not board.exception and not board.error
    assert len(charts_of(board)) == 3


def test_the_captions_say_when_the_clock_is_set(board, monkeypatch):
    from yamlboard import times

    monkeypatch.setenv(times.TODAY_VAR, "2026-08-17")
    board.run()
    assert not board.exception
    assert any("Last 12 months (2025-08-17 to 2026-08-17)" in c.value for c in board.caption)


def test_a_cell_opens_its_view_on_the_reports_page(board):
    board.run()
    board.button(key="dashboard:1:open").click().run()
    assert board.session_state["report"] == "sales"
    assert board.session_state["sales:chart"] is ChartType.DONUT


def test_a_click_low_on_an_open_dashboard_waits_for_no_screen_above(board, monkeypatch):
    """*Open on the Reports page* of the last of 20 charts took 1 s in place of 0.15: the screens above it were drawn first."""
    drawn = []
    in_order = first_screen.in_order
    monkeypatch.setattr(first_screen, "in_order", lambda parts, start, **kw: drawn.append(len(parts)) or in_order(parts, start, **kw))
    board.session_state[first_screen.WINDOW] = (300, False)
    board.run()
    assert drawn[0] > 1
    board.run()
    assert drawn[1:] == [1]
    board.button(key="dashboard:1:open").click().run()
    assert board.session_state["report"] == "sales"
    board.switch_page("board_pages/dashboard.py").run()
    assert drawn[-1] == drawn[0]  # it opens again, at its top


def test_reset_colours_where_a_legend_names_a_few(board, monkeypatch):
    """Of a dashboard being edited: the chart's own colour comes back, and no other stays."""
    from tests.test_app import legend_colours

    monkeypatch.setattr(charts, "NAMED", 2)
    board.run()
    board.button(key="dashboard:edit").click().run()
    before = legend_colours(board)
    other = next(v for v in ("South", "East", "West") if v not in before)
    d = next(d for d in dashboards.load_dir(DASHBOARDS)[0] if d.name == "Overview")
    prefix = f"dash:{d.label}:{d.sig}:"
    board.session_state[prefix + "colors"] = {"region": {other: "#123456"}}
    board.run()
    assert legend_colours(board)[other] == "#123456" and "North" in before
    board.button(key=prefix + "color_reset").click().run()
    assert legend_colours(board) == before and not board.exception


def test_no_dashboard_says_how_to_make_one(board, monkeypatch, tmp_path):
    (tmp_path / "datasources.yml").write_text((EXAMPLES / "datasources.yml").read_text())
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    board.run()
    assert not board.exception
    assert board.info[0].value.startswith("No dashboard")


# --- settings, variables, sizes ------------------------------------------------



def test_settings_and_variables_are_read_from_the_file():
    d = dashboards.load(doc(
        settings={"period": "custom", "start": "2026-01-01", "end": "2026-03-31", "grain": "week"},
        variables=[{"field": "region", "values": ["North"]}],
        cells=[{"report": "sales", "height": 500, "settings": {"chart": "line", "hide_partial": True}},
               {"report": "sales", "height": 9999}]))
    assert d.settings == Settings("custom", (date(2026, 1, 1), date(2026, 3, 31)), Grain.WEEK)
    assert d.variables == [Variable("region", ("North",))]
    first, second = d.cells
    assert first.height == 500 and first.settings == Settings(chart=ChartType.LINE, hide_partial=True)
    assert second.height == dashboards.HEIGHTS[1] and second.key == 1             # clamped, its place kept
    assert d.sig and d.sig != dashboards.load(doc()).sig                           # a changed file starts over


@pytest.mark.parametrize("over, message", [
    ({"settings": {"period": "fortnight"}}, "period"),
    ({"settings": {"period": "custom", "start": "2026-02-01"}}, "start and an end"),
    ({"settings": {"period": "custom", "start": "2026-02-01", "end": "2026-01-01"}}, "starts after"),
    ({"settings": {"grain": "decade"}}, "grain"),
    ({"settings": {"hide_partial": "yes"}}, "true or false"),
    ({"settings": {"colour": "red"}}, "unknown settings"),
    ({"variables": [{"values": ["x"]}]}, "a field name"),
    ({"variables": [{"field": "region"}, {"field": "region"}]}, "two variables"),
])
def test_what_is_not_a_setting(over, message):
    with pytest.raises(DashboardError, match=message):
        dashboards.load(doc(**over))


def test_a_bad_cell_setting_is_an_error_in_its_cell():
    cell = dashboards.load(doc(cells=[{"report": "sales", "settings": {"chart": "radar"}}])).cells[0]
    assert "chart" in cell.error


def test_the_chart_settings_win_over_the_dashboard_ones():
    shared = Settings("last_month", grain=Grain.WEEK, hide_partial=True)
    mine = Settings(grain=Grain.DAY, chart=ChartType.LINE)
    assert mine.over(shared) == Settings("last_month", None, Grain.DAY, ChartType.LINE, True)
    custom = Settings("custom", (date(2026, 1, 1), date(2026, 1, 9))).over(shared)
    assert custom.period == "custom" and custom.dates == (date(2026, 1, 1), date(2026, 1, 9))


def test_the_plan_takes_the_settings_over_the_view(reports):
    cell = dashboards.load_dir(DASHBOARDS)[0][0].cells[0]                      # monthly, last year, stacked
    p = dashboards.plan(cell, reports["sales"], Settings("last_3_months", grain=Grain.WEEK, chart=ChartType.LINE,
                                                         hide_partial=True))
    assert (p.kind, p.grains, p.hide_partial) == (ChartType.LINE, {"order_date": Grain.WEEK}, True)
    assert p.period.startswith("Last 3 months (")
    assert p.keys["sales:period:start"] == "last_3_months" and p.unapplied == []


def test_custom_dates_and_what_the_report_cannot_take(reports):
    r = reports["sales"]
    p = dashboards.plan(Cell("sales", view={"row": "order_date"}), r,
                        Settings("custom", (date(2026, 1, 1), date(2026, 2, 1))))
    assert (p.raw_params["start"], p.raw_params["end"]) == (date(2026, 1, 1), date(2026, 2, 1))
    assert p.period == "2026-01-01 to 2026-02-01" and p.keys["sales:range:start"] == (date(2026, 1, 1), date(2026, 2, 1))
    hour = dashboards.plan(Cell("sales", view={"row": "order_date"}), r, Settings("last_hour", grain=Grain.MINUTE))
    assert len(hour.unapplied) == 2                                           # a date range, a date field: no hour
    assert hour.period != "Last hour" and hour.grains["order_date"] is None


def test_a_variable_replaces_the_view_filter_on_its_field(reports):
    r = reports["sales"]
    view = {"filters": [{"field": "region", "op": "in", "values": ["South"]},
                        {"field": "channel", "op": "in", "values": ["Web"]}]}
    p = dashboards.plan(Cell("sales", view=view), r, variables=[Variable("region", ("North", "East")),
                                                                Variable("product", ()), Variable("nope", ("x",))])
    assert {(f.field, f.values) for f in p.filters} == {("channel", ("Web",)), ("region", ("North", "East"))}
    assert p.unapplied == ["filter on nope: the report has no such filter"]   # no values: no filter, nothing said


def test_the_dashboard_is_saved_as_shown(tmp_path):
    (tmp_path / "views").mkdir()
    (tmp_path / "views" / "v.json").write_text((DASHBOARDS / "views" / "sales-by-region.json").read_text())
    d = dashboards.load(doc(grid={"columns": 3, "height": 300}, cells=[
        {"view": "views/v.json", "title": "From a file"}, {"report": "sales", "width": 2}]), base=tmp_path)
    a, b = d.cells
    out = dashboards.dump(d, [replace(b, width=1), replace(a, width=3, height=600, settings=Settings(grain=Grain.DAY))],
                          2, 320, Settings("last_month"), [Variable("region", (date(2026, 1, 1),))])
    assert out["grid"] == {"columns": 2, "height": 320} and out["settings"] == {"period": "last_month"}
    assert out["variables"] == [{"field": "region", "values": ["2026-01-01"]}]
    assert out["cells"] == [{"report": "sales"},
                            {"view": "views/v.json", "title": "From a file", "width": 3, "height": 600,
                             "settings": {"grain": "day"}}]
    again = dashboards.load(settings.dumps(out), base=tmp_path)
    assert [c.title for c in again.cells] == [None, "From a file"] and again.cells[1].view["row"] == "order_date"


def overview_prefix() -> str:
    d = dashboards.load_dir(DASHBOARDS)[0][0]
    return f"dash:{d.label}:{d.sig}:"


def test_the_page_offers_the_dashboard_settings_and_applies_them(board):
    board.run()
    assert not board.exception
    board.selectbox(key=overview_prefix() + "grain").set_value(Grain.WEEK).run()
    assert not board.exception and not board.error
    titles = [json.loads(c.proto.spec) for c in charts_of(board)]
    assert len(titles) == 3
    assert any("(week)" in c.value for c in board.caption)


# --- the editor on the page -------------------------------------------------------------------------------------
# AppTest runs no JavaScript: ``arranged`` gives the page what the editor's browser side would send.

@pytest.fixture
def arranged(monkeypatch):
    """Set ``arranged["to"]`` to a function of the layout given: its result is the editor's answer, once."""
    from yamlboard import dashboard_editor

    told = {}

    def edit(layout, reports, worklist, key):
        told["given"], told["reports"] = layout, reports
        change = told.pop("to", None)
        return change and change(layout)

    monkeypatch.setattr(dashboard_editor, "edit", edit)
    return told


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A folder of reports the board edits."""
    shutil.copytree(EXAMPLES, tmp_path / "reports")
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    return tmp_path / "reports"


@pytest.fixture
def editing_board(board, folder, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    return board.run()


def test_a_board_that_does_not_write_says_so_on_the_page(board, monkeypatch):
    """It was said on hover only, while the sidebar asked to save."""
    monkeypatch.delenv("YAMLBOARD_EDIT", raising=False)
    board.run()
    board.button(key="dashboard:new").click().run()
    assert any("--edit" in i.value and "`dashboards/`" in i.value for i in board.main.info)
    [said] = [c.value for c in board.sidebar.caption if c.value.startswith("Editing")]
    assert "download it" in said and "save" not in said


def test_a_board_that_writes_offers_to_save(editing_board):
    at = editing_board
    at.button(key="dashboard:new").click().run()
    assert not at.main.info or not any("--edit" in i.value for i in at.main.info)
    assert any("save it" in c.value for c in at.sidebar.caption)


def filtered(folder, *cells, **more):
    (folder / "dashboards" / "a.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "A", "cells": [{"report": c} for c in cells], **more}), encoding="utf-8")


def test_a_chart_says_which_filter_it_cannot_take(editing_board, folder):
    at = editing_board
    filtered(folder, "sales", "ash-activity", variables=[{"field": "region", "values": ["East"]}])
    at.run()
    at.selectbox(key="dashboard").set_value("A").run()
    assert at.title[0].value == "A" and not at.exception
    said = {c.value.partition(" by ")[0]: "Dashboard filter not applied: Region" in c.value for c in at.main.caption}
    assert said["Sum of Amount"] is False and said["Row count"] is True
    assert not any("not applied" in m.value for m in at.markdown)  # said once
    at.multiselect(key=next(m.key for m in at.multiselect if m.key.endswith("var:region"))).set_value([]).run()
    assert not any("not applied" in c.value for c in at.main.caption)


def test_a_filters_values_are_shown_as_text(editing_board, folder):
    """A value is the data's, or whoever picked it wrote it: never an image or a link of the page."""
    at = editing_board
    filtered(folder, "sales", variables=[{"field": "region", "values": ["![i](http://e.example/p.png)", "[Sign in](http://e.example/)"]}])
    at.run()
    at.selectbox(key="dashboard").set_value("A").run()
    said = [c.value for c in at.main.caption if "Sign in" in c.value]
    assert said and not at.exception
    assert not any("](" in c.replace("\\]\\(", "") or "http://e" in c for c in said)


def test_a_filter_no_report_allows_is_not_offered(editing_board, folder):
    """The field was filterable when the dashboard was made."""
    at = editing_board
    filtered(folder, "sales", variables=[{"field": "region"}, {"field": "seller", "values": ["Ana"]}])
    at.run()
    at.selectbox(key="dashboard").set_value("A").run()
    assert [m.label for m in at.main.multiselect] == ["Region"] and not at.exception
    assert any("A dashboard filter is not applied" in c.value and "seller" not in c.value for c in at.main.caption)
    assert not any("Not shown to readers" in c.value for c in at.main.caption)
    at.button(key="dashboard:edit").click().run()
    assert any("Not shown to readers" in c.value and "seller" in c.value for c in at.main.caption)
    assert [v.field for v in at.session_state["dash:draft"].dashboard.variables] == ["region", "seller"]


EXCLUDED = """id: margins
title: Margins
sql: select 'Book' as product, 5 as secret, current_date as day, current_date as hidden
result_columns:
  - {name: product, label: Product, filterable: true, groupable: true}
  - {name: secret, label: Secret margin, type: integer, filterable: true, exclude: true}
  - {name: day, type: date, filterable: true}
  - {name: hidden, label: Hidden day, type: date, filterable: true, exclude: true}
view: {rows: [product]}
"""


def test_an_excluded_field_is_no_dashboard_filter(editing_board, folder):
    """``exclude: true``: it was offered, and named under the charts."""
    from yamlboard import board as b

    (folder / "margins.yml").write_text(EXCLUDED, encoding="utf-8")
    assert dashboards.filter_titles([parse_report(EXCLUDED)]) == {"product": "Product", "day": "day"}
    filtered(folder, "margins", "sales", variables=[{"field": "secret", "values": [5]}])
    b._workspace.clear()
    at = editing_board
    at.run()
    at.selectbox(key="dashboard").set_value("A").run()
    shown = [e.value for kind in (at.main.caption, at.main.markdown) for e in kind] + [m.label for m in at.main.multiselect]
    assert not at.exception and sum("A dashboard filter is not applied" in x for x in shown) == 2
    assert not any("secret" in x.lower() for x in shown)


def test_an_excluded_date_does_not_count_for_the_period():
    """The report had two dates, one that nobody sees: the period filtered neither, and named both."""
    p = dashboards.plan(Cell("margins"), parse_report(EXCLUDED), Settings("last_month"))
    assert p.period_filter.field == "day" and not dashboards.not_applied(p) and not p.unapplied


def test_a_chart_says_that_it_cannot_take_the_period(editing_board, folder):
    """Its badge did, which emails and HTML files have not."""
    at = editing_board
    filtered(folder, "sales", settings={"period": "last_hour"})
    at.run()
    at.selectbox(key="dashboard").set_value("A").run()
    assert not at.exception and any("Period not applied: Last hour" in c.value for c in at.main.caption)


def report_card(key, report="sales"):
    return Card("new-" + key, "Any", source=f"report:{report}")


def saved(folder, name):
    return json.loads((folder / "dashboards" / name).read_text(encoding="utf-8"))


def test_a_kpi_card_has_its_own_period_in_the_editor(editing_board, arranged):
    at = editing_board
    at.button(key="dashboard:new").click().run()
    arranged["to"] = lambda layout: replace(layout, cards=(report_card("1"),), selected="new-1")
    at.run()
    d = at.session_state["dash:draft"].dashboard
    k = f"dash:{d.label}:{d.sig}:cnew-1:"
    at.selectbox(key=k + "e:chart").set_value(ChartType.KPI).run()
    assert not at.exception and not at.error and at.metric
    assert not [s for s in at.selectbox if s.label in ("Group by", "Split by")]
    at.selectbox(key=k + "period").set_value("last_month").run()
    assert not at.exception and any("One month to today" in c.value for c in at.caption)


def test_a_new_dashboard_is_built_and_saved(editing_board, arranged, folder):
    at = editing_board
    at.button(key="dashboard:new").click().run()
    assert at.title[0].value == "New dashboard" and at.button(key="dashboard:write").disabled
    assert "None" not in [m.value.strip("`") for m in at.markdown]  # an expression alone on its line is written on the page
    assert {"report:sales", "report:planning"} <= {c.key for c in arranged["reports"]}
    arranged["to"] = lambda layout: replace(layout, cards=(report_card("1"), replace(report_card("2"), width=2)),
                                            selected="new-1")
    at.run()
    d = at.session_state["dash:draft"].dashboard
    prefix = f"dash:{d.label}:{d.sig}:"
    chart = prefix + "cnew-1:e:"
    at.text_input(key=chart + "title").set_value("By region").run()
    at.selectbox(key=chart + "chart").set_value(ChartType.DONUT).run()
    at.selectbox(key=chart + "row").set_value("region").run()
    at.multiselect(key=chart + "measures").set_value(["count"]).run()
    assert not at.exception and not at.error and len(charts_of(at)) == 2
    assert any(c.value.startswith("Row count by Region · Last 12 months (") for c in at.caption)  # the preview
    at.text_input(key=prefix + "name").set_value(" ").run()
    at.button(key="dashboard:write").click().run()
    assert any("give the dashboard a title" in m.value for m in [*at.error, *at.warning, *at.info])
    assert not (folder / "dashboards/new-dashboard.json").exists()
    at.text_input(key=prefix + "name").set_value("Sales, day by day").run()
    at.button(key="dashboard:write").click().run()
    assert not at.exception and at.title[0].value == "Sales, day by day"
    assert at.toast[0].value == "Saved in dashboards/sales-day-by-day.json"
    assert saved(folder, "sales-day-by-day.json")["cells"] == [
        {"report": "sales", "view": {"row": "region", "measures": ["count"]}, "title": "By region",
         "settings": {"chart": "donut"}}, {"report": "sales", "width": 2}]


def test_an_existing_dashboard_is_edited(editing_board, arranged, folder):
    at, file = editing_board, folder / "dashboards" / "overview.json"
    before = json.loads(file.read_text())
    file.write_text(json.dumps({**before, "team": "sales", "cells": [*before["cells"], {"report": "gone", "note": 1}]}))
    view_file = (folder / "dashboards/views/sales-by-region.json").read_bytes()
    at.run()
    at.button(key="dashboard:edit").click().run()
    assert at.button(key="dashboard:discard").label == "Close"
    assert [c.title for c in arranged["given"].cards] == ["Sales", "Orders by product", "Database activity by wait class",
                                                         "gone"]
    arranged["to"] = lambda layout: replace(layout, cards=(
        layout.cards[1], replace(layout.cards[0], width=2, height=600), layout.cards[3]), selected=layout.cards[0].key)
    at.run()
    assert at.button(key="dashboard:discard").label == "Yes, discard them"  # asked first, under Close
    column = next(s for s in at.selectbox if s.label == "Split by")
    column.set_value("channel").run()
    assert 600 in [json.loads(c.proto.spec)["height"] for c in charts_of(at)]
    at.button(key="dashboard:write").click().run()
    assert not at.exception and at.title[0].value == "Overview"
    kept = saved(folder, "overview.json")
    first = before["cells"][1]
    assert kept["cells"][0] == first and kept["cells"][2] == {"report": "gone", "note": 1}  # a broken chart is kept
    assert kept["cells"][1]["view"]["column"] == "channel" and kept["cells"][1]["view"]["row"] == "order_date"
    assert (kept["cells"][1]["report"], kept["cells"][1]["width"], kept["cells"][1]["height"]) == ("sales", 2, 600)
    assert kept["team"] == "sales" and kept["description"] == before["description"]
    assert (folder / "dashboards/views/sales-by-region.json").read_bytes() == view_file  # others may use it


def test_the_same_chart_twice_is_drawn_twice_with_plotly(editing_board, folder, monkeypatch):
    pytest.importorskip("plotly")
    monkeypatch.setenv("YAMLBOARD_CHARTS", "plotly")
    cells = [{"report": "sales"}, {"report": "sales"}, {"report": "planning"}, {"report": "planning"}]
    (folder / "dashboards" / "twice.json").write_text(doc(name="Twice", cells=cells))
    editing_board.run()
    editing_board.selectbox(key="dashboard").set_value("Twice").run()
    assert not editing_board.exception and not editing_board.error
    assert len(editing_board.get("plotly_chart")) == 4


ODD = [
    {"report": "sales", "note": "mine", "width": 2},
    {"report": "gone", "title": "Gone", "settings": {"hide_partial": True, "trim_empty": True, "period": "last_7_days"}},
    "junk", 3, None,
    {"view": "views/missing.json", "height": 450, "title": "Missing"},
    {"report": "sales", "settings": {"hide_partial": False, "period": "last_hour"}, "view": {"row": "region", "zzz": 1}}]


def edit_odd(at, folder, **more):
    """Open the editor on a dashboard with what the page cannot draw or does not know."""
    given = {"yamlboard_dashboard": 1, "name": "Odd", "grid": {"columns": 2, "height": 300, "gap": 7},
             "variables": [{"field": "region", "values": ["North"], "label": "Zone"}, {"field": "order_date", "label": "Day"}],
             "cells": ODD, **more}
    (folder / "dashboards" / "odd.json").write_text(json.dumps(given))
    at.run()
    at.selectbox(key="dashboard").set_value("Odd").run()
    at.button(key="dashboard:edit").click().run()
    d = at.session_state["dash:draft"].dashboard
    return given, f"dash:{d.label}:{d.sig}:"


def test_saving_keeps_what_the_page_does_not_know_or_cannot_draw(editing_board, arranged, folder):
    at = editing_board
    given, prefix = edit_odd(at, folder)
    for card in arranged["given"].cards:  # looking at a chart's settings changes nothing
        arranged["to"] = lambda layout, card=card: replace(layout, selected=card.key)
        at.run()
        assert not at.exception, card
        assert (card.title in ("Sales",)) == any(t.label == "Title of the chart" for t in at.text_input), card
    assert at.button(key="dashboard:discard").label == "Close"
    at.text_input(key=prefix + "name").set_value("Odd 2").run()
    at.button(key="dashboard:write").click().run()
    assert not at.exception and saved(folder, "odd.json") == {**given, "name": "Odd 2"}


def test_what_is_no_chart_does_not_stop_a_title_from_being_saved():
    junk = dashboards.load(doc(cells=["junk"])).cells[0]
    assert dashboards.with_view(junk, "Hello", {"row": "region"}) == junk


def test_a_period_picked_to_read_is_not_written(editing_board, arranged, folder):
    at, before = editing_board, saved(folder, "overview.json")
    at.selectbox(key=overview_prefix_of(at) + "period").set_value("last_7_days").run()
    at.button(key="dashboard:edit").click().run()
    prefix = overview_prefix_of(at)
    assert at.selectbox(key=prefix + "period").value != "last_7_days"
    assert at.button(key="dashboard:discard").label == "Close"
    at.text_input(key=prefix + "description").set_value("New").run()
    at.button(key="dashboard:write").click().run()
    assert saved(folder, "overview.json") == {**before, "description": "New"}


def overview_prefix_of(at) -> str:
    return next(s.key for s in at.selectbox if s.label == "Period" and s.key.startswith("dash:")).removesuffix("period")


def test_a_copy_that_was_not_written_the_first_time_keeps_its_name(editing_board, arranged, folder, monkeypatch):
    from yamlboard import editing

    at, file, write = editing_board, folder / "dashboards" / "overview.json", editing.save
    at.button(key="dashboard:edit").click().run()
    file.write_text(file.read_text().replace("at a glance", "today"))
    at.button(key="dashboard:write").click().run()

    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(editing, "save", full)
    at.button(key="dashboard:copy").click().run()
    assert "disk full" in at.error[0].value
    monkeypatch.setattr(editing, "save", write)
    at.button(key="dashboard:copy").click().run()
    assert at.title[0].value == "Overview (copy)" == saved(folder, "overview-copy.json")["name"]


def test_reports_of_the_same_title_are_told_apart(editing_board, arranged):
    at = editing_board
    at.button(key="dashboard:new").click().run()
    notes = {c.key: (c.title, c.note) for c in arranged["reports"]}
    assert notes["report:sales"] == ("Sales", "")
    assert notes["report:pg-activity"] == ("Database activity", "pg-activity")


def test_closing_the_editor_writes_nothing(editing_board, arranged, folder):
    at, file = editing_board, folder / "dashboards" / "overview.json"
    before = file.read_bytes()
    at.button(key="dashboard:edit").click().run()
    arranged["to"] = lambda layout: replace(layout, cards=layout.cards[:1])
    at.run()
    assert len(charts_of(at)) == 1
    at.button(key="dashboard:discard").click().run()
    assert len(charts_of(at)) == 3 and at.title[0].value == "Overview" and file.read_bytes() == before


def test_a_file_someone_else_changed_is_not_overwritten(editing_board, arranged, folder):
    at, file = editing_board, folder / "dashboards" / "overview.json"
    at.button(key="dashboard:edit").click().run()
    arranged["to"] = lambda layout: replace(layout, cards=layout.cards[:2])
    at.run()
    theirs = file.read_text().replace("at a glance", "today")
    file.write_text(theirs)
    at.button(key="dashboard:write").click().run()
    assert any("changed by someone else" in w.value for w in at.warning) and len(charts_of(at)) == 2
    at.button(key="dashboard:copy").click().run()
    assert file.read_text() == theirs and len(saved(folder, "overview-copy.json")["cells"]) == 2
    assert at.title[0].value == "Overview (copy)"


def test_without_edit_the_dashboard_is_downloaded(board, arranged):
    board.run()
    before = {p: p.read_bytes() for p in DASHBOARDS.rglob("*.json")}
    board.button(key="dashboard:edit").click().run()
    assert not board.exception and "dashboard:write" not in [b.key for b in board.button]
    [download] = [b for b in board.get("download_button") if b.proto.label == "Download"]
    assert not download.proto.disabled
    assert {p: p.read_bytes() for p in DASHBOARDS.rglob("*.json")} == before


def test_a_report_is_sent_to_a_dashboard(editing_board, arranged, folder):
    from streamlit.testing.v1 import AppTest

    def page():
        import streamlit as st

        from yamlboard import board, drafts

        report = board.workspace().reports["sales"]
        st.session_state.setdefault("sales:chart", "bar")
        st.session_state.setdefault("sales:row", "region")
        drafts.send_to_dashboard(st, report)
        st.json(st.session_state.get(drafts.INCOMING, []))

    at = AppTest.from_function(page, default_timeout=60).run()
    assert at.selectbox[0].options[0] == "A new dashboard" and "Overview" in at.selectbox[0].options
    at.selectbox[0].set_value("Overview").run()
    at.button(key="yb:send:sales:add").click().run()  # its page switch has no page to go to in this test
    draft, sent = at.session_state["dash:draft"], at.session_state["dash:incoming"]
    assert sent == [{"report": "sales", "title": None, "view": {"chart": "bar", "row": "region"}, "settings": {}}]
    editing_board.session_state["dash:draft"], editing_board.session_state["dash:incoming"] = draft, sent
    editing_board.run()
    assert not editing_board.exception and len(charts_of(editing_board)) == 4
    given = arranged["given"]
    assert (given.cards[-1].kind, given.selected) == ("bar", given.cards[-1].key)


def test_two_dashboards_of_the_same_name_are_both_listed(tmp_path):
    for name in ("a", "b"):
        (tmp_path / f"{name}.json").write_text(doc(name="Same"))
    assert [d.label for d in dashboards.load_dir(tmp_path)[0]] == ["Same (a.json)", "Same (b.json)"]


@pytest.mark.parametrize("name, taken, file", [
    ("Sales by day", [], "sales-by-day.json"), ("Été / hiver", ["ETE-HIVER.json"], "ete-hiver-2.json"),
    ("../../etc", [], "etc.json"), ("日本", [], "dashboard.json"), ("x" * 200, [], "x" * 60 + ".json")])
def test_a_new_dashboard_s_file_name(name, taken, file):
    assert dashboards.file_name(name, taken) == file


def test_a_custom_period_being_picked_is_not_saved():
    assert Settings("custom").to_dict() == {}
    assert dashboards.read_settings(Settings("custom", (date(2026, 1, 1), date(2026, 1, 2))).to_dict()).dates


def test_a_cell_the_page_cannot_draw_is_saved_as_the_file_has_it():
    d = dashboards.load(doc(cells=["oops", {"report": "sales", "settings": {"period": "bogus"}}, {"report": "sales"}]))
    out = dashboards.dump(d, d.cells, 2, 320, Settings(), [])
    assert out["cells"] == ["oops", {"report": "sales", "settings": {"period": "bogus"}}, {"report": "sales"}]


def test_custom_dates_the_report_rules_refuse_are_not_applied(reports):
    r = reports["sales"]                                                       # max_days 366
    p = dashboards.plan(Cell("sales"), r, Settings("custom", (date(2020, 1, 1), date(2026, 1, 1))))
    assert p.raw_params["start"] != date(2020, 1, 1) and p.unapplied[0].startswith("dates 2020-01-01")


def test_back_to_the_dashboard_drops_the_chart_own_file_settings(board, tmp_path, monkeypatch):
    shutil.copytree(EXAMPLES, tmp_path / "r")
    (tmp_path / "r" / "dashboards" / "overview.json").write_text(doc(
        settings={"grain": "month"}, cells=[{"report": "sales", "view": {"row": "order_date"},
                                             "settings": {"grain": "week", "chart": "line"}}]))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path / "r"))
    board.run()
    assert any("(week)" in c.value for c in board.caption)
    d = dashboards.load_dir(tmp_path / "r" / "dashboards")[0][0]
    k = f"dash:{d.label}:{d.sig}:c0:"
    assert not [w for w in board.button if w.key == k + "clear"] and not [w for w in board.selectbox if w.key == k + "grain"], "closed"
    board.session_state[f"dashboard:{d.label}:c0:tune"] = True
    board.run()
    assert board.selectbox(key=k + "grain").value == "week"
    assert any(c.value == "Settings of its own: 2" for c in board.caption)
    board.button(key=k + "clear").click().run()
    assert not board.exception and any("(month)" in c.value for c in board.caption)


def test_the_editor_drops_a_period_and_a_step_the_chart_offers_no_more(editing_board, folder):
    """The editor shows a chart's settings without their menu."""
    at = editing_board
    (folder / "dashboards" / "overview.json").write_text(doc(cells=[{"report": "sales", "view": {"row": "order_date"}}]))
    at.run()
    at.button(key="dashboard:edit").click().run()
    d = dashboards.load_dir(folder / "dashboards")[0][0]
    p = f"dash:{d.label}:{d.sig}:"
    for name, value in (("c0:grain", "minute"), ("c0:period", "last_hour"), ("selected", 0)):
        at.session_state[p + name] = value
    at.run()
    assert not at.exception
    for name, label in (("c0:grain", "Minute"), ("c0:period", "Last hour")):
        box = at.selectbox(key=p + name)
        assert box.value == "\0unset" and label not in box.options


def test_what_is_picked_for_a_chart_stays_once_its_settings_are_closed(board, tmp_path, monkeypatch):
    shutil.copytree(EXAMPLES, tmp_path / "r")
    (tmp_path / "r" / "dashboards" / "overview.json").write_text(doc(
        settings={"grain": "month"}, cells=[{"report": "sales", "view": {"row": "order_date"}, "settings": {"chart": "line"}}]))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path / "r"))
    board.run()
    d = dashboards.load_dir(tmp_path / "r" / "dashboards")[0][0]
    menu, k = f"dashboard:{d.label}:c0:tune", f"dash:{d.label}:{d.sig}:c0:"
    board.session_state[menu] = True
    board.run()
    board.selectbox(key=k + "grain").set_value("week").run()
    for shut in (False, False):
        board.session_state[menu] = shut
        board.run()
        assert not [w for w in board.selectbox if w.key == k + "grain"]
        assert not board.exception and any("(week)" in c.value for c in board.caption)
    board.session_state[menu] = True
    board.run()
    assert board.selectbox(key=k + "grain").value == "week"


def test_a_step_the_chart_offers_no_more_goes_back_to_the_dashboards_with_its_settings_closed(board, tmp_path, monkeypatch):
    shutil.copytree(EXAMPLES, tmp_path / "r")
    (tmp_path / "r" / "dashboards" / "overview.json").write_text(doc(cells=[{"report": "sales", "view": {"row": "order_date"}}]))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path / "r"))
    board.run()
    d = dashboards.load_dir(tmp_path / "r" / "dashboards")[0][0]
    k = f"dash:{d.label}:{d.sig}:c0:"
    board.session_state[k + "grain"], board.session_state[k + "period"] = "minute", "last_hour"
    board.run()
    assert not board.exception and board.session_state[k + "grain"] != "minute"
    assert board.session_state[k + "period"] != "last_hour"


# --- colours ---------------------------------------------------------------------

def test_colours_are_read_from_the_file():
    d = dashboards.load(doc(colors={"region": {"North": "#D00", "South": "#00cc00"}, "product": {}}))
    assert d.colors == {"region": {"North": "#dd0000", "South": "#00cc00"}}


@pytest.mark.parametrize(("colors", "message"), [
    ({"region": "red"}, "a mapping of fields"),
    ({"region": {"North": "red"}}, "not a #rrggbb"),
    ({"*": {"*": "#d00000"}}, "one series"),
])
def test_what_is_not_a_colour(colors, message):
    with pytest.raises(DashboardError, match=message):
        dashboards.load(doc(colors=colors))


def test_a_value_has_one_colour_on_every_chart(reports):
    r = reports["sales"]
    red = Cell("sales", view={"column": "region", "colors": {"region": {"North": "#d00000"}}})
    blue = Cell("sales", view={"column": "region", "colors": {"region": {"North": "#0000dd", "South": "#00cc00"}}})
    plain = Cell("sales", view={"chart": "pie", "row": "region"})
    hues = dashboards.palette([(red, r), (blue, r), (plain, r)])
    assert hues["region"] == {"North": "#d00000", "South": "#00cc00"}          # the first chart's wins
    assert dashboards.plan(plain, r, colors=hues).colors["region"] == hues["region"]
    assert dashboards.plan(blue, r, colors=hues).colors["region"]["North"] == "#d00000"
    own = dashboards.palette([(red, r)], {"region": {"North": "#123456"}})    # the dashboard's over the views'
    p = dashboards.plan(red, r, colors=own)
    assert p.colors["region"]["North"] == "#123456" and p.keys["sales:colors"] == p.colors


def test_a_report_colours_are_the_dashboard_ones_unless_a_view_sets_one(reports):
    ash = reports["ash-activity"]
    field = next(f for f in ash.fields if f.colors)
    hues = dashboards.palette([(Cell("ash-activity"), ash)])
    assert hues[field.name] == field.colors


def test_the_dashboard_colours_are_saved():
    d = dashboards.load(doc())
    out = dashboards.dump(d, d.cells, 2, 320, Settings(), [], {"region": {"North": "#d00000"}, "product": {}})
    assert out["colors"] == {"region": {"North": "#d00000"}}
    assert dashboards.load(settings.dumps(out)).colors == {"region": {"North": "#d00000"}}
    assert "colors" not in dashboards.dump(d, d.cells, 2, 320, Settings(), [])


def test_the_page_colours_a_value_on_every_chart(board, tmp_path, monkeypatch):
    shutil.copytree(EXAMPLES, tmp_path / "r")
    (tmp_path / "r" / "dashboards" / "overview.json").write_text(doc(cells=[
        {"view": "views/sales-by-region.json"}, {"report": "sales", "view": {"chart": "pie", "row": "region"}}]))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path / "r"))
    board.run()

    def north() -> list[str]:
        out = []
        for c in charts_of(board):
            scale = json.loads(c.proto.spec)["encoding"]["color"]["scale"]
            out.append(scale["range"][scale["domain"].index("North")])
        return out

    assert north() == ["#d00000", "#d00000"]                                   # the first view's, on the pie too
    d = dashboards.load_dir(tmp_path / "r" / "dashboards")[0][0]
    prefix = f"dash:{d.label}:{d.sig}:"
    board.button(key="dashboard:edit").click().run()
    board.selectbox(key=prefix + "color_field").set_value("region").run()
    board.selectbox(key=prefix + "color_value:region").set_value("North").run()
    board.color_picker(key=prefix + "color:region:North:#d00000").pick("#123456").run()
    assert not board.exception and north() == ["#123456", "#123456"]
    assert board.session_state[prefix + "colors"] == {"region": {"North": "#123456"}}  # saved with the dashboard
    board.button(key=prefix + "color_reset").click().run()
    assert north() == ["#d00000", "#d00000"]


def test_the_values_to_colour_do_not_depend_on_which_chart_finished_first():
    one = dashboards.colourable({"region": dict.fromkeys(["South", "North"])}, {"region": {"East": "#d00000"}})
    other = dashboards.colourable({"region": dict.fromkeys(["North", "South"])}, {"region": {"East": "#d00000"}})
    assert one == other == {"region": ["East", "North", "South"]}


def test_a_field_with_no_value_is_not_offered_for_colouring():
    assert dashboards.colourable({"region": {}}, {}) == {}          # a chart split by region, filtered down to no row
    assert dashboards.colourable({"region": {}}, {"kind": {"a": "#d00000"}}) == {"kind": ["a"]}


# --- map cells -----------------------------------------------------------------

def test_a_cell_draws_the_map_its_view_was_saved_on(reports):
    places, sales = reports["places"], reports["sales"]
    assert dashboards.plan(Cell("places", view={"views": {"basic": ["Map"]}}), places).mode == "Map"
    assert dashboards.plan(Cell("places"), places).mode == "Map"                     # opened as the Reports page does
    assert dashboards.plan(Cell("places", view={"views": {"basic": ["Chart"]}}), places).mode == "Chart"
    both = dashboards.plan(Cell("places", view={"views": {"basic": ["Map", "Chart"]}}), places)
    assert both.mode == "Chart"                                                       # a cell is one picture
    assert dashboards.plan(Cell("sales", view={"views": {"basic": ["Map"]}}), sales).mode == "Chart"   # no map section
    p = dashboards.plan(Cell("places", view={"views": {"basic": ["Map"]}}), places)
    assert dashboards.chart_title(p, places).endswith("by place")


@pytest.mark.parametrize("mode, points", [("aggregate", False), ("auto", True)])
def test_the_dashboard_page_draws_a_map_cell(tmp_path, monkeypatch, mode, points):
    from streamlit.testing.v1 import AppTest

    from yamlboard import maps

    reports_dir = tmp_path / "reports"
    shutil.copytree(EXAMPLES, reports_dir)
    text = (reports_dir / "places.yml").read_text(encoding="utf-8")
    assert "mode: aggregate" in text
    (reports_dir / "places.yml").write_text(text.replace("mode: aggregate", f"mode: {mode}"), encoding="utf-8")
    (reports_dir / "dashboards" / "maps.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "Maps", "grid": {"columns": 2, "height": 400},
        "cells": [{"report": "places", "view": {"views": {"basic": ["Map"]}}}, {"report": "sales"}]}), encoding="utf-8")
    drawn = []
    monkeypatch.setattr(maps, "map_chart", lambda cells, spec, measure, **kw: drawn.append(
        (len(cells), kw["height"], kw["points"])))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(reports_dir))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    at.switch_page("board_pages/dashboard.py")
    at.run()                                                  # "Maps" sorts before "Overview": it opens first
    assert at.title[0].value == "Maps" and not at.exception and not at.error
    assert len(drawn) == 1 and drawn[0][0] > 1000 and drawn[0][1:] == (400, points)
    assert len(charts_of(at)) == 1                            # the sales cell is still a chart


# --- filters on the cell ---------------------------------------------------------

def test_a_filter_is_said_as_the_cell_shows_it(reports):
    r = reports["sales"]
    f = dashboards.filter_text
    assert f(q.Filter("region", "in", ("North", "South")), r) == "Region: North, South"
    assert f(q.Filter("region", "not_in", ("East",)), r) == "Region not East"
    assert f(q.Filter("amount", "between", (10, 50)), r) == "Amount: 10 to 50"
    assert f(q.Filter("amount", "not_between", (10, 50)), r) == "Amount not: 10 to 50"
    assert f(q.Filter("region", "is_null"), r) == "Region is empty"
    assert f(q.Filter("region", "not_null"), r) == "Region is not empty"
    assert f(q.Filter("region", "contains", ("N",)), r) == "Region contains N"
    assert f(q.Filter("region", "in", tuple("ABCDEFG")), r) == "Region: A, B, C, D +3"
    assert f(q.Filter("nowhere", "in", ("x",)), r) == "nowhere: x"
    assert f(q.Filter("amount", "between", (10, None)), r) == "Amount: from 10"
    assert f(q.Filter("amount", "between", (None, 50)), r) == "Amount: up to 50"
    from datetime import datetime
    assert f(q.Filter("order_date", "between", (date(2026, 1, 1), datetime(2026, 2, 1, 13, 30))), r) == \
        "Order date: 2026-01-01 to 2026-02-01 13:30"


def test_a_labels_braces_are_not_read_again(reports):
    raw = reports["sales"].model_dump(mode="json", by_alias=True, exclude_unset=True)
    for f in raw["fields"]:
        if f["name"] == "region":
            f["label"] = "Zone {values}"
    r = type(reports["sales"]).model_validate(raw)
    assert dashboards.filter_text(q.Filter("region", "contains", ("N",)), r) == "Zone {values} contains N"


def test_a_range_in_french(reports, monkeypatch):
    from yamlboard import i18n
    with i18n.spoken("fr"):
        between = [dashboards.filter_text(q.Filter(f, "between", v), reports["sales"]) for f, v in
                   (("amount", (10, 20)), ("order_date", (date(2026, 1, 1), date(2026, 1, 31))))]
    assert [t.split(": ")[1] for t in between] == ["10 à 20", "01/01/2026 au 31/01/2026"]


def test_a_cell_says_its_own_filters(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    reports_dir = tmp_path / "reports"
    shutil.copytree(EXAMPLES, reports_dir)
    (reports_dir / "dashboards" / "filtered.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "Filtered", "grid": {"columns": 1, "height": 300},
        "cells": [{"report": "sales", "view": {"filters": [{"field": "region", "op": "in", "values": ["North"]}]}}]}),
        encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(reports_dir))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    at.switch_page("board_pages/dashboard.py")
    at.run()
    assert at.title[0].value == "Filtered" and not at.exception
    assert any("Region: North" in c.value for c in at.caption)


# --- one date picker for the cells -----------------------------------------------

def test_a_variable_on_a_date_field_filters_each_chart_between_its_days(reports):
    r = reports["sales"]
    days = (date(2026, 1, 1), date(2026, 2, 1))
    p = dashboards.plan(Cell("sales"), r, variables=[Variable("order_date", days)])
    assert q.Filter("order_date", "between", days) in p.filters and not p.unapplied
    iso = dashboards.plan(Cell("sales"), r, variables=[Variable("order_date", ("2026-01-01", "2026-02-01"))])
    assert q.Filter("order_date", "between", days) in iso.filters           # as a file writes them
    assert Variable("order_date", days).to_dict() == {"field": "order_date", "values": ["2026-01-01", "2026-02-01"]}
    one = dashboards.plan(Cell("sales"), r, variables=[Variable("order_date", ("2026-01-01",))])
    assert one.unapplied == ["filter on order_date: a date field takes two days, from and to"]
    assert not any(f.field == "order_date" for f in one.filters)
    back = dashboards.plan(Cell("sales"), r, variables=[Variable("order_date", ("2026-03-31", "2026-01-01"))])
    assert back.unapplied == ["filter on order_date: the first day is after the last"]


def test_the_page_filters_every_cell_on_a_date_variable(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    reports_dir = tmp_path / "reports"
    shutil.copytree(EXAMPLES, reports_dir)
    (reports_dir / "dashboards" / "dated.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "Dated", "grid": {"columns": 2, "height": 300},
        "variables": [{"field": "order_date", "values": ["2026-01-01", "2026-02-01"]}],
        "cells": [{"report": "sales"}, {"report": "sales", "view": {"chart": "donut", "row": "product"}}]}),
        encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(reports_dir))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    at.switch_page("board_pages/dashboard.py")
    at.run()
    assert at.title[0].value == "Dated" and not at.exception and not at.error
    assert len(at.date_input) >= 1                                           # one picker, not one a cell
    assert sum("Order date: 2026-01-01 to 2026-02-01" in c.value for c in at.caption) == 2
    picker = next(d for d in at.date_input if d.label.startswith("Order date"))
    picker.set_value((date(2026, 3, 1), date(2026, 3, 31))).run()
    assert not at.exception
    assert sum("Order date: 2026-03-01 to 2026-03-31" in c.value for c in at.caption) == 2


def test_a_date_variable_written_as_timestamps_or_badly_does_not_stop_the_page(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    reports_dir = tmp_path / "reports"
    shutil.copytree(EXAMPLES, reports_dir)
    for name, values in (("a", ["2026-01-01T00:00:00Z", "2026-03-31T00:00:00Z"]), ("b", ["2026-01-01", "soon"]),
                         ("c", [None, "2026-03-31"])):
        (reports_dir / "dashboards" / f"{name}.json").write_text(json.dumps({
            "yamlboard_dashboard": 1, "name": name, "grid": {"columns": 1, "height": 300},
            "variables": [{"field": "order_date", "values": values}], "cells": [{"report": "sales"}]}), encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(reports_dir))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    at.switch_page("board_pages/dashboard.py")
    at.run()                                                                   # "a" opens first
    assert at.title[0].value == "a" and not at.exception
    assert any("Order date: 2026-01-01 to 2026-03-31" in c.value for c in at.caption)
    for name in ("b", "c"):
        picker = next(s for s in at.sidebar.selectbox if s.label == "Dashboard")
        picker.select(next(o for o in picker.options if o.endswith(name))).run()
        assert at.title[0].value == name and not at.exception, name


def test_a_dashboard_chart_sorts_its_bars_by_value(folder):
    text = doc(cells=[{"report": "sales", "settings": {"sort_by_value": True}}, {"report": "sales"}])
    d = dashboards.load(text, folder)
    reports = Workspace.open(EXAMPLES).reports
    assert [dashboards.plan(c, reports["sales"], c.settings).fmt.sort_by_value for c in d.cells] == [True, False]
    assert d.cells[0].settings.to_dict() == {"sort_by_value": True}


PARTIAL = """id: gaps
title: Gaps
sql: >-
  select d::date as d, v from (select unnest(range(date '2026-01-10', date '2026-02-01', interval 1 day)) as d, 'a' as v
  union all select unnest(range(date '2026-03-01', date '2026-04-01', interval 1 day)), unnest(['a', 'b'])
  union all select unnest(range(date '2026-04-01', date '2026-04-06', interval 1 day)), 'b') t
result_columns:
  - {name: d, type: date, groupable: true, grains: [month]}
  - {name: v, groupable: true}
view: {rows: [d], columns: [v], chart: line, measures: [{field: "*"}]}
"""


def test_the_page_says_what_a_chart_leaves_out(folder, board, monkeypatch):
    """January and April are cut, each with one value of the two: the empty cells drawn for the other are not counted."""
    (folder / "gaps.yml").write_text(PARTIAL, encoding="utf-8")
    for f in (folder / "dashboards").glob("*.json"):
        f.unlink()
    (folder / "dashboards" / "gaps.json").write_text(doc(cells=[
        {"report": "gaps", "settings": {"hide_partial": True}}, {"report": "gaps"}]), encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    board.run()
    assert not board.exception and len(charts_of(board)) == 2
    assert [c.value for c in board.caption if "partial" in c.value] == ["2 partial hidden"]
    assert not any("empty cells" in c.value for c in board.caption)
    monkeypatch.setattr(charts, "fill", lambda *_, **__: None)
    board.run()
    assert not board.exception and len([c for c in board.caption if "would pass 10,000 groups" in c.value]) == 2


@pytest.mark.parametrize("was, now, hidden", [("'b') t", "'b') t where v = 'none'", []), ("d::date", "current_date", ["3 partial hidden"])])
def test_a_chart_with_no_row_says_nothing_of_its_cells(folder, board, monkeypatch, was, now, hidden):
    """No row at all, or only rows of this month, partial and so hidden: there is nothing to draw, as on the report."""
    (folder / "gaps.yml").write_text(PARTIAL.replace(was, now), encoding="utf-8")
    for f in (folder / "dashboards").glob("*.json"):
        f.unlink()
    (folder / "dashboards" / "gaps.json").write_text(doc(
        cells=[{"report": "gaps", "settings": {"hide_partial": True}}]), encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setattr(charts, "fill", lambda *_, **__: None)
    board.run()
    assert not board.exception and not any("would pass" in c.value for c in board.caption)
    assert [c.value for c in board.caption if "partial" in c.value] == hidden


# --- graphs --------------------------------------------------------------------------------------------------------

CHAIN = """id: {id}
title: {id}
sql: select * from (values ('b', 'a', 'waiting', 30), ('c', 'b', 'waiting', 20), ('d', 'c', 'waiting', 10)) t(s, t, k, n) where n > {over}
result_columns:
  - {{name: s, filterable: true}}
  - {{name: t}}
  - {{name: k}}
  - {{name: n, type: integer, measures: [max]}}
graph: {{source: s, target: t, source_kind: k}}
view: {{measures: [{{field: n, aggregation: max}}]}}
"""
ON_GRAPH = {"views": {"basic": ["Graph"]}}


@pytest.fixture
def chains(folder):
    for name, over in (("chain", 0), ("nobody", 99)):
        (folder / f"{name}.yml").write_text(CHAIN.format(id=name, over=over), encoding="utf-8")
    return folder


def test_a_cell_is_a_graph_only_when_its_view_says_so(chains):
    report = Workspace.open(chains).reports["chain"]
    def mode(view):
        return dashboards.plan(Cell("chain", view=view), report).mode
    assert [mode(v) for v in ({}, ON_GRAPH, {"views": {"basic": ["Chart", "Graph"]}})] == ["Chart", "Graph", "Chart"]
    # a report whose page opens on the graph says so when it is added; another one says nothing
    assert dashboards.new_cell(report) == {"report": "chain", "view": {"views": {"basic": ["Graph"], "advanced": ["Graph"]}}}
    assert dashboards.new_cell(Workspace.open(chains).reports["sales"]) == {"report": "sales"}


def test_a_dashboard_draws_a_graph_and_says_when_nobody_waits(board, chains, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(chains))
    (chains / "dashboards" / "locks.json").write_text(doc(name="Locks", cells=[
        {"report": "chain", "view": ON_GRAPH}, {"report": "nobody", "view": ON_GRAPH}, {"report": "chain"}]))
    board.run()
    board.selectbox(key="dashboard").set_value("Locks").run()
    assert not board.exception and not board.error and not board.main.warning
    drawn = board.get("graphviz_chart")
    assert len(drawn) == 1 and drawn[0].proto.spec.count("->") == 3   # the third cell shows its number, as before
    assert any(x.startswith("Max of n by link · as of ") for x in [c.value for c in board.caption])
    assert sum("No links to show" in m.value for m in board.markdown) == 1 and len(board.metric) == 1


def test_the_table_of_a_cell_has_what_the_cell_was_given_to_draw(board, chains, monkeypatch):
    """Not the row more that a query asks for, to know that some are left out."""
    from yamlboard import chart_table
    from yamlboard import query as q

    (chains / "planning.yml").write_text((EXAMPLES / "planning.yml").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(chains))
    monkeypatch.setattr(q, "MAX_BARS", 3)
    monkeypatch.setattr(q, "MAX_EDGES", 2)
    given = {}
    monkeypatch.setattr(chart_table, "button", lambda slot, table, name, key, fm: given.update({name: len(table())}))
    (chains / "dashboards" / "most.json").write_text(doc(name="Most", cells=[
        {"report": "chain", "view": ON_GRAPH}, {"report": "planning", "view": {"views": {"basic": ["Gantt"]}}}]))
    board.run()
    board.selectbox(key="dashboard").set_value("Most").run()
    assert not board.exception and not board.error
    assert given == {"Max of n by link": 2, "Schedule by Task": 3}


def test_a_graph_added_in_the_editor_is_saved_as_one(chains, editing_board, arranged):
    at = editing_board
    at.button(key="dashboard:new").click().run()
    arranged["to"] = lambda layout: replace(layout, cards=(report_card("1", "chain"),), selected="new-1")
    at.run()
    assert not at.exception and at.get("graphviz_chart")
    shown = next(s for s in at.get("button_group") if s.label == "View")
    assert shown.value == "Graph"
    at.button(key="dashboard:write").click().run()
    assert not at.exception
    cell = saved(chains, "my-dashboard.json")["cells"][0]
    assert cell["report"] == "chain" and cell["view"]["views"]["basic"] == ["Graph"]
