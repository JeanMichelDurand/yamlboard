"""The report editor (report_editor.py, report_forms.py): a report changed from its own page, and a new one."""

import json
import pickle
import shutil
from pathlib import Path

import pandas as pd
import pytest
import yaml

from tests.conftest import EXAMPLES
from tests.test_unsaved import browser_tab  # noqa: F401 — the fixture
from yamlboard import board, editing, page_parts, report_editor, unsaved, yaml_edit
from yamlboard import report_forms as forms
from yamlboard.schema import ChartType, ReportError, load_report, parse_report

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    out = tmp_path / "reports"
    shutil.copytree(EXAMPLES, out)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(out))
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    board._workspace.clear()
    yield out
    board._workspace.clear()


@pytest.fixture
def app(folder, monkeypatch):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["report"] = "sales"
    at._patch = monkeypatch
    return at.run()


def keys(at, kind="button"):
    return {w.key for w in at.get(kind)}


def errors(at):
    assert not at.exception, at.exception
    return [e.value for e in at.error]


def edit_table(at, key, **edits):
    """A table changed as the browser says it (``edited_rows``, ``added_rows``, ``deleted_rows``), and the page run.
    AppTest has no data_editor: its state is added to those AppTest sends, for this run and the next ones."""
    if not hasattr(at, "_tables"):
        at._tables, send = {}, type(at._tree).get_widget_states

        def states(tree):
            out = send(tree)
            for wid, state in at._tables.items():
                w = out.widgets.add()
                w.id, w.string_value = wid, json.dumps(state)
            return out
        at._patch.setattr(type(at._tree), "get_widget_states", states)
    wid = next(e.proto.id for e in at.dataframe if f"yb:edit:{key}:" in e.proto.id)
    at._tables[wid] = {"edited_rows": {}, "added_rows": [], "deleted_rows": []} | at._tables.get(wid, {}) | edits
    return at.run()


def not_saved(at):
    """*Save* writes nothing, and the dialog stays."""
    root = Path(editing.root())
    before = {p: p.read_bytes() for p in root.rglob("*.yml")}
    at.button(key="yb:edit_save").click().run()
    return "yb:edit_save" in keys(at) and {p: p.read_bytes() for p in root.rglob("*.yml")} == before


def yaml_area(at):
    return next(w for w in at.text_area if str(w.key).startswith("yb:edit:yaml:"))


def test_no_button_without_edit(app, monkeypatch):
    assert {"yb:edit_open", "yb:edit_new"} <= keys(app)
    monkeypatch.delenv("YAMLBOARD_EDIT")
    app.run()
    assert not {"yb:edit_open", "yb:edit_new"} & keys(app)


@pytest.mark.parametrize("edit", [True, False])
def test_the_chart_shown_sent_to_a_dashboard(app, folder, monkeypatch, edit):
    if not edit:
        monkeypatch.delenv("YAMLBOARD_EDIT")
        app.run()
    files = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    app.text_input(key="yb:send:sales:title").input("Sent").run()
    app.button(key="yb:send:sales:add").click().run()
    assert not errors(app)
    draft = app.session_state["dash:draft"]
    assert draft.dashboard.name == "My dashboard" and "dash:incoming" not in app.session_state
    assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()} == files  # nothing written before they save


def test_one_click_saves_what_was_just_typed(app, folder):
    """The click that leaves a text box: its text and the click come in one run."""
    app.button(key="yb:edit_open").click().run()
    app.text_input(key="yb:edit:title:0").input("One click")
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and "yb:edit_save" not in keys(app) and app.title[0].value == "One click"
    app.button(key="yb:edit_open").click().run()
    area = yaml_area(app)
    area.input(area.value.replace("title: One click", "title: From YAML"))
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and "yb:edit_save" not in keys(app) and app.title[0].value == "From YAML"
    assert "title: From YAML" in (folder / "sales.yml").read_text(encoding="utf-8")


PERIODS = """\
id: sales
title: P
sql: select :a as a, :b as b, :c as c
parameters:
  - {name: a, type: date, default: 2026-01-01}
  - {name: b, type: date, default: 2026-01-02}
  - {name: c, type: integer, default: 5}
result_columns: [{name: a, type: date}, {name: b, type: date}, {name: c, type: integer}]
"""


