"""A field's ``currency``: its sign on the amounts and on what is made of them, where the board puts it; never on a count."""

import json

import pandas as pd
import pytest
import yaml
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from tests.test_app import APP, detail_of
from yamlboard import chart_table, charts, dashboard_figures, dashboard_mail, dashboards, formats, i18n, kpi, region
from yamlboard import query as q
from yamlboard.dashboard_figures import Panel
from yamlboard.formats import MONEY_STYLES, NO_SIGN, Formats, signed
from yamlboard.schema import (
    Aggregation,
    AxisDef,
    AxisSide,
    ChartFormat,
    ChartType,
    FieldDef,
    Report,
    Series,
    Units,
)

NB = "\u00a0"
REPORT = {"id": "r", "title": "R", "sql": "select * from t", "fields": [
    {"name": "code", "groupable": True, "filterable": True}, {"name": "team", "groupable": True},
    {"name": "eur", "type": "number", "currency": "eur", "filterable": True, "measures": ["sum", "avg", "min", "max", "median", "count_distinct"]},
    {"name": "cad", "type": "number", "currency": "CAD", "measures": ["sum"]},
    {"name": "hours", "type": "number", "measures": ["sum"]}]}
SUM, AVG, KINDS = q.Measure("eur", Aggregation.SUM), q.Measure("eur", Aggregation.AVG), q.Measure("eur", Aggregation.COUNT_DISTINCT)
CAD, HOURS, ROWS = q.Measure("cad", Aggregation.SUM), q.Measure("hours", Aggregation.SUM), q.Measure()


def report(**more):
    return Report.model_validate({**REPORT, **more})


@pytest.mark.parametrize(("style", "euro", "dollar"), [("€1", "€5", f"CAD{NB}5"), ("€ 1", f"€{NB}5", f"CAD{NB}5"), ("1 €", f"5{NB}€", f"5{NB}CAD")])
def test_where_the_sign_goes(style, euro, dollar):
    fm = Formats(money=style)
    assert (signed("5", fm.sign("EUR")), signed("5", fm.sign("CAD")), signed("5", fm.sign(None))) == (euro, dollar, "5")
    assert signed("-5", fm.sign("EUR")) == f"-{euro}"
    assert set(MONEY_STYLES) == {"€1", "€ 1", "1 €"}


@pytest.mark.parametrize(("board", "language", "expected"), [
    ("", "en", "€5"), ("", "fr", f"5{NB}€"), ("region: de-DE", "en", f"5{NB}€"), ("region: en-US", "fr", "€5"),
    ("region: nl-NL", "en", f"€{NB}5"), ("region: en-US\nmoney: 1 €", "en", f"5{NB}€")])
def test_the_board_then_the_language(tmp_path, monkeypatch, board, language, expected):
    monkeypatch.setenv(i18n.VAR, language)
    (tmp_path / "board.yml").write_text(board, encoding="utf-8")
    r = Report.model_validate({**REPORT, **region.load(tmp_path).formats})
    assert signed("5", charts.sign(r, SUM)) == expected


@pytest.mark.parametrize("field", [{"currency": "euro"}, {"currency": "€"}, {"currency": "EUR", "type": "string"}])
def test_a_wrong_currency_is_refused(field):
    with pytest.raises(ValidationError, match="currency"):
        FieldDef(**{"name": "a", "type": "number", **field})


def test_an_amount_and_not_a_count():
    r = report()
    assert [charts.sign(r, m) != NO_SIGN for m in (SUM, AVG, KINDS, CAD, HOURS, ROWS)] == [True, True, False, True, False, False]


def test_a_lower_case_code_is_the_same_currency():
    assert charts.sign(report(), SUM) == ("€", "")


# --- an axis --------------------------------------------------------------------------------------------------------------


def axes(measures, **fmt):
    out = charts.with_money(report(), ChartType.COLUMN, measures, None, ChartFormat(**fmt))
    return [(out.axis(s).prefix, out.axis(s).suffix) for s in AxisSide]


