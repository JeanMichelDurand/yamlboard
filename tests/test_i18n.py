"""The board's words in the reader's language. Three tests hold the translation of the pages:

- the source: a text written in a Streamlit call without ``tr`` or ``trn``;
- the pages, drawn in the made-up language: a text outside ``⟦ ⟧`` that is not the author's;
- French: a text of the source that ``locales/fr.yml`` lacks, or one it has too many.
"""

import ast
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest
import yaml

from tests.test_app import APP
from yamlboard import cli, i18n
from yamlboard.i18n import number, tr, trn

SOURCE = APP.parent

# English on purpose: the commands, the dev app, lite, the page only they have, and the logs.
ENGLISH_ONLY = re.compile(r"cli\.py|dev\.py|dev_state\.py|dev_pages/|lite/|report_page\.py|logs\.py|metrics\.py|theme_check\.py|theme_check\.py")


@pytest.fixture
def speak(monkeypatch, tmp_path):
    """``speak(language, text)``: the board in it, with ``text`` as its file."""
    def speak(lang, text=None):
        monkeypatch.setenv(i18n.VAR, lang)
        if text is not None:
            (tmp_path / f"{lang}.yml").write_text(text, encoding="utf-8")
            monkeypatch.setattr(i18n, "LOCALES", tmp_path)
            i18n.catalog.cache_clear()

    yield speak
    i18n.catalog.cache_clear()


FR = """
"Page {page} of {pages}": "Page {page} sur {pages}"
"Filter on {field}": "Filtrer sur {field}"
"{n} filter": "{n} filtre"
"{n} filters": "{n} filtres"
"""


# --- the texts ------------------------------------------------------------------------------------------------------


def test_english_is_the_default(monkeypatch):
    monkeypatch.delenv(i18n.VAR, raising=False)
    assert tr("Page {page} of {pages}", page=1, pages=3) == "Page 1 of 3"
    assert [trn("{n} filter", "{n} filters", n) for n in (0, 1, 1234)] == ["0 filters", "1 filter", "1,234 filters"]


def test_french(speak):
    speak("fr", FR)
    assert tr("Page {page} of {pages}", page=1, pages=3) == "Page 1 sur 3"
    assert [trn("{n} filter", "{n} filters", n) for n in (0, 1, 2, 1234)] == [
        "0 filtre", "1 filtre", "2 filtres", "1\u202f234 filtres"]


def test_a_missing_text_is_in_english(speak):
    speak("fr", '"{n} filter": "{n} filtre"')
    assert tr("Not there, {name}", name="x") == "Not there, x"
    assert trn("{n} filter", "{n} filters", 0) == "0 filters"  # one of the two is missing: English, by its own rule


@pytest.mark.parametrize("value", ["*bold* :red[x] <b>y</b> `z`", "{pages} {field} {0} {{x}} {", "\\1 \\g<0>", r"\*escaped\* \{n\}", "%s %(a)s", "⟦"])
@pytest.mark.parametrize("lang", ["en", "fr"])
def test_a_value_is_written_as_it_is_given(speak, value, lang):
    """Its markup is the caller's to escape, as for any text; its braces and backslashes are never read."""
    speak(lang, FR)
    assert tr("Filter on {field}", field=value) == ("Filter on " if lang == "en" else "Filtrer sur ") + value


@pytest.mark.parametrize("text", [
    '"Filter on {field}": "Filtrer"',                 # a name is lost
    '"Filter on {field}": "Filtrer sur {champ}"',     # another name
    '"Filter on {field}": "Filtrer sur {field.x}"',
    '"Filter on {field}": ""', '"Filter on {field}": 3', '"Filter on {field}":', '"Filter on {field}": [a]',
    "- a list", "just a text", "{", "\x00", "a: &a [*a]", "",
])
def test_a_wrong_file_shows_english(speak, text):
    speak("fr", text)
    assert tr("Filter on {field}", field="x") == "Filter on x"


def test_a_wrong_entry_costs_only_itself(speak):
    speak("fr", FR + '"Remove": 3\n')
    assert tr("Remove") == "Remove" and tr("Filter on {field}", field="x") == "Filtrer sur x"