def test_a_period_typed_survives_a_parameter_changed_after_it(app, folder):
    file = folder / "sales.yml"
    file.write_text(PERIODS, encoding="utf-8")
    board._workspace.clear()
    app.run()
    app.button(key="yb:edit_open").click().run()
    edit_table(app, "ranges", added_rows=[{"start": "a"}])
    assert [e for e in errors(app) if "period" in e] == [
        "A period needs both its start and its end: choose the missing one in Periods."]
    edit_table(app, "ranges", added_rows=[{"start": "a", "end": "b"}])
    assert not errors(app)
    edit_table(app, "parameters", edited_rows={"2": {"name": "d"}})  # the choices of Start and End change
    assert not any("period" in e for e in errors(app)) and "ranges" in yaml_area(app).value
    edit_table(app, "parameters", edited_rows={"0": {"name": "z"}, "2": {"name": "c"}})
    assert any("A period uses `a`" in e for e in errors(app)) and not_saved(app)
    edit_table(app, "parameters", edited_rows={})
    assert not errors(app)
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and "yb:edit_save" not in keys(app)
    assert yaml.safe_load(file.read_text(encoding="utf-8"))["ranges"] == [{"start": "a", "end": "b"}]


OLDER = PERIODS.replace("parameters:", "customParameters:").replace("{name: a, type: date, d", "{mapping: a, type: date, d") + """\
customParametersFormType:
  - {type: OTHER, paramsId: c}  # not ours
  - {type: DATE_RANGE, paramsId: a, optionalParamsId: b}
"""


def test_the_periods_of_an_older_file(app, folder):
    file = folder / "sales.yml"
    file.write_text(OLDER, encoding="utf-8")
    board._workspace.clear()
    app.run()
    app.button(key="yb:edit_open").click().run()
    for added in ([{"name": "d", "type": "date"}], []):  # the table drawn again twice: its line is still the file's
        edit_table(app, "parameters", added_rows=added)
        assert not_saved(app)
    edit_table(app, "ranges", edited_rows={"0": {"start": "b", "end": "a"}})
    assert not errors(app)
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and "yb:edit_save" not in keys(app)
    doc = yaml.safe_load(file.read_text(encoding="utf-8"))
    assert {tuple(sorted(r.items())) for r in doc["customParametersFormType"]} == {
        (("paramsId", "c"), ("type", "OTHER")),
        (("optionalParamsId", "a"), ("paramsId", "b"), ("type", "DATE_RANGE"))}
    spans = forms.range_frame(parse_report(OLDER))
    assert forms.with_ranges(yaml.safe_load(OLDER), spans, spans.drop(index=0))["customParametersFormType"] == [
        {"type": "OTHER", "paramsId": "c"}]


def test_cancel_stays_whatever_a_form_raises(app, folder, monkeypatch):
    monkeypatch.setattr(report_editor, "_settings", lambda *a: {}["x"])
    before = (folder / "sales.yml").read_bytes()
    app.button(key="yb:edit_open").click().run()
    assert any("cannot be edited here" in e for e in errors(app))
    app.button(key="yb:edit_cancel").click().run()
    assert not errors(app) and "yb:edit_cancel" not in keys(app) and (folder / "sales.yml").read_bytes() == before


def test_a_title_changed_and_saved(app, folder):
    file = folder / "sales.yml"
    before = file.read_text(encoding="utf-8")
    app.button(key="yb:edit_open").click().run()
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and any("Nothing to save" in i.value for i in app.info)
    app.text_input(key="yb:edit:title:0").input("Sales: 2026").run()
    assert not errors(app) and file.read_text(encoding="utf-8") == before
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and "yb:edit_save" not in keys(app)
    assert app.title[0].value == "Sales: 2026"
    lines = set(file.read_text(encoding="utf-8").splitlines()) ^ set(before.splitlines())
    assert lines == {"title: Sales", "title: 'Sales: 2026'"}