def test_an_axis_has_the_currency_its_measures_share():
    right = {CAD.alias: Series(axis=AxisSide.SECONDARY)}
    assert axes([SUM]) == [("€", ""), ("", "")]
    assert axes([SUM, AVG]) == [("€", ""), ("", "")]
    assert axes([SUM, CAD]) == [("", ""), ("", "")]  # two currencies on one axis: neither
    assert axes([SUM, HOURS]) == [("", ""), ("", "")]
    assert axes([SUM, CAD], series=right) == [("€", ""), (f"CAD{NB}", "")]


def test_a_text_of_the_axis_wins():
    assert axes([SUM], axes={AxisSide.PRIMARY: AxisDef(suffix=" k€")}) == [("", " k€"), ("", "")]
    assert axes([SUM], axes={AxisSide.PRIMARY: AxisDef(units=Units.PERCENT)}) == [("", ""), ("", "")]
    assert axes([SUM], axes={AxisSide.PRIMARY: AxisDef(units=Units.MILLIONS)}) == [("€", ""), ("", "")]


# --- the charts and their tables ----------------------------------------------------------------------------------------------


DATA = pd.DataFrame({"code": ["a", "a", "b"], "team": ["x", "y", "x"], SUM.alias: [1234.5, -20.0, 7.0], CAD.alias: [1.0, 2.0, 3.0],
                     HOURS.alias: [4.0, 5.0, 6.0], ROWS.alias: [1, 2, 3]})


@pytest.mark.parametrize("kind", list(ChartType))
def test_the_tooltips_of_every_kind(kind):
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    r = report()
    figure = charts_plotly.build(DATA[["code", "team", SUM.alias]], kind, r, "code", SUM, "team")
    said = [c[-1] for t in figure.data for c in t.customdata]
    assert any(t.startswith("€1,234.5") for t in said) and any(t.startswith("-€20") for t in said)
    spec = json.dumps(json.loads(charts.build(DATA[["code", "team", SUM.alias]], kind, r, "code", SUM, "team").to_json()), ensure_ascii=False)
    assert '\\"€\\"' in spec and "abs(datum" in spec


def test_a_count_s_chart_has_no_sign():
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    figure = charts_plotly.build(DATA[["code", ROWS.alias]].iloc[1:], ChartType.COLUMN, report(), "code", ROWS)
    assert [c[-1] for t in figure.data for c in t.customdata] == ["2", "3"]
    assert "€" not in charts.build(DATA[["code", ROWS.alias]].iloc[1:], ChartType.COLUMN, report(), "code", ROWS).to_json(ensure_ascii=False)


def test_several_measures_each_have_their_own():
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    df = DATA.iloc[1:][["code", SUM.alias, CAD.alias, HOURS.alias]]
    figure = charts_plotly.build(df, ChartType.COLUMN, report(), "code", [SUM, CAD, HOURS])
    assert {t.name: t.customdata[0][-1] for t in figure.data} == {
        "Sum of eur": "-€20", "Sum of cad": f"CAD{NB}2", "Sum of hours": "5"}
    assert "Sum of cad" in charts.build(df, ChartType.COLUMN, report(), "code", [SUM, CAD, HOURS]).to_json()


def test_the_table_of_a_chart():
    out = chart_table.numbers(DATA, report(numbers="1.234,56", money="1 €"), [q.Group("code"), q.Group("team")], [SUM, HOURS])
    page = chart_table.html(out, "t", formats.of(report(numbers="1.234,56", money="1 €")))
    assert f">1.234,5{NB}€<" in page and f">-20{NB}€<" in page and ">4<" in page
    assert ">€1,234.5<" in chart_table.html(chart_table.numbers(DATA, report(), [q.Group("code")], [SUM]), "t")