def test_a_file_that_is_missing_or_not_utf8_shows_english(speak, tmp_path):
    speak("fr", "")
    (tmp_path / "fr.yml").write_bytes(b'"Remove": "\xe9"')
    assert tr("Remove") == "Remove"
    (tmp_path / "fr.yml").unlink()
    i18n.catalog.cache_clear()
    assert tr("Remove") == "Remove"


# --- the language ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("locale", "lang"), [("fr-CA", "fr"), ("FR", "fr"), ("fr_FR", "fr"), ("de-DE", "en"), ("", "en"),
                                              (None, "en"), ("qps", "en")])
def test_auto_is_the_browser_s_when_the_board_has_it(speak, monkeypatch, locale, lang):
    speak("auto")
    monkeypatch.setattr(i18n, "_reader_locale", lambda: locale)
    assert i18n.language() == lang


def test_an_unknown_language_is_english_in_the_app(speak):
    speak("tlh")
    assert i18n.language() == "en"


@pytest.fixture
def started(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.clear() or seen.update(env) or 0)
    monkeypatch.delenv(i18n.VAR, raising=False)

    def start(*argv):
        cli.main([*argv, "--log-dir", str(tmp_path / "logs")])
        return seen.get(i18n.VAR)

    return start


def test_the_option_then_the_variable_then_english(started, tmp_path, monkeypatch):
    assert started("run", str(tmp_path)) == "en"
    assert started("run", str(tmp_path), "--language", "auto") == "auto"
    monkeypatch.setenv(i18n.VAR, "fr")
    assert started("run", str(tmp_path)) == "fr" and started("run", str(tmp_path), "--language", "en") == "en"
    assert started("dev") is None  # the dev app is in English


