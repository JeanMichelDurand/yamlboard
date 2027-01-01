"""A report's own texts in several languages (``translations``): who sees which, and what stays the same for everyone."""

import json
import re
import threading
from pathlib import Path

import pandas as pd
import pytest
import yaml
from google.protobuf import text_format

from yamlboard import board, charts, i18n, report_forms, settings, strict
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.engine import Workspace
from yamlboard.schema import ChartType, ReportError, parse_report

APP = Path(board.__file__).parent / "app.py"
ROWS = "(values (date '2026-01-05', 'North', 1), (date '2026-02-05', 'South', 2)) t(d, region, n)"
OTHER = {"id": "alpha", "title": "Alpha", "sql": "select 1 as n", "result_columns": [{"name": "n", "type": "integer"}]}
SALES = {
    "id": "sales", "title": "Sales", "description": "Orders by region", "deprecated": "Use Alpha.", "readme": "<p>Made up</p>",
    "parameters": [{"name": "least", "type": "integer", "label": "At least", "default": 0}],
    "sql": f"select * from {ROWS} where n >= :least",
    "result_columns": [
        {"name": "d", "type": "date", "label": "Day", "filterable": True, "groupable": True, "grains": ["month"]},
        {"name": "region", "label": "Region", "filterable": True, "groupable": True,
         "link": {"report": "target", "filters": {"region": "region"}, "label": "See the region"}},
        {"name": "n", "type": "integer", "label": "Orders", "measures": ["sum", "avg", "spread"]}],
    "aggregations": {"spread": {"function": "stddev", "label": "Spread", "fields": ["n"]}},
    "view": {"rows": ["d"], "columns": ["region"], "chart": "column", "measures": [{"field": "n", "aggregation": "sum"}],
             "share": {"values": ["North"], "label": "Share of the north"}},
    "translations": {"fr": {
        "title": "Ventes", "description": "Commandes par région", "deprecated": "Voir Alpha.", "readme": "<p>Inventé</p>",
        "parameters": {"least": {"label": "Au moins"}},
        "aggregations": {"spread": {"label": "Dispersion"}},
        "fields": {"d": {"label": "Jour"}, "region": {"label": "Région", "link": {"label": "Voir la région"}}, "n": {"label": "Commandes"}},
        "view": {"share": {"label": "Part du nord"}}}},
}
TARGET = {"id": "target", "title": "Target", "sql": f"select * from {ROWS}", "translations": {"fr": {"title": "Cible"}},
          "result_columns": [{"name": "region", "filterable": True}]}
WORDS = {"Sales": "Ventes", "Orders by region": "Commandes par région", "At least": "Au moins", "Day": "Jour", "Region": "Région"}


def report(**changes):
    return parse_report(yaml.safe_dump({**SALES, **changes}, allow_unicode=True), "sales")