def test_the_pickers_show_a_new_label(app, folder):
    app.button(key="yb:edit_open").click().run()
    area = yaml_area(app)
    area.input(area.value.replace("label: Region", "label: Area")).run()
    app.button(key="yb:edit_save").click().run()
    picker = app.selectbox(key="sales:col")
    # Told to show it: a browser keeps the old label of a value that stays the same
    assert not errors(app) and "Area" in picker.options and picker.proto.set_value


def test_cancel_writes_nothing(app, folder):
    before = (folder / "sales.yml").read_bytes()
    app.button(key="yb:edit_open").click().run()
    app.text_input(key="yb:edit:title:0").input("Other").run()
    app.button(key="yb:edit_cancel").click().run()
    assert "yb:edit_save" in keys(app) and any("not saved" in m.value for m in app.markdown)  # asked first
    app.button(key="yb:edit_keep").click().run()
    assert "yb:edit_discard" not in keys(app) and app.text_input(key="yb:edit:title:0").value == "Other"
    app.button(key="yb:edit_cancel").click().run()
    app.button(key="yb:edit_discard").click().run()
    assert not errors(app) and app.title[0].value == "Sales" and (folder / "sales.yml").read_bytes() == before
    app.button(key="yb:edit_open").click().run()
    app.button(key="yb:edit_cancel").click().run()
    assert "yb:edit_save" not in keys(app)  # nothing changed: nothing asked
    app.button(key="yb:edit_open").click().run()
    app.text_input(key="yb:edit:title:0").input("Other").run()
    app.button(key="yb:edit_cancel").click().run()
    app.text_input(key="yb:edit:title:0").input("Sales").run()  # undone by hand: the dialog does not close by itself
    assert "yb:edit_save" in keys(app) and "yb:edit_discard" not in keys(app)


def test_an_emptied_sql_says_what_is_wrong(app):
    app.button(key="yb:edit_open").click().run()
    app.text_area(key="yb:edit:sql:0").input("").run()
    assert not app.exception and app.error and not any("only its YAML" in e.value for e in app.error)


def test_blank_lines_after_the_sql_are_left_out(app, folder):
    file = folder / "sales.yml"
    app.button(key="yb:edit_open").click().run()
    area = app.text_area(key="yb:edit:sql:0")
    app.text_area(key="yb:edit:sql:0").input(area.value.rstrip() + "\n-- end\n\n\n").run()
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and "yb:edit_save" not in keys(app)
    assert load_report(file).sql.rstrip("\n").endswith("-- end")


@pytest.mark.parametrize("title", ["Channels", "Access", "Datasources", "Taken"])
def test_a_new_report_never_takes_a_name_that_is_not_read(folder, title):
    (folder / "taken.yaml").write_text("id: other\n")
    name = title.lower() + "-2"
    assert forms.new_file(folder, title, set()) == (name, name + ".yml")


def test_the_page_s_view_becomes_the_opening_one(app, folder):
    app.selectbox(key="sales:chart").set_value(ChartType.BAR).run()
    app.button(key="yb:edit_open").click().run()
    app.button(key="yb:edit_view").click().run()
    assert not errors(app) and app.button(key="yb:edit_view").disabled
    app.button(key="yb:edit_save").click().run()
    assert not errors(app)
    assert load_report(folder / "sales.yml").view.chart is ChartType.BAR
    assert app.selectbox(key="sales:chart").value is ChartType.BAR


def test_the_sql_is_tested_and_the_report_follows_it(app, folder):
    app.button(key="yb:edit_open").click().run()
    sql = app.text_area(key="yb:edit:sql:0")
    sql.input("select nothing from nowhere").run()
    app.button(key="yb:edit_run").click().run()
    assert any("nowhere" in e for e in errors(app))
    app.text_area(key="yb:edit:sql:0").input(
        "SELECT order_date, region, amount, 1 AS extra FROM "
        "(VALUES (current_date, 'North', 3)) t(order_date, region, amount) WHERE region = :zone").run()
    assert any("zone" in e for e in errors(app)) and not_saved(app)
    app.button(key="yb:edit_params").click().run()
    app.text_input(key="report_param:sales:zone").input("North").run()
    app.button(key="yb:edit_run").click().run()
    assert not any("zone" in e for e in errors(app))
    app.button(key="yb:edit_columns").click().run()
    names = [f["name"] for f in yaml.safe_load(yaml_area(app).value)["result_columns"]]
    assert "extra" in names