def test_a_language_the_board_does_not_have_is_refused(started, tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        started("run", str(tmp_path), "--language", i18n.PSEUDO)
    monkeypatch.setenv(i18n.VAR, "tlh")
    with pytest.raises(SystemExit, match="tlh"):
        started("run", str(tmp_path))


# --- numbers and dates ----------------------------------------------------------------------------------------------


def test_numbers_and_dates(speak):
    at = datetime(2026, 12, 31, 14, 5)
    speak("en")
    assert (number(1234567), number(-1234.5, 2), i18n.day(at.date()), i18n.moment(at)) == (
        "1,234,567", "-1,234.50", "2026-12-31", "2026-12-31 14:05")
    speak("fr")
    assert (number(1234567), number(-1234.5, 2), i18n.day(date(2026, 12, 31)), i18n.moment(at)) == (
        "1\u202f234\u202f567", "-1\u202f234,50", "31/12/2026", "31/12/2026 14:05")


# --- the source: no text without tr -----------------------------------------------------------------------------------

CALLS = {"badge", "button", "caption", "checkbox", "color_picker", "date_input", "datetime_input", "download_button", "error",
         "expander", "file_uploader", "form_submit_button", "header", "info", "link_button", "markdown", "metric", "multiselect",
         "number_input", "page_link", "pills", "popover", "radio", "segmented_control", "selectbox", "set_page_config",
         "slider", "spinner", "status", "subheader", "success", "tabs", "text", "text_area", "text_input", "title", "toast",
         "toggle", "warning", "write", "Page", "dialog"}
SHOWN = {"label", "help", "placeholder", "body", "title", "page_title", "text", "caption", "delta_description"}
# The same in every language. "(empty)": in a chart, it is also the key of a colour, and stays in English.
SAME = {"CSV", "JSON", "Excel", "SQL", "YAML", "UTC", "YYYY", "MM", "DD", "px", "min", "yamlboard", "empty"}
_WORD = re.compile(r"[^\W\d_]{2,}")


def _words(text: str) -> bool:
    """Whether a constant is a text to read: not an icon, a colour, a link, a piece of markup or a unit."""
    said = re.sub(r":[a-z]+/\w*:?|:\w+\[|\]\([^)]*\)|<[^>]*>|&\w+;|^\w+\.py$", " ", text)
    return bool({*_WORD.findall(said)} - SAME) and not said.startswith("SELECT ")


def _bare(node: ast.AST) -> list[ast.Constant]:
    """The texts ``node`` may be, written there and not given to ``tr`` or ``trn``. What another call returns is not read."""
    if isinstance(node, ast.Constant):
        return [node] if isinstance(node.value, str) and _words(node.value) else []
    if isinstance(node, ast.Call):  # `ui.icon("sort", "Sort")` shows its second argument, `" · ".join(…)` its items
        name = getattr(node.func, "attr", None)
        return [c for a in (node.args[1:2] if name == "icon" else node.args if name == "join" else ()) for c in _bare(a)]
    inside = {ast.JoinedStr: "values", ast.IfExp: ("body", "orelse"), ast.BinOp: ("left", "right"), ast.BoolOp: "values",
              ast.List: "elts", ast.Tuple: "elts", ast.Lambda: "body", ast.FormattedValue: "value", ast.GeneratorExp: "elt",
              ast.ListComp: "elt", ast.Starred: "value"}.get(type(node), ())
    children = [getattr(node, f) for f in ((inside,) if isinstance(inside, str) else inside)]
    children += [g.iter for g in getattr(node, "generators", ())]  # `x for x in ["Whole period", …]`
    return [c for child in children for n in (child if isinstance(child, list) else [child]) for c in _bare(n)]


def untranslated(source: str) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", getattr(node.func, "id", None))
        if name in CALLS and not ast.unparse(node.func).startswith(("log.", "embedding.log.")):
            shown = [*node.args[:1], *(k.value for k in node.keywords if k.arg in SHOWN or k.arg == "format_func")]
            found += [f"{c.lineno}: {c.value!r}" for a in shown for c in _bare(a)]
        elif name in ("tr", "trn"):  # a key that is not written there cannot be found, for French
            given = node.args[:1 if name == "tr" else 2]
            found += [f"{node.lineno}: {name}(…) of what is not a text written there" for a in given
                      if not (isinstance(a, ast.Constant) and isinstance(a.value, str))]
    return found


def _sources():
    for path in sorted(SOURCE.rglob("*.py")):
        name = path.relative_to(SOURCE).as_posix()
        if not ENGLISH_ONLY.match(name) and "streamlit" in (text := path.read_text(encoding="utf-8")):
            yield name, text


def test_a_page_writes_its_texts_through_tr():
    found = {name: lines for name, text in _sources() if (lines := untranslated(text))}
    assert found == {}


@pytest.mark.parametrize("code", [
    'st.button("Remove")', 'st.caption(f"{n} rows")', 'st.info("None" if x else tr("b"))', 'x.selectbox(tr("a"), y, help="Pick one")',
    'st.markdown("**" + tr("a") + "** of")', 'x.popover(ui.icon("sort", "Sort"))', 'st.selectbox(tr("a"), y, format_func=lambda v: "All")',
    'st.caption(" · ".join(x for x in ["Whole period", y] if x))', "tr(text)", 'trn("a", many, 2)', 'tr(f"a {b}")',
])
def test_the_source_test_finds_a_text(code):
    assert untranslated(code)


@pytest.mark.parametrize("code", [
    'st.button(tr("Remove"), key="remove", type="primary")', 'st.caption(f"{a} · {b}")', 'st.markdown(f"**{plain(t)}**")',
    'st.info(report.title, icon=":material/info:")', 'x.popover(ui.icon("sort", tr("Sort")))', 'state.get("report")',
    'st.markdown(":material/check_circle: " + tr("None"))', 'st.caption(trn("{n} row", "{n} rows", n))',
])
def test_the_source_test_leaves_the_rest(code):
    assert untranslated(code) == []


# --- the pages, in the made-up language --------------------------------------------------------------------------------

# The fields of Streamlit's messages that no reader reads. A field this does not name is read: a new one is noticed.
UNREAD = {"id", "form_id", "element_id", "type", "icon", "url", "format", "language", "tag", "theme", "selection_mode",
          "component_name", "css_content", "css_source_path", "js_content", "js_source_path", "deferred_file_id", "code_text",
          "query_param_key", "raw_value", "raw_values", "default", "columns", "name", "page_script_hash", "color", "anchor"}
def _strings(value, key=""):
    """The texts of a chart's or a component's JSON that a reader reads."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v, key)
    elif isinstance(value, str) and key in ("title", "description", "text", "note", "label", "search") \
            and not value.startswith("{"):  # the settings kept in the browser are no text
        yield value


def _message(message):
    for field, value in message.ListFields():
        if field.name in UNREAD:
            continue
        values = [value] if isinstance(value, (str, bytes, int, float, bool)) or hasattr(value, "ListFields") else list(value)
        for v in values:
            if hasattr(v, "ListFields"):
                yield from _message(v)
            elif isinstance(v, str) and field.name in ("spec", "json"):
                yield from _strings(json.loads(v))
            elif isinstance(v, str) and field.name in ("body", "html_content", "content"):
                text = re.sub(r"<style>.*?</style>", " ", v, flags=re.DOTALL)
                yield from re.findall(r'(?:aria-label|placeholder|title|alt)="([^"]*)"', text)
                yield re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]*>", " ", text)
            elif isinstance(v, str):
                yield v


def texts(node):
    """Every text of an AppTest page."""
    if hasattr(proto := getattr(node, "proto", None), "ListFields"):
        yield from _message(proto)
    for child in getattr(node, "children", {}).values():
        yield from texts(child)


def left_in_english(at, author=re.compile(r"«[^«»]*»")) -> list[str]:
    """The texts of the page that are neither between ``⟦ ⟧`` nor the author's, whose words are between ``« »``."""
    out = set()
    for text in texts(at._tree):
        rest = author.sub(" ", text)
        while (less := re.sub(r"⟦[^⟦⟧]*⟧", " ", rest)) != rest:
            rest = less
        if {w for w in _WORD.findall(re.sub(r":[a-z]+/\w+:|\]\([^)]*\)", " ", rest))} - SAME:
            out.add(text.strip())
    return sorted(out)


def _some_page():
    import streamlit as st

    from yamlboard import ui
    from yamlboard.i18n import tr, trn

    st.title("«Sales»")
    st.markdown(f"**{tr('{m} by {x}', m='«Amount»', x=tr('month'))}** · {trn('{n} filter', '{n} filters', 2)}")
    st.selectbox(tr("Chart"), ["line"], format_func=lambda v: tr("Line"), help="Pick a chart")
    st.button(ui.icon("sort", tr("Sort")))
    st.popover(ui.icon("tune", "Format"))
    st.html('<div aria-label="The rows"><b>«x»</b></div>')


def test_the_page_test_finds_what_is_not_translated(speak):
    from streamlit.testing.v1 import AppTest

    speak(i18n.PSEUDO)
    at = AppTest.from_function(_some_page).run()
    assert not at.exception
    assert left_in_english(at) == [":material/tune: *Format*", "Pick a chart", "The rows"]


REPORT = """id: sales
title: «Sales»
description: «Orders by month»
sql: >
  select * from (values (date '2026-01-05', '«North»', 3), (date '2026-02-05', '«South»', 4), (date '2026-02-06', null, 5)) t(d, region, n)
result_columns:
  - {name: d, label: «Day», type: date, filterable: true, groupable: true}
  - {name: region, label: «Region», filterable: true, groupable: true}
  - {name: n, label: «Orders», type: integer, measures: [sum, avg]}
view: {rows: [{field: d, grain: month}], columns: [region], measures: [{field: n, aggregation: sum}], chart: column}
"""
DASHBOARD = {"yamlboard_dashboard": 1, "name": "«Overview»", "grid": {"columns": 2, "height": 300},
             "cells": [{"report": "sales"}, {"report": "sales", "title": "«Mine»"}]}


@pytest.fixture
def board(speak, monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    folder = tmp_path / "reports"
    (folder / "dashboards").mkdir(parents=True)
    (folder / "sales.yml").write_text(REPORT, encoding="utf-8")
    (folder / "dashboards" / "d.json").write_text(json.dumps(DASHBOARD), encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    speak(i18n.PSEUDO)
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["advanced"] = True
    return at


def _address(at, key):
    """What the page's address holds for ``key``. A single value is a text with Streamlit 1.69, a list before."""
    held = at.query_params[key]
    return [held] if isinstance(held, str) else list(held)


def _views(at):
    at.segmented_control(key="sales:mode:advanced").set_value(["Chart", "Pivot", "Detail"]).run()


def _dashboard(at):
    at.switch_page("board_pages/dashboard.py").run()


def _editor(at):
    _dashboard(at)
    at.button(key="dashboard:edit").click().run()


STATES = {"report": lambda at: None, "views": _views, "dashboard": _dashboard, "editor": _editor}


@pytest.mark.parametrize("state", STATES)
def test_the_pages_are_drawn(board, state):
    """Each state of the test below draws without an error, in the made-up language: that one may fail for it."""
    board.run()
    STATES[state](board)
    assert not board.exception and not board.error


@pytest.mark.parametrize("state", STATES)
def test_a_page_has_no_text_left_in_english(board, state):
    board.run()
    STATES[state](board)
    assert left_in_english(board) == []


# --- what stays the same whoever reads ----------------------------------------------------------------------------------


def _sales():
    from yamlboard.schema import parse_report

    return parse_report(REPORT, "sales")


def test_a_measure_has_the_same_key_in_every_language(speak):
    """The key of its colour, in saved views and dashboards; what a chart and its table draw is the reader's."""
    import pandas as pd

    from yamlboard import charts
    from yamlboard import query as q
    from yamlboard.schema import Aggregation, ChartType

    report, measures = _sales(), [q.Measure("n", Aggregation.SUM), q.Measure()]
    speak("fr")
    assert charts.measure_labels(report, measures) == {"Sum of «Orders»": "«Orders» (somme)", "Row count": "Nombre de lignes"}
    df = pd.DataFrame({"region": ["a", "b"], measures[0].alias: [1, 2], measures[1].alias: [3, 4]})
    chosen = {"Row count": "#123456"}
    spec = charts.build(df, ChartType.LINE, report, "region", measures, colors=chosen).to_dict()
    drawn = json.dumps(spec, ensure_ascii=False)
    scale = next(s for s in _found(spec, "scale") if "Nombre de lignes" in s.get("domain", ()))
    assert dict(zip(scale["domain"], scale["range"], strict=True))["Nombre de lignes"] == "#123456" and "Row count" not in drawn
    pytest.importorskip("plotly")
    from yamlboard import charts_plotly
    figure = charts_plotly.build(df, ChartType.LINE, report, "region", measures, colors=chosen)
    assert {s.name: s.line.color for s in figure.data}["Nombre de lignes"] == "#123456"


def _found(node, key):
    if isinstance(node, dict):
        if key in node:
            yield node[key]
        for v in node.values():
            yield from _found(v, key)
    elif isinstance(node, list):
        for v in node:
            yield from _found(v, key)


@pytest.mark.parametrize(("lang", "chart", "measure"), [("fr", "Bar", "Average of «Orders»"), ("en", "Barres", "«Orders» (moyenne)"),
                                                        ("fr", "Barres", "«Orders» (moyenne)"), ("en", "Bar", "Average of «Orders»")])
def test_a_link_made_in_one_language_opens_in_the_other(board, speak, lang, chart, measure):
    speak(lang)
    board.query_params.update({"report": "«Sales»", "sales:chart": chart, "sales:measures": measure})
    board.run()
    assert not board.exception
    assert board.selectbox(key="sales:chart").value.value == "bar" and board.multiselect(key="sales:measures").value == ["avg_n"]
    # Its reader copies it in their own words.
    assert _address(board, "sales:chart") == ["Bar" if lang == "en" else "Barres"]
    assert _address(board, "sales:measures") == ["Average of «Orders»" if lang == "en" else "«Orders» (moyenne)"]


def test_two_measures_called_alike_are_both_picked(board, speak, tmp_path):
    """The report's own ``moyenne``, beside the built-in average: the page tells them apart, and so does its link."""
    path = tmp_path / "reports" / "sales.yml"
    path.write_text(REPORT.replace("measures: [sum, avg]", "measures: [sum, avg, mine]") +
                    "aggregations:\n  mine: {function: avg, label: moyenne, types: [integer]}\n", encoding="utf-8")
    speak("fr")
    both = ["«Orders» (moyenne) (avg)", "«Orders» (moyenne) (mine)"]
    board.query_params.update({"report": "«Sales»", "sales:measures": both})
    board.run()
    assert not board.exception
    picker = board.multiselect(key="sales:measures")
    assert picker.value == ["avg_n", "mine_n"] and len(set(picker.options)) == len(picker.options)
    assert _address(board, "sales:measures") == both


@pytest.mark.parametrize(("lang", "given", "picked"), [
    ("en", ["Row count", "Average of «Orders»"], ["count", "avg_n"]), ("en", ["Average of «Orders»"], ["avg_n"]),
    ("fr", ["Average of «Orders»"], ["avg_n"]), ("en", ["«Orders» (moyenne)"], ["avg_n"]),
    ("en", ["Average of «Orders»", "Average of «Orders» (n)"], ["avg_n"])])
def test_a_link_made_before_a_name_was_repeated_keeps_its_measure(board, speak, tmp_path, lang, given, picked):
    """It holds the plain name: the first measure of that name, as before, and not the report's own view."""
    path = tmp_path / "reports" / "sales.yml"
    path.write_text(REPORT.replace("t(d, region, n)", "t(d, region, n), (select 1 as k)").replace(
        "view:", "  - {name: k, label: «Orders», type: integer, measures: [avg]}\nview:"), encoding="utf-8")
    speak(lang)
    board.query_params.update({"report": "«Sales»", "sales:measures": given})
    board.run()
    assert not board.exception
    assert board.multiselect(key="sales:measures").value == picked
    assert _address(board, "sales:measures")[-1] == ("Average of «Orders» (n)" if lang == "en" else "«Orders» (moyenne) (n)")


def test_an_address_with_no_measure_picked_is_kept(board, speak):
    speak("fr")
    board.query_params.update({"report": "«Sales»", "sales:measures": "", "sales:chart": ""})
    board.run()
    assert not board.exception
    assert board.multiselect(key="sales:measures").value == [] and board.selectbox(key="sales:chart").value.value == "column"


def test_a_link_that_names_nothing_opens_the_report_s_own_view(board, speak):
    speak("fr")
    board.query_params.update({"report": "«Sales»", "sales:chart": "Nope", "sales:measures": "Nope"})
    board.run()
    assert not board.exception and board.selectbox(key="sales:chart").value.value == "column"


def test_a_command_speaks_english_and_an_email_the_board_s_language(monkeypatch, tmp_path, capsys):
    from yamlboard.mailings import Every, When

    monkeypatch.setenv(i18n.VAR, "fr")
    (tmp_path / "sales.yml").write_text(REPORT.replace("type: integer", "type: integer, grains: [day]"), encoding="utf-8")
    seen = []
    monkeypatch.setattr(cli, "_validate", lambda args: seen.append(When(Every.WEEK, 7, 1).text()) or 0)
    assert cli.main(["validate", str(tmp_path)]) == 0 and seen == ["every Tuesday at 07:00 UTC"]
    with i18n.spoken(i18n.mailed()):
        assert When(Every.WEEK, 7, 1).text() == "chaque mardi à 07:00 UTC"
    monkeypatch.setenv(i18n.VAR, "auto")
    assert i18n.mailed() == "en"


def test_an_email_in_french(speak):
    from yamlboard.dashboard_figures import Panel
    from yamlboard.dashboard_mail import DashboardMail

    speak("fr")
    mail = DashboardMail("dashboard", "", "Ventes", "", (), link="https://x.example/?a=1&b=2", why="Vous *l'avez* demandé.",
                         panels=(Panel("Une", header=("", "Valeur"), rows=(("a", "1"),)),))
    assert '<html lang="fr">' in mail.html() and "<em>Envoyer ce tableau de bord</em>" in mail.html()
    assert "Vous *l&#x27;avez* demandé." in mail.html()  # what a person wrote keeps its stars
    assert "Ouvrir le tableau de bord\u00a0: https://x.example/?a=1&b=2" in mail.text()


def test_why_an_alert_is_not_checked_is_kept_in_english_and_said_in_french(speak):
    from yamlboard import reader_alerts

    speak("fr")
    for kept in (*reader_alerts._WHYS, "the report does not allow its filter on {x} (a)"):
        why = kept.replace("{days}", "30").replace("{field}", "Région")
        assert reader_alerts.told_again(why) != why
    assert reader_alerts.told_again("the report does not allow its filter on Région") == "le rapport ne permet pas son filtre sur Région"
    assert reader_alerts.told_again("something older") == "something older"


# --- a component's script -----------------------------------------------------------------------------------------------


def test_the_words_of_a_script(speak):
    script = """t("The rows") + t("Filter on {column}", { column: c }) + t("The rows") + text("a", "b") + t("Say \\"x\\"")"""
    assert i18n.said_in(script) == ["The rows", "Filter on {column}", 'Say "x"']
    speak("fr", '"The rows": "Les lignes"')
    assert i18n.words(script) == {"The rows": "Les lignes", "Filter on {column}": "Filter on {column}", 'Say "x"': 'Say "x"'}
    speak("en")
    assert i18n.words(script) == {}


@pytest.mark.parametrize("module", ["maps", "sort_table", "dashboard_editor"])
def test_a_script_writes_its_texts_through_t(module):
    """A sentence, or a word in capitals, in the script of a component and not given to ``t``."""
    import importlib

    script = re.sub(r"//[^\n]*", "", importlib.import_module(f"yamlboard.{module}").JS)
    script = re.sub(r'\bt\("(?:[^"\\]|\\.)*"', "", script)
    bare = [s for s in re.findall(r'"((?:[^"\\\n]|\\.)*)"', script) if re.fullmatch(r"[A-Z][a-z]+( .*)?|[a-z]+( [a-z]+){2,}", s)]
    assert set(bare) <= {"Enter", "Escape", "Delete", "Feature", "Point"}  # keys, and the names of GeoJSON


# --- French -----------------------------------------------------------------------------------------------------------


def keys(source: str) -> set[str]:
    """The texts of a source given to ``tr``, ``trn`` and ``mark``, and to ``t`` in a component's script."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and (name := getattr(node.func, "attr", getattr(node.func, "id", None))) in ("tr", "trn", "mark"):
            found |= {a.value for a in node.args[:2 if name == "trn" else 1] if isinstance(a, ast.Constant)}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "export default function" in node.value:
            found |= set(i18n.said_in(node.value))
    return found


class _Once(yaml.SafeLoader):
    """Refuses a key written twice, of which YAML keeps the last."""

    def construct_mapping(self, node, deep=False):
        read = [self.construct_object(k, deep=deep) for k, _ in node.value]
        assert sorted(read) == sorted(set(read)), "a text is translated twice"
        return super().construct_mapping(node, deep=deep)


def problems(wanted: set[str], translated: dict[str, str]) -> list[str]:
    out = [f"missing: {k!r}" for k in sorted(wanted - translated.keys())]
    out += [f"no longer in the source: {k!r}" for k in sorted(translated.keys() - wanted)]
    kept = re.compile(r":[a-z]+/\w+:|`[^`]*`|\]\([^)]*\)|\{[a-z_]+\}")
    return out + [f"{k!r}: other names, icons, code or links in {v!r}" for k, v in translated.items()
                  if k in wanted and sorted(kept.findall(k)) != sorted(kept.findall(str(v)))]


@pytest.mark.parametrize("lang", [x for x in i18n.LANGUAGES if x != i18n.ENGLISH])
def test_every_text_is_translated(lang):
    path = Path(i18n.LOCALES) / f"{lang}.yml"
    translated = yaml.load(path.read_text(encoding="utf-8"), Loader=_Once) or {}
    wanted = set().union(*(keys(p.read_text(encoding="utf-8")) for p in SOURCE.rglob("*.py")))
    assert problems(wanted, translated) == []


def test_the_french_test_finds_what_is_wrong():
    wanted = keys('tr("Filters"); trn("{n} row", "{n} rows", 2); tr("See `x`")')
    assert wanted == {"Filters", "{n} row", "{n} rows", "See `x`"}
    assert problems(wanted, {"{n} row": "{n} ligne", "{n} rows": "lignes", "See `x`": "Voir `y`", "Old": "Vieux"}) == [
        "missing: 'Filters'", "no longer in the source: 'Old'", "'{n} rows': other names, icons, code or links in 'lignes'",
        "'See `x`': other names, icons, code or links in 'Voir `y`'"]