def test_two_measures_of_one_label_keep_their_signs():
    same = [{**f, "label": "Amount"} if f["name"] in ("eur", "cad") else f for f in REPORT["fields"]]
    df = DATA.iloc[1:][["code", SUM.alias, CAD.alias]]
    page = chart_table.html(chart_table.numbers(df, report(fields=same), [q.Group("code")], [SUM, CAD]), "t")
    assert ">-€20<" in page and f">CAD{NB}2<" in page
    spec = charts.build(df, ChartType.COLUMN, report(fields=same), "code", [SUM, CAD]).to_json(ensure_ascii=False)
    assert '\\"Sum of Amount (eur)\\": \\"€\\"' in spec and f'\\"Sum of Amount (cad)\\": \\"CAD{NB}\\"' in spec


def test_two_cards_of_one_label_keep_their_signs():
    """On the board, in an HTML file and in an email: by the measure, not by its label."""
    same = report(fields=[{**f, "label": "Amount"} if f["name"] in ("eur", "cad") else f for f in REPORT["fields"]])
    now, was = {SUM.alias: 5, CAD.alias: 7}, kpi.Compared({SUM.alias: 4, CAD.alias: 9})
    shown = kpi.cards(same, [SUM, CAD], now, was, ChartFormat())
    assert [(c.label, c.value, c.change, c.said) for c in shown] == [
        ("Sum of Amount (eur)", "€5", "+€1 (+25.0%)", "Before: €4"),
        ("Sum of Amount (cad)", f"CAD{NB}7", f"-CAD{NB}2 (-22.2%)", f"Before: CAD{NB}9")]
    plan = dashboards.Plan({}, [], ChartType.KPI, None, None, [SUM, CAD], {}, {}, {}, [])
    sent = dashboard_figures._cards("T", "", same, plan, now, was)
    assert sent.rows == tuple((c.label, c.value, c.change) for c in shown)


@pytest.mark.parametrize("text", ["€5", "-€1,234.5", f"€{NB}5", f"-CAD{NB}5", f"CAD{NB}5", "R$5", f"-5{NB}€", "5", "-5", "–"])
def test_an_amount_is_a_number_of_an_email(text):
    assert dashboard_mail._numeric(Panel("t", header=("a", "b", "c"), rows=(("x", text, "R$ team 1"),))) == [False, True, False]


# --- the page --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def page(tmp_path, monkeypatch):
    (tmp_path / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    (tmp_path / "board.yml").write_text("region: fr-FR\n")
    (tmp_path / "r.yml").write_text(yaml.safe_dump({**REPORT, "sql": """
        select 'a' as code, 'x' as team, 1234.5 as eur, 3.0 as cad, 4.0 as hours union all select 'b', 'y', -20, 2, 1""", "view": {
            "rows": ["code"], "columns": ["team"], "measures": [{"field": "eur", "aggregation": "sum"}]}}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["advanced"] = True
    return at


def test_the_detail_and_the_pivot(page):
    page.run()
    page.segmented_control(key="r:mode:advanced").set_value(["Pivot", "Detail"]).run()
    assert not page.exception and not page.error
    assert detail_of(page).iloc[:, 2:].values.tolist() == [[f"1\u202f234,50{NB}€", f"3,00{NB}CAD", "4,00"], [f"-20,00{NB}€", f"2,00{NB}CAD", "1,00"]]
    assert f"1\u202f234,5{NB}€".encode() in page.dataframe[0].proto.arrow_data.styler.display_values


def test_a_download_has_plain_numbers(page, tmp_path):
    from yamlboard.cli import main

    out = tmp_path / "x.csv"
    assert main(["export", "r", "--reports", str(tmp_path), "--view", "detail", "--format", "csv", "-o", str(out), "--log-dir", "-"]) == 0
    assert "1234.5" in out.read_text(encoding="utf-8") and "€" not in out.read_text(encoding="utf-8")


def test_a_card_is_as_wide_as_its_number_needs():
    assert kpi._width("4 855,94") == kpi._width("364 195,20") == 180  # as before a sign
    assert kpi._width(f"364 195,20{NB}€") > 200