def test_several_statements_are_not_run(app, folder, monkeypatch):
    """Neither to test them nor to save: what the second one writes stays."""
    from yamlboard import report_editor

    for name in ("columns_for", "engine_at"):
        monkeypatch.setattr(report_editor, name, lambda *_: pytest.fail("it was run"))
    before = (folder / "sales.yml").read_bytes()
    app.run()
    app.button(key="yb:edit_open").click().run()
    sql = next(t for t in app.text_area if str(t.key).startswith("yb:edit:sql:"))
    sql.input(sql.value + "\n) x; create table pwned as select 1 a; select * from (select 1 as n").run()
    app.button(key="yb:edit_run").click().run()
    assert any("a report is one query" in e for e in errors(app))
    app.button(key="yb:edit_save").click().run()
    assert any("Not saved" in e for e in errors(app)) and not app.exception and (folder / "sales.yml").read_bytes() == before


def test_the_dialog_closes_once_the_folder_has_access_rules(app, folder, rerun_fragment):
    """It reruns alone, without the page's sign-in, and it runs SQL."""
    app.button(key="yb:edit_open").click().run()
    rerun_fragment(app, 0)
    assert "yb:edit_save" in keys(app)
    (folder / "access.yml").write_text("providers: [google]\n", encoding="utf-8")
    rerun_fragment(app, 0)
    assert "yb:edit_save" not in keys(app) and "yb:edit" not in app.session_state


def test_an_invalid_yaml_is_never_saved(app, folder):
    before = (folder / "sales.yml").read_bytes()
    app.button(key="yb:edit_open").click().run()
    text = yaml_area(app).value
    yaml_area(app).input(text + "\nview: {rows: [nope]}\n").run()
    assert errors(app) and not_saved(app)
    yaml_area(app).input(text + "\nview: [").run()
    assert errors(app) and not_saved(app)
    yaml_area(app).input(text.replace("as amount\n", "as total\n", 1)).run()
    assert not errors(app)
    app.button(key="yb:edit_save").click().run()  # it loads, but its query has no such column
    assert "the query does not run" in errors(app)[0] and (folder / "sales.yml").read_bytes() == before


def test_a_file_changed_meanwhile_is_not_overwritten(app, folder):
    app.button(key="yb:edit_open").click().run()
    app.text_input(key="yb:edit:title:0").input("Mine").run()
    (folder / "sales.yml").write_text((folder / "sales.yml").read_text() + "# theirs\n")
    app.button(key="yb:edit_save").click().run()
    assert "changed by someone else" in errors(app)[0] and (folder / "sales.yml").read_text().endswith("# theirs\n")


def test_filters_stay_after_a_save(app):
    from yamlboard.query import Filter
    app.session_state["sales:filters"] = [Filter("region", "in", ("North",))]
    app.button(key="yb:edit_open").click().run()
    app.text_input(key="yb:edit:title:0").input("Kept").run()
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and app.session_state["sales:filters"] == [Filter("region", "in", ("North",))]


def test_a_field_the_page_shows_is_taken_out(app, folder):
    from yamlboard.query import Filter
    app.selectbox(key="sales:col").select("channel").run()
    app.session_state["sales:filters"] = [Filter("channel", "in", ("web",)), Filter("region", "in", ("North",))]
    app.button(key="yb:edit_open").click().run()
    doc = yaml.safe_load(yaml_area(app).value)
    doc["result_columns"] = [f for f in doc["result_columns"] if f["name"] != "channel"]
    del doc["translations"]["fr"]["fields"]["channel"]
    yaml_area(app).input(yaml_edit.rewrite(yaml_area(app).value, doc)).run()
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and app.session_state["sales:filters"] == [Filter("region", "in", ("North",))]
    assert app.selectbox(key="sales:col").value != "channel"