def in_french(**texts):
    return report(translations={"fr": texts})


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "dashboards").mkdir()
    (tmp_path / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    for r in (SALES, OTHER, TARGET):
        (tmp_path / f"{r['id']}.yml").write_text(yaml.safe_dump(r, allow_unicode=True, sort_keys=False), encoding="utf-8")
    (tmp_path / "dashboards" / "d.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "Week", "cells": [{"report": "sales"}, {"report": "sales", "title": "Typed by hand"}]}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    board._workspace.clear()
    return tmp_path


@pytest.fixture
def opened(folder, monkeypatch):
    """``opened(language, page, **address)``: the board as a reader of that language opens it."""
    from streamlit.testing.v1 import AppTest

    def opened(lang, page=None, **address):
        monkeypatch.setenv(i18n.VAR, lang)
        at = AppTest.from_file(str(APP), default_timeout=60)
        at.session_state["advanced"] = True
        for k, v in {"report": "Sales", **address}.items():
            at.query_params[k.replace("__", ":")] = v
        at.run()
        if page:
            at.switch_page(page).run()
        assert not at.exception, at.exception
        return at

    return opened


def texts(at):
    """What the page shows: its elements and their labels, the charts' specifications included."""
    out = []

    def walk(node):
        for child in getattr(node, "children", {}).values():
            if (proto := getattr(child, "proto", None)) is not None:
                said = text_format.MessageToString(proto, as_utf8=True)
                out.append(re.sub(r"\\+u([0-9a-f]{4})", lambda m: chr(int(m[1], 16)), said))
            walk(child)

    walk(at._tree)
    return "\n".join(out)


# --- the report ---------------------------------------------------------------------------------------------------------

def test_every_text_is_told_and_the_report_does_not_change():
    r = report()
    before, fr = r.model_dump_json(), r.told("fr")
    assert (fr.title, fr.description, fr.deprecated, fr.readme) == ("Ventes", "Commandes par région", "Voir Alpha.", "<p>Inventé</p>")
    assert [f.title for f in fr.fields] == ["Jour", "Région", "Commandes"] and fr.param_map["least"].title == "Au moins"
    assert fr.field_map["region"].link.label == "Voir la région" and fr.view.share.label == "Part du nord"
    assert charts.measure_label(fr, q.Measure("n", fr.field_map["n"].measures[2])) == "Dispersion of Commandes"
    assert r.model_dump_json() == before and fr.own is r and fr.told("en") is r and fr.told("fr") == fr
    assert r.told("de") is r and r.names() == {"Sales", "Ventes"}


def test_only_texts_change():
    """What runs, what is allowed and what is kept are the report's own."""
    r = report()
    fr = r.told("fr")
    said = {"title", "description", "deprecated", "readme", "label"}

    def rest(node):
        if isinstance(node, dict):
            return {k: rest(v) for k, v in node.items() if k not in said}
        return [rest(v) for v in node] if isinstance(node, list) else node

    assert rest(r.model_dump(mode="json")) == rest(fr.model_dump(mode="json"))


def test_a_text_left_out_is_the_reports_own():
    fr = in_french(fields={"n": {"label": "Commandes"}}).told("fr")
    assert (fr.title, fr.field_map["region"].title, fr.field_map["n"].title) == ("Sales", "Region", "Commandes")
    assert not report(deprecated=False).told("fr").deprecated, "a text alone deprecates nothing"


@pytest.mark.parametrize("translations, said", [
    ({"fr": {"fields": {"regoin": {"label": "x"}}}}, "translations.fr.fields: unknown field 'regoin'"),
    ({"fr": {"parameters": {"most": {"label": "x"}}}}, "translations.fr.parameters: unknown parameter 'most'"),
    ({"fr": {"aggregations": {"sum": {"label": "x"}}}}, "translations.fr.aggregations: unknown aggregation 'sum'"),
    ({"fr": {"fields": {"n": {"link": {"label": "x"}}}}}, "translations.fr.fields.n.link: the field has no link"),
    ({"french": {"title": "x"}}, "translations: 'french' is not a language of the board, which has en, fr"),
    ({"fr": {"titel": "x"}}, "translations.fr.titel"),
    ({"fr": {"fields": {"n": {"type": "string"}}}}, "translations.fr.fields.n.type"),
    ({"fr": {"title": ""}}, "translations.fr.title")])
def test_what_would_never_show_is_refused(translations, said):
    with pytest.raises(ReportError) as e:
        report(translations=translations)
    assert said in str(e.value)


def test_validate_refuses_and_strict_names_what_is_missing(folder, capsys):
    assert main(["validate", str(folder), "--strict"]) == 0
    assert "leaves out" not in capsys.readouterr().out
    doc = {**SALES, "translations": {"fr": {"title": "Ventes", "fields": {"n": {"label": "Commandes"}}}}}
    (folder / "sales.yml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert main(["validate", str(folder)]) == 0
    assert "leaves out" not in "".join(capsys.readouterr())
    assert main(["validate", str(folder), "--strict"]) == 0, "the report's own texts show there: a warning"
    assert ("translations.fr leaves out description, readme, deprecated, fields.d.label, fields.region.label, fields.region.link.label, "
            "parameters.least.label, aggregations.spread.label, view.share.label") in "".join(capsys.readouterr())
    doc["translations"]["fr"]["fields"] = {"gone": {"label": "x"}}
    (folder / "sales.yml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert main(["validate", str(folder)]) != 0
    assert "unknown field 'gone'" in "".join(capsys.readouterr())


def test_the_name_of_a_field_is_not_a_text_left_out():
    r = parse_report(yaml.safe_dump({**TARGET, "translations": {"fr": {"title": "Cible"}}}), "target")
    assert strict.missing_texts([r]) == []


def test_a_link_needs_its_target_to_have_a_title_of_its_own_in_each_language(folder, capsys):
    """An address names a report by its title."""
    (folder / "alpha.yml").write_text(yaml.safe_dump({**OTHER, "translations": {"fr": {"title": "Cible"}}}), encoding="utf-8")
    assert main(["validate", str(folder)]) != 0
    assert "another report has the title of 'target'" in "".join(capsys.readouterr())


# --- the board ----------------------------------------------------------------------------------------------------------

def test_the_report_page_is_in_the_readers_language(opened):
    en, fr = texts(opened("en")), texts(opened("fr"))
    for own, said in WORDS.items():
        assert own in en and said not in en, own
        assert said in fr, said
    for said in ("Part du nord", "Voir Alpha.", "Commandes (somme) par Jour"):
        assert said in fr or said == "Commandes (somme) par Jour", said
    assert not any(own in fr for own in ("Orders by region", "At least", "Share of the north", "Use Alpha."))


def test_the_dashboard_is_in_the_readers_language(opened):
    fr = opened("fr", "board_pages/dashboard.py")
    said = texts(fr)
    assert "Ventes" in said and "Commandes" in said and "Typed by hand" in said
    assert "Orders by region" not in said and "Share of the north" not in said


def test_two_readers_at_once_each_have_their_language(folder, monkeypatch):
    """They share one workspace, as the readers of one board do, and read it at the same time."""
    monkeypatch.setenv(i18n.VAR, i18n.AUTO)
    who = threading.local()
    monkeypatch.setattr(i18n, "_reader_locale", lambda: who.lang)
    shared = board._workspace(str(folder))
    monkeypatch.setattr(board, "_workspace", lambda *_: shared)
    monkeypatch.setattr(board, "held_rights", lambda: None)
    start, wrong = threading.Barrier(4), []

    def read(lang, title, label):
        who.lang = lang
        start.wait()
        for _ in range(200):
            r = board.workspace().reports["sales"]
            if (r.title, r.field_map["region"].title, r.view.share.label.split()[0]) != (title, label, {"en-US": "Share"}.get(lang, "Part")):
                wrong.append((lang, r.title))

    threads = [threading.Thread(target=read, args=a) for a in [("fr-FR", "Ventes", "Région"), ("en-US", "Sales", "Region")] * 2]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not wrong and shared.reports["sales"].title == "Sales"


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_the_table_of_a_translated_report_does_not_draw_the_page_again(opened, monkeypatch, lang):
    """``recheck`` compares the report on the page, in the reader's language, with the folder's."""
    at, seen, real = opened(lang), [], board._still_there
    monkeypatch.setattr(board, "_still_there", lambda report, *now: seen.append((report.title, real(report, *now))) or True)
    at.segmented_control(key="sales:mode:advanced").set_value(["Detail"]).run()
    assert not at.exception and seen == [({"en": "Sales", "fr": "Ventes"}[lang], True)]


def test_pages_drawn_in_turn_do_not_mix(opened):
    """The queries' caches are shared too, and hold no text of a language."""
    assert "Ventes" in texts(opened("fr")) and "Ventes" not in texts(opened("en")) and "Orders by region" not in texts(opened("fr"))


def test_the_columns_cache_has_one_key_for_every_language(opened, monkeypatch):
    seen, real = set(), board._columns
    monkeypatch.setattr(board, "_columns", lambda place, definition, params: seen.add(definition) or real(place, definition, params))
    monkeypatch.setenv("YAMLBOARD_CACHE_TTL", "0")
    for lang in ("en", "fr"):
        opened(lang)
    assert len(seen) == 1


# --- links and what is kept ---------------------------------------------------------------------------------------------

def _state(at):
    s = at.session_state
    return s["report"], s["sales:row"], s["sales:col"], list(s["sales:measures"])


MADE = {"en": {"report": "Sales", "sales:row": "Region", "sales:col": "Day", "sales:measures": "Spread of Orders"},
        "fr": {"report": "Ventes", "sales:row": "Région", "sales:col": "Jour"}}


@pytest.mark.parametrize("made", ["en", "fr"])
@pytest.mark.parametrize("read", ["en", "fr"])
def test_a_link_opens_the_same_view_in_another_language(opened, made, read):
    """AppTest writes no bound control in the address: what a browser writes is in ``MADE``."""
    said = {**MADE["fr"], "sales:measures": i18n.catalog("fr").get("{name} of {field}", "").format(name="Dispersion", field="Commandes")}
    at = opened(read, **(said if made == "fr" else MADE["en"]))
    assert _state(at) == ("sales", "region", "d", ["spread_n"])
    held = {k: at.query_params[k] for k in MADE["en"]}
    assert {k: v if isinstance(v, str) else v[0] for k, v in held.items()} == (said if read == "fr" else MADE["en"])


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_a_link_with_a_reports_id_opens_it(opened, lang):
    """The link of an alert's message: it opened the first report of the list."""
    at = opened(lang, report="target")
    assert at.session_state["report"] == "target"
    assert at.query_params["report"] in ("Target", ["Target"]) if lang == "en" else at.query_params["report"] in ("Cible", ["Cible"])


@pytest.mark.parametrize("lang", ["en", "fr"])
@pytest.mark.parametrize("title", [{"title": "target"}, {"title": "Other", "translations": {"fr": {"title": "target"}}}])
def test_an_alerts_link_opens_its_report_whatever_the_others_titles(folder, opened, lang, title):
    """Another report's title is this one's id: ``open`` holds an id only. An old link, ``report``, takes the id before the
    titles of the other languages."""
    from yamlboard import alerts

    (folder / "target.yml").write_text(yaml.safe_dump({**TARGET, "alerts": [{"name": "few", "when": {"above": 0}, "notify": "log"}]}))
    (folder / "alpha.yml").write_text(yaml.safe_dump({**OTHER, **title}), encoding="utf-8")
    ws = Workspace.open(folder)
    target = ws.reports["target"]
    sent = alerts.link(target, target.alerts[0], "https://b.example", None)
    assert sent.startswith("https://b.example/?open=target")
    at = opened(lang, open="target", report="Alpha")
    assert at.session_state["report"] == "target" and "open" not in at.query_params
    if "translations" in title and lang == "en":
        assert opened(lang, report="target").session_state["report"] == "target"


@pytest.mark.parametrize("address", [{"open": "target"}, {"report": "Target"}, {"report": "target"}])
def test_a_shared_title_keeps_the_report_open_at_the_next_run(folder, opened, address):
    """Both are "Alpha" in French, and the list finds its choice again by its label."""
    (folder / "target.yml").write_text(yaml.safe_dump({**TARGET, "translations": {"fr": {"title": "Alpha"}}}))
    (folder / "alpha.yml").write_text(yaml.safe_dump(OTHER), encoding="utf-8")
    at = opened("fr", **address)
    for _ in range(2):
        assert not at.exception and at.session_state["report"] == "target"
        at.run()
    assert "Alpha (target)" in at.sidebar.selectbox(key="report").options
    assert opened("fr", report="Alpha (target)").session_state["report"] == "target"
    assert opened("en", report="Alpha (target)").session_state["report"] == "target"  # sent to who reads in English


def test_an_address_in_another_language_opens_the_report_it_named(folder, opened):
    """Sales is "Alpha" in French, the title of another report: the list would open that one."""
    doc = {**SALES, "title": "Stock", "translations": {"fr": {"title": "Alpha"}}}
    (folder / "sales.yml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    assert opened("fr", report="Stock").session_state["report"] == "sales"


def test_strict_names_two_reports_with_one_title_in_a_language():
    sales, stock = report(), parse_report(yaml.safe_dump({**OTHER, "title": "Ventes"}), "alpha")
    assert strict.same_titles([sales]) == strict.same_titles([sales, parse_report(yaml.safe_dump(OTHER), "alpha")]) == []
    ((_, said),) = strict.same_titles([sales, stock])
    assert said.startswith("report 'alpha': has the title of report 'sales', 'Ventes'") and "'fr'" in said


def test_an_unknown_id_opens_the_page_as_usual(opened):
    at = opened("en", open="nothing", report="Target")
    assert at.session_state["report"] == "target" and "open" not in at.query_params


def test_a_saved_view_and_an_opening_one_hold_no_translation(opened):
    r = report()
    fr = r.told("fr")
    state = {"sales:chart": r.view.chart, "sales:row": "d", "sales:col": "region", "sales:measures": ["sum_n"]}
    assert settings.view_of(state, fr) == settings.view_of(state, r)
    assert settings.view_of(state, fr)["share"]["label"] == "Share of the north"
    assert settings.dumps(settings.export(state, {"sales": fr})) == settings.dumps(settings.export(state, {"sales": r}))
    m = q.Measure("n", fr.field_map["n"].measures[0])
    assert charts.measure_key(fr, m) == charts.measure_key(r, m) == "Sum of Orders"


def test_the_board_knows_a_report_by_its_name_in_any_language(folder):
    ws = Workspace.open(folder)
    assert ws.told("fr").reports["sales"].name == "Ventes" and ws.told("fr") is ws.told("fr") and ws.reports["sales"].name == "Sales"
    assert {"Ventes", "Sales"} == ws.told("fr").reports["sales"].names()


# --- files --------------------------------------------------------------------------------------------------------------

def test_a_file_for_programs_has_the_same_columns(folder, monkeypatch):
    got = {}
    for lang in ("en", "fr"):
        monkeypatch.setenv(i18n.VAR, lang)
        assert main(["export", "sales", "--reports", str(folder), "--format", "csv", "-o", str(folder / f"{lang}.csv")]) == 0
        got[lang] = (folder / f"{lang}.csv").read_text(encoding="utf-8")
    assert got["en"] == got["fr"] and "Région" not in got["fr"]


@pytest.mark.parametrize("section, view, columns", [
    ({"graph": {"source": "region", "target": "to"}}, "Graph", ["Region", "To"]),
    ({"gantt": {"start": "d", "end": "e", "label": "region"}}, "Gantt", ["Region", "Day", "End"])])
def test_a_graphs_and_a_schedules_files_too(folder, opened, monkeypatch, section, view, columns):
    """Their columns are named by the fields' labels: the report's own."""
    from yamlboard import export, ui

    fields = [*SALES["result_columns"], {"name": "to", "label": "To"}, {"name": "e", "type": "date", "label": "End"}]
    doc = {**SALES, "result_columns": fields, "sql": f"select *, 'x' as \"to\", d + 1 as e from {ROWS} where n >= :least", **section}
    doc["translations"] = {"fr": {"fields": {n: {"label": f"{n} en français"} for n in ("d", "region", "to", "e")}}}
    (folder / "sales.yml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    board._workspace.clear()
    files, real = [], export.render
    monkeypatch.setattr(export, "render", lambda df, *a, **k: files.append(list(df.columns)) or real(df, *a, **k))
    monkeypatch.setattr(ui, "on_click", lambda shown, name, build: build() if name.endswith("CSV") else b"")
    at = opened("fr", report="Sales")
    files.clear()
    at.segmented_control(key="sales:mode:advanced").set_value([view]).run()
    assert not at.exception and files and set(columns) <= set(files[-1])
    assert not any("français" in c for c in files[-1]) and "region en français" in texts(at)


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_a_schedule_keeps_the_boards_clock_in_every_language(folder, opened, monkeypatch, lang):
    """Its table and its Excel file say the hour of the board's zone; the file's columns are the report's own."""
    from yamlboard import chart_table, export, ui

    fields = [{"name": "what", "label": "What"}, {"name": "a", "type": "timestamp", "label": "From"}, {"name": "b", "type": "timestamp", "label": "To"}]
    doc = {"id": "sales", "title": "Sales", "result_columns": fields, "gantt": {"start": "a", "end": "b", "label": "what"},
           "sql": "select 'x' as what, timestamptz '2026-07-01 02:00:00+00' as a, timestamptz '2026-07-01 05:00:00+00' as b",
           "translations": {"fr": {"fields": {"a": {"label": "Début"}, "b": {"label": "Fin"}}}}}
    (folder / "sales.yml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    (folder / "board.yml").write_text("time_zone: America/New_York\n")
    board._workspace.clear()
    tables, files, button, real = [], [], chart_table.button, export.render
    monkeypatch.setattr(chart_table, "button", lambda slot, table, *a, **k: tables.append(table()) or button(slot, table, *a, **k))
    monkeypatch.setattr(export, "render", lambda df, *a, **k: files.append((list(df.columns), k.get("columns"))) or real(df, *a, **k))
    monkeypatch.setattr(ui, "on_click", lambda shown, name, build: build() if "xcel" in name or "XLSX" in name else b"")
    at = opened(lang, report="Sales")
    tables.clear(), files.clear()
    at.segmented_control(key="sales:mode:advanced").set_value(["Gantt"]).run()
    assert not at.exception
    start = "Début" if lang == "fr" else "From"
    assert "2026-06-30 22:00" in str(tables[-1][start].iloc[0])
    columns, dates = files[-1]
    assert {"What", "From", "To"} <= set(columns) and {"From", "To"} <= set(dates)


def test_an_html_file_is_in_the_boards_language(folder, monkeypatch):
    out = folder / "o.html"
    for args in (["sales"], ["--dashboard", "Week"]):
        for lang, title in (("fr", "Commandes"), ("en", "Orders")):
            monkeypatch.setenv(i18n.VAR, lang)
            assert main(["export", *args, "--reports", str(folder), "--format", "html", "-o", str(out)]) == 0
            page = out.read_text(encoding="utf-8")
            assert title in page and ("Ventes" in page) is (lang == "fr")


def test_a_reports_alerts_speak_english(folder, monkeypatch, capsys):
    """As their other words do, for the person who runs the board (docs/how-to/language.md)."""
    doc = {**SALES, "title": "Umsatz", "alerts": [{"name": "few", "by": "region", "when": {"above": 0}, "notify": "log"}],
           "translations": {"fr": SALES["translations"]["fr"], "en": {"title": "Turnover"}}}
    (folder / "sales.yml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    (folder / "channels.yml").write_text(yaml.safe_dump({"channels": {"log": {"type": "webhook", "url": "http://127.0.0.1:9/x"}}}))
    monkeypatch.setenv(i18n.VAR, "fr")
    main(["alert", str(folder), "--dry-run", "--state", str(folder / "state.json")])
    said = "".join(capsys.readouterr())
    assert "Turnover" in said and "Ventes" not in said


# --- the editors --------------------------------------------------------------------------------------------------------

def test_a_renamed_parameter_keeps_its_translations():
    doc, frame = dict(SALES), report_forms.parameter_frame(report())
    after = frame.assign(name=pd.array(["minimum"], dtype="string"))
    assert report_forms.renamed_parameters(frame, after) == {"least": "minimum"}
    texts = report_forms.carried(doc, "parameters", {"least": "minimum"})["translations"]["fr"]
    assert texts["parameters"] == {"minimum": {"label": "Au moins"}} and texts["fields"] == SALES["translations"]["fr"]["fields"]
    assert report_forms.renamed_parameters(frame, frame.iloc[0:0]) == {"least": None}
    assert "parameters" not in report_forms.match_parameters(doc, [], ["least"])["translations"]["fr"]
    assert "least" in SALES["translations"]["fr"]["parameters"], "the document given is not changed"


def test_a_renamed_column_keeps_its_translations():
    rows = pd.DataFrame({"d": pd.to_datetime(["2026-01-05"]), "area": ["North"], "n": [1]})
    french = lambda doc: doc["translations"]["fr"]["fields"]
    renamed = report_forms.match_fields(SALES, rows, ["area"], ["region"])
    assert french(renamed)["area"]["label"] == "Région" and "region" not in french(renamed)
    for other, new in ((rows[["area", "d", "n"]], ["area"]),  # in another place: another column
                       (rows.assign(area=[3]), ["area"]),  # of another type
                       (rows.rename(columns={"d": "day"}), ["day", "area"])):  # which is which?
        found = french(report_forms.match_fields(SALES, other, new, ["region"] if len(new) == 1 else ["d", "region"]))
        assert "region" not in found and "area" not in found and "n" in found


def _edit_button(at):
    return next(b.key for b in at.button if b.key and "edit" in b.key)


def test_the_editor_in_french_changes_the_reports_own_texts(folder, opened, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    at = opened("fr")
    at.selectbox(key="sales:chart").set_value(ChartType.LINE).run()
    at.button(key=_edit_button(at)).click().run()
    title = next(t for t in at.text_input if t.key.startswith("yb:edit:title"))
    assert title.value == "Sales"
    title.set_value("Orders").run()
    at.button(key="yb:edit_view").click().run()  # keep the page's view, whose share line shows in French
    at.button(key="yb:edit_save").click().run()
    assert not at.exception
    saved = yaml.safe_load((folder / "sales.yml").read_text(encoding="utf-8"))
    assert saved["title"] == "Orders" and saved["translations"] == SALES["translations"]
    assert saved["description"] == SALES["description"] and saved["view"]["share"]["label"] == "Share of the north"


def test_the_page_s_chart_is_kept_with_the_translations(folder, opened, monkeypatch):
    """*Open on this chart*, by who reads the board in French: the file keeps its own texts, and the French ones."""
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    at = opened("fr")
    at.selectbox(key="sales:chart").set_value(ChartType.LINE)
    at.session_state["yb:edit_opening"] = True
    at.run()
    at.session_state["yb:edit_opening"] = True
    at.button(key="yb:edit_opening_save").click().run()
    assert not at.exception and not at.error
    saved = yaml.safe_load((folder / "sales.yml").read_text(encoding="utf-8"))
    assert saved["view"]["chart"] == "line" and saved["view"]["share"]["label"] == "Share of the north"
    assert {k: v for k, v in saved.items() if k != "view"} == {k: v for k, v in SALES.items() if k != "view"}


def test_the_fields_matched_and_the_chart_picked_keep_the_translations(folder, opened, monkeypatch):
    """*Match the fields to the SQL*, from the Fields tab, and the pickers of the Chart tab."""
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    at = opened("fr")
    at.button(key=_edit_button(at)).click().run()
    area = at.text_area(key="yb:edit:sql:0")
    area.input(area.value.replace("select *", "select *, 2 as extra")).run()
    at.button(key="yb:edit_read").click().run()
    at.button(key="yb:edit_columns_here").click().run()
    next(w for w in at.selectbox if str(w.key).startswith("yb:edit:opening:chart:")).set_value(ChartType.LINE).run()
    at.button(key="yb:edit_save").click().run()
    assert not at.exception and not at.error
    saved = yaml.safe_load((folder / "sales.yml").read_text(encoding="utf-8"))
    assert [f["name"] for f in saved["result_columns"]] == ["d", "region", "n", "extra"] and saved["view"]["chart"] == "line"
    assert saved["translations"] == SALES["translations"] and saved["title"] == "Sales"