def test_comments_that_go_are_told_before_saving(app, folder):
    file = folder / "sales.yml"
    text = file.read_text(encoding="utf-8")
    file.write_text(text.replace("  columns: [region]\n", "  columns:\n    # one line a region\n    - region\n"))
    app.selectbox(key="sales:col").select("product").run()
    app.button(key="yb:edit_open").click().run()
    app.button(key="yb:edit_view").click().run()
    assert not errors(app) and any("# one line a region" in w.value for w in app.warning)
    app.button(key="yb:edit_cancel").click().run()
    assert "# one line a region" in file.read_text(encoding="utf-8")


def test_a_new_report_from_a_query(app, folder):
    app.button(key="yb:edit_new").click().run()
    app.text_input(key="yb:edit_title").input("Sales").run()
    app.segmented_control(key="yb:edit_from").set_value("A query").run()
    app.text_area(key="yb:edit_query").input("SELECT 'a' AS kind, 3 AS amount").run()
    app.button(key="yb:edit_continue").click().run()
    assert not errors(app)
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and app.session_state["report"] == "sales-2"
    assert load_report(folder / "sales-2.yml").title == "Sales"


# --- what the forms write ---------------------------------------------------------------------------------------------

def test_a_field_s_line_is_the_only_one_written(folder):
    text = (folder / "sales.yml").read_text(encoding="utf-8")
    report, doc = parse_report(text), yaml.safe_load(text)
    frame = page_parts.field_frame(report)
    before = page_parts.field_edits(frame)
    assert forms.with_fields(doc["result_columns"], before, before) == doc["result_columns"]
    frame.loc[0, "label"] = "When"
    out = yaml_edit.rewrite(text, {**doc, "result_columns": forms.with_fields(doc["result_columns"], before, page_parts.field_edits(frame))})
    assert parse_report(out).fields[0].label == "When"
    assert set(out.splitlines()) ^ set(text.splitlines()) == {"    label: Order date", "    label: When"}

    items = [{"mapping": "a", "type": "date", "agregationLigne": True, "grains": "all"}, {"name": "b", "groupable": True, "rule": 1}]
    edit = {"label": "", "type": "date", "visible": True, "filterable": False, "groupable_rows": True,
            "groupable_columns": False, "grains": [], "measures": ["count"]}
    was = {"a": edit, "b": edit | {"groupable_columns": True}}
    assert forms.with_fields(items, was, {"a": edit | {"groupable_columns": True}, "b": edit | {"type": "number"}}) == [
        {"mapping": "a", "type": "date", "grains": "all", "groupable": True},
        {"name": "b", "rule": 1, "type": "number", "groupable_rows": True}]


PARAMS = """\
id: r
title: R
sql: select :a as a, :b as b, :c as c
parameters:
  - {mapping: a, type: date, note: mine}  # kept
  - {name: b, type: date, required: true}
  - {name: c, type: integer, default: 5}
ranges: [{paramsId: a, end: b}]
result_columns: [{name: a}, {name: b}, {name: c}]
"""


def test_parameters_and_ranges():
    report, doc = parse_report(PARAMS), yaml.safe_load(PARAMS)
    before = forms.parameter_frame(report)
    assert forms.with_parameters(doc["parameters"], before, before) == doc["parameters"]
    after = before.copy()
    after.loc[0, "name"], after.loc[1, "required"], after.loc[2, "default"] = "z", False, "7"
    after.loc[3] = ["d", pd.NA, "string", pd.NA, pd.NA]
    after.loc[4] = [pd.NA] * 5
    assert forms.with_parameters(doc["parameters"], before, after) == [
        {"mapping": "z", "type": "date", "note": "mine"}, {"name": "b", "type": "date"},
        {"name": "c", "type": "integer", "default": 7}, {"name": "d", "type": "string"}]
    assert [p["name"] for p in forms.with_parameters(doc["parameters"], before, before.drop(index=0))] == ["b", "c"]
    spans = forms.range_frame(report)
    changed = spans.copy()
    changed.loc[0, "field"] = "a"
    assert forms.with_ranges(doc, spans, changed)["ranges"] == [{"paramsId": "a", "end": "b", "field": "a"}]
    empty = parse_report("id: r\ntitle: R\nsql: select 1 as a\nresult_columns: [{name: a}]")
    assert forms.range_frame(empty).empty and forms.with_parameters([], forms.parameter_frame(empty), after.loc[[3]]) == [
        {"name": "d", "type": "string"}]


@pytest.mark.parametrize("change, tab", [
    ({"view": {"rows": ["nope"]}}, "Chart"), ({"sql": "select :x as a"}, "SQL"), ({"sql": "select 1 as a"}, "SQL"),
    ({"ranges": [{"start": "q", "end": "a"}]}, "Settings"), ({"result_columns": [{"name": "a", "type": "nope"}]}, "Fields"),
    ({"map": {"lat": "x", "lon": "y"}}, "YAML"), ({"parameters": [{"type": "date"}]}, "Settings")])
def test_a_mistake_is_shown_in_its_tab(change, tab):
    with pytest.raises(ReportError) as e:
        parse_report(yaml.safe_dump(yaml.safe_load(PARAMS) | change), "report")
    assert tab in {forms.tab_of(p) for p in forms.problems_of(e.value)}


def frames(what):
    """The tables anywhere in ``what``."""
    if isinstance(what, pd.DataFrame):
        return [what]
    parts = what.values() if isinstance(what, dict) else what if isinstance(what, list | tuple) else ()
    return [f for p in parts for f in frames(p)]


def test_a_report_is_there_after_a_reload_without_its_rows(app, browser_tab):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    at = app
    at.button(key="yb:edit_open").click().run()
    assert not unsaved._KEPT  # nothing changed yet
    at.text_input(key="yb:edit:title:0").input("Not saved").run()
    at.button(key="yb:edit_run").click().run()
    assert at.session_state[report_editor.STATE]["test"]["result"].shape[0]
    (kept,) = [pickle.loads(k.what) for k in unsaved._KEPT.values()]
    assert "title: Not saved" in kept["base"] and not frames(kept) and "test" not in kept

    again = AppTest.from_file(str(APP), default_timeout=60).run()  # opens on another report: it goes to the one edited
    assert not again.exception and again.title[0].value == "Sales"
    assert next(w for w in again.text_input if str(w.key).startswith("yb:edit:title:")).value == "Not saved"
    again.button(key="yb:edit_cancel").click().run()
    again.button(key="yb:edit_discard").click().run()
    assert "yb:edit_save" not in keys(again) and not unsaved._KEPT


def test_a_draft_is_not_put_back_once_the_board_edits_no_file(app, browser_tab, monkeypatch):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    app.button(key="yb:edit_open").click().run()
    app.text_input(key="yb:edit:title:0").input("Not saved").run()
    monkeypatch.delenv("YAMLBOARD_EDIT")
    again = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not again.exception and "yb:edit_save" not in keys(again)


def test_a_new_report_s_query_is_there_after_a_reload(app, browser_tab):  # noqa: F811
    from streamlit.testing.v1 import AppTest

    app.button(key="yb:edit_new").click().run()
    app.segmented_control(key="yb:edit_from").set_value("A query").run()
    app.text_area(key="yb:edit_query").input("select 1 as one").run()
    again = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not again.exception and again.text_area(key="yb:edit_query").value == "select 1 as one"


def picker(at, kind, name):
    return next(w for w in at.get(kind) if str(w.key).startswith(f"yb:edit:opening:{name}:"))


def test_the_opening_chart_is_picked_in_its_tab(app, folder):
    before = yaml.safe_load((folder / "sales.yml").read_text(encoding="utf-8"))
    app.button(key="yb:edit_open").click().run()
    picker(app, "selectbox", "chart").set_value(ChartType.COLUMN_STACKED).run()
    picker(app, "multiselect", "measures").set_value(["sum_amount", "count"]).run()
    assert picker(app, "toggle", "split_first").value is True  # a second measure leaves the split
    picker(app, "selectbox", "column").set_value("product").run()
    assert not errors(app)
    app.button(key="yb:edit_save").click().run()
    assert not errors(app) and "yb:edit_save" not in keys(app)
    after = yaml.safe_load((folder / "sales.yml").read_text(encoding="utf-8"))
    view = after.pop("view")
    assert (view.pop("chart"), view.pop("columns"), view.pop("split_first")) == ("column-stacked", ["product"], True)
    assert view.pop("measures") == [{"field": "amount", "aggregation": "sum"}, {"field": "*"}]
    was = before.pop("view")
    assert view == {k: v for k, v in was.items() if k not in ("chart", "columns", "measures")} and after == before


def test_a_field_ticked_is_offered_for_the_opening_chart(app):
    app.button(key="yb:edit_open").click().run()
    assert "quantity" not in picker(app, "selectbox", "row").options
    edit_table(app, "fields", edited_rows={"4": {"rows": True}})
    assert "Quantity" in picker(app, "selectbox", "row").options
    picker(app, "selectbox", "row").set_value("quantity").run()
    assert not errors(app) and yaml.safe_load(yaml_area(app).value)["view"]["rows"] == ["quantity"]


def test_a_measure_no_longer_allowed_is_told_not_dropped(app):
    app.button(key="yb:edit_open").click().run()
    edit_table(app, "fields", edited_rows={"5": {"measures": ["max"]}})
    assert picker(app, "multiselect", "measures").value == ["sum_amount"] and errors(app) and not_saved(app)


def test_an_older_view_is_picked_too():
    text = """\
id: s
title: T
sql: select 1 as a, 2 as b
result_columns:
  - {name: a, groupable: true}
  - {name: b, type: integer, measures: [sum]}
slice: {rows: [{uniqueName: a}], measures: [{uniqueName: b, aggregation: sum}]}
options: {chart: {type: line}}
"""
    report = parse_report(text, "s")
    was = forms.opening(report)
    out = forms.with_opening(forms.load(text), report, was, was | {"chart": ChartType.PIE}, {})
    assert not {"slice", "options"} & set(out) and out["view"]["chart"] == "pie" and out["view"]["rows"] == ["a"]
    assert out["view"]["measures"] == [{"field": "b", "aggregation": "sum"}]


def opened(at):
    """*Open on this chart* open, as the browser says it."""
    at.session_state["yb:edit_opening"] = True
    return at.run()


def test_the_page_s_chart_is_kept_from_the_page(app, folder):
    file = folder / "sales.yml"
    before = file.read_bytes()
    opened(app)
    assert "yb:edit_opening_save" not in keys(app)  # it opens on that chart
    app.selectbox(key="sales:chart").set_value(ChartType.BAR).run()
    opened(app)
    assert any(m.value.startswith("It will open on: **Bar**") for m in app.markdown) and file.read_bytes() == before
    app.session_state["yb:edit_opening"] = True  # AppTest before Streamlit 1.69 forgets it at each run
    app.button(key="yb:edit_opening_save").click().run()
    assert not errors(app) and load_report(file).view.chart is ChartType.BAR


def test_the_fields_tab_tells_of_a_new_column(app):
    app.button(key="yb:edit_open").click().run()
    assert "yb:edit_read" not in keys(app)
    area = app.text_area(key="yb:edit:sql:0")
    area.input(area.value.replace("select order_id,", "select 1 as extra, order_id,", 1)).run()
    assert "yb:edit_read" in keys(app)
    app.button(key="yb:edit_read").click().run()
    assert "yb:edit_read" not in keys(app) and any("`extra`" in w.value for w in app.warning)
    app.button(key="yb:edit_columns_here").click().run()
    assert not errors(app) and "name: extra" in yaml_area(app).value
    assert not {"yb:edit_read", "yb:edit_columns_here"} & keys(app)


def test_the_fields_tab_tells_of_a_query_that_fails(app):
    app.button(key="yb:edit_open").click().run()
    area = app.text_area(key="yb:edit:sql:0")
    area.input(area.value.replace("select order_id,", "select nothing_such, order_id,", 1)).run()
    app.button(key="yb:edit_read").click().run()
    assert any("does not run" in w.value for w in app.warning)


def test_an_empty_title_gives_one_message(app):
    app.button(key="yb:edit_open").click().run()
    app.text_input(key="yb:edit:title:0").input("").run()
    assert errors(app) == ["Give the report a title."] and not_saved(app)
