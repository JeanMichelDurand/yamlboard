"""How the board writes numbers and days (``formats``): the same look in both chart engines, the tables, the cards and the
emails, and the data, the colours and the clicks unchanged under it."""

import json
import re
from datetime import date, datetime

import pandas as pd
import pytest
import yaml
from streamlit.testing.v1 import AppTest

from tests.test_app import APP, charts_of, detail_of
from yamlboard import chart_table, charts, dashboards, formats, gantt, i18n, kpi, region, report_view
from yamlboard import query as q
from yamlboard.formats import DATE_STYLES, NUMBER_STYLES, PLAIN, Formats
from yamlboard.schema import (
    Aggregation,
    AxisDef,
    ChartType,
    FieldDef,
    Grain,
    Report,
    ReportError,
    Units,
    load_reports,
    parse_report,
)

FR, DE, US = Formats("1 234,56", "31/12/2026"), Formats("1.234,56", "31.12.2026"), Formats("1,234.56", "12/31/2026")
THIN = "\u202f"


# --- the looks --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("style", NUMBER_STYLES)
def test_a_number_looks_as_its_style_says(style):
    assert Formats(numbers=style).restyle("1,234.56").replace(THIN, " ") == style


@pytest.mark.parametrize("style", DATE_STYLES)
def test_a_day_looks_as_its_style_says(style):
    fm = Formats(dates=style)
    assert fm.day(date(2026, 12, 31)) == fm.say("2026-12-31") == style
    assert fm.day(datetime(2026, 12, 31, 8, 5)) == fm.say("2026-12-31 08:05") == f"{style} 08:05"
    assert re.sub(r"(YYYY|MM|DD)", lambda m: {"YYYY": "2026", "MM": "12", "DD": "31"}[m[1]], fm.date_box["format"]) == style


def test_a_month_and_what_is_neither():
    assert [f.say("2026-03") for f in (FR, DE, US)] == ["03/2026", "03.2026", "03/2026"]
    for text in ("2026-W10", "2026-Q1", "2026", "(empty)", "2026-03-011", "x 2026-03-01", "2026-12-31Z", ""):
        assert FR.say(text) == text


def test_without_a_setting_nothing_is_touched():
    assert (PLAIN.restyle("1,234.5"), PLAIN.say("2026-03-01"), PLAIN.number(1234.5, "1234.5"), PLAIN.date_box) == (
        "1,234.5", "2026-03-01", "1234.5", {})
    assert PLAIN.d3("%Y-%m-%d %H:%M") == "%Y-%m-%d %H:%M"


@pytest.mark.parametrize(("value", "said"), [(1234567, f"1{THIN}234{THIN}567"), (1234.5, f"1{THIN}234,5"), (-0.25, "-0,25"), (0, "0"),
                                             (True, "x"), (None, "x"), ("a", "x"), (float("nan"), "x")])
def test_a_value(value, said):
    assert FR.number(value, "x") == said


# --- what a reader types ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("fm", "text", "value"), [
    (PLAIN, "1,234", 1.234), (PLAIN, "1 234,5", 1234.5), (PLAIN, "1.5", 1.5),  # as before
    (US, "1,234", 1234), (US, "1,234.5", 1234.5), (US, "-12,345,678", -12345678), (US, "1.234", 1.234), (US, "1,5", 1.5),
    (DE, "1.234", 1234), (DE, "1.234,5", 1234.5), (DE, "1,5", 1.5), (DE, "1.5", 1.5), (DE, "0,234", 0.234),
    (FR, "1 234,5", 1234.5), (FR, f"1{THIN}234,5", 1234.5), (FR, "1,234", 1.234), (FR, "1234", 1234),
    (Formats("1'234.56"), "1'234.5", 1234.5),
])
def test_a_number_typed_is_read_as_the_board_writes_it(fm, text, value):
    assert q.search_filter(FieldDef(name="n", type="number"), text, fm).values == (value,)


@pytest.mark.parametrize("style", NUMBER_STYLES)
@pytest.mark.parametrize("value", [0.5, 1234.5, 999, 1000, 1234567, 1234567.25, -4321.75])
def test_what_the_board_writes_can_be_typed_back(style, value):
    fm = Formats(numbers=style)
    assert float(fm.typed(fm.number(value, ""))) == value


# --- where they come from -------------------------------------------------------------------------------------------------


REPORT = {"id": "r", "title": "R", "sql": "select * from t", "fields": [
    {"name": "day", "type": "date", "filterable": True, "groupable_rows": True, "groupable_columns": True, "grains": ["day", "week", "month"]},
    {"name": "ts", "type": "timestamp", "filterable": True, "groupable_rows": True, "grains": ["hour", "day"]},
    {"name": "code", "filterable": True, "groupable": True},
    {"name": "amount", "type": "number", "filterable": True, "measures": ["sum", "avg"]}]}


@pytest.mark.parametrize(("board", "own", "language", "expected"), [
    ("", {}, "en", PLAIN), ("", {}, "fr", FR), ("region: de-DE", {}, "en", DE), ("region: de-DE", {}, "fr", DE),
    ("region: de-DE\nnumbers: \"1 234,56\"", {}, "en", Formats("1 234,56", "31.12.2026")),
    ("region: de-DE", {"numbers": "1,234.56"}, "fr", Formats("1,234.56", "31.12.2026")),
    ("", {"dates": "12/31/2026"}, "fr", Formats("1 234,56", "12/31/2026")),
    ("first_day: sunday", {}, "en", PLAIN),
])
def test_the_report_then_the_board_then_the_language(tmp_path, monkeypatch, board, own, language, expected):
    monkeypatch.setenv(i18n.VAR, language)
    (tmp_path / "board.yml").write_text(board)
    (tmp_path / "r.yml").write_text(yaml.safe_dump({**REPORT, **own}))
    reports, errors = load_reports(tmp_path)
    fm = formats.of(reports["r"])
    assert not errors and (fm.numbers, fm.dates) == (expected.numbers, expected.dates)


def test_yaml_reads_some_examples_as_what_they_show(tmp_path):
    (tmp_path / "board.yml").write_text("dates: 2026-12-31\nnumbers: 1234.56\n")  # no quotes: a day and a number to YAML
    assert region.load(tmp_path).formats == {"dates": "2026-12-31", "numbers": "1234.56"}


@pytest.mark.parametrize("text", ["numbers: '1.234.56'", "numbers: yes", "dates: DD/MM/YYYY", "dates: 31/12/2025", "numbers: []"])
def test_another_look_is_refused_with_the_list(tmp_path, text):
    (tmp_path / "board.yml").write_text(text)
    with pytest.raises(region.RegionError, match="write one of these"):
        region.load(tmp_path)
    with pytest.raises(ReportError, match="write one of these"):
        parse_report(yaml.safe_dump(REPORT) + text)


def test_every_region_has_its_looks():
    for name, r in region.REGIONS.items():
        assert r["numbers"] in NUMBER_STYLES and r["dates"] in DATE_STYLES, name
    named = {r for table in (region._NUMBERS, region._DATES) for rs in table.values() for r in rs}
    assert named <= set(region.REGIONS)


# --- the charts --------------------------------------------------------------------------------------------------------------


SUM = q.Measure("amount", Aggregation.SUM)
AVG = q.Measure("amount", Aggregation.AVG)
DAYS = pd.to_datetime(["2026-03-01", "2026-03-01", "2026-04-01", "2026-05-01"], utc=True)
DATA = pd.DataFrame({"day": DAYS, "code": ["2026-03-01", "b", "2026-03-01", "b"], SUM.alias: [1234.5, 20.0, 3000.25, 7.0]})


def reports():
    return Report.model_validate(REPORT), Report.model_validate({**REPORT, "numbers": "1 234,56", "dates": "31/12/2026"})


def spec_of(chart):
    return json.loads(chart.to_json())


@pytest.mark.parametrize("kind", list(ChartType))
@pytest.mark.parametrize("split", [None, "code", "day"])
@pytest.mark.parametrize("grain", [Grain.MONTH, Grain.WEEK, None])
def test_the_data_of_a_chart_do_not_change(kind, split, grain):
    """A colour, a click and the order of the bands go by the data's texts."""
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    plain, french = reports()
    x, color = ("code", "day") if split == "day" else ("day", split)
    df = DATA if split else DATA.drop(columns="code").drop_duplicates("day")
    args = {"x_grain": grain if x == "day" else None, "color_grain": grain if color == "day" else None}
    before, after = (spec_of(charts.build(df, kind, r, x, SUM, color, selectable=True, **args)) for r in (plain, french))
    assert before["datasets"] == after["datasets"] and before.get("params") == after.get("params")
    assert after["config"]["locale"]["number"]["decimal"] == "," and "locale" not in before["config"]
    a, b = (charts_plotly.build(df, kind, r, x, SUM, color, **args) for r in (plain, french))
    assert [[c[:2] for c in t.customdata] for t in a.data] == [[c[:2] for c in t.customdata] for t in b.data]
    assert b.layout.separators == f",{THIN}" and a.layout.separators is None


def test_a_text_that_looks_like_a_day_is_not_one():
    """``code`` holds the text 2026-03-01: only a date's field is written as a day."""
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    _, french = reports()
    figure = charts_plotly.build(DATA, ChartType.COLUMN, french, "code", SUM)
    assert "2026-03-01" in figure.data[0].x
    assert "regexp" not in json.dumps(spec_of(charts.build(DATA, ChartType.COLUMN, french, "code", SUM)))


def test_plotly_writes_the_days_and_the_numbers():
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    _, french = reports()
    figure = charts_plotly.build(DATA, ChartType.COLUMN_STACKED, french, "day", SUM, "code", x_grain=Grain.MONTH)
    assert list(figure.layout.xaxis.categoryarray) == ["03/2026", "04/2026", "05/2026"]
    first = next(t for t in figure.data if t.name == "2026-03-01")  # the text, as it is
    assert list(first.x) == ["03/2026", "04/2026"]
    assert first.customdata[0][0] == "2026-03" and first.customdata[0][2] == "03/2026"
    assert first.customdata[0][4] == f"1{THIN}234,5 (98,4%)"


def test_a_legend_of_months_in_plotly():
    charts_plotly = pytest.importorskip("yamlboard.charts_plotly")
    _, french = reports()
    figure = charts_plotly.build(DATA, ChartType.COLUMN, french, "code", SUM, "day", color_grain=Grain.MONTH)
    assert {t.name for t in figure.data} == {"03/2026", "04/2026", "05/2026"}
    assert all(c[1][:5] == "2026-" and c[3][-5:] == "/2026" for t in figure.data for c in t.customdata)


# --- the texts ----------------------------------------------------------------------------------------------------------------


def test_a_card():
    axis = AxisDef(units=Units.THOUSANDS, decimals=1, prefix="$")
    assert kpi.number(1234567.8, axis, DE) == "$1.234,6 k"
    assert kpi.change(1500, 1000, AxisDef(), DE) == "+500 (+50,0%)"
    assert kpi.span_text((datetime(2026, 3, 1), datetime(2026, 3, 31, 23, 59, 59)), DE) == "01.03.2026 to 31.03.2026"


def test_the_table_of_a_chart():
    _, french = reports()
    df = DATA.groupby("day", as_index=False)[SUM.alias].sum()
    out = chart_table.numbers(df, french, [q.Group("day", Grain.MONTH)], [SUM])
    page = chart_table.html(out, "t", FR)
    assert "<td style=\"text-align: left\">03/2026</td>" in page and f"1{THIN}254,5" in page


def test_the_caption_of_a_filter():
    _, french = reports()
    f = q.Filter("day", "between", (date(2026, 3, 1), date(2026, 3, 7)))
    assert dashboards.filter_text(f, french) == "day: 01/03/2026 to 07/03/2026"
    assert dashboards.filter_text(q.Filter("code", "in", ("2026-03-01",)), french) == "code: 2026-03-01"
    assert dashboards.filter_text(q.Filter("amount", "between", (1000, None)), french) == f"amount: from 1{THIN}000"


def test_a_gantt_s_tooltip():
    report = Report.model_validate({"id": "g", "title": "G", "sql": "select 1", "dates": "31.12.2026", "fields": [
        {"name": "s", "type": "date"}, {"name": "e", "type": "date"}, {"name": "l"}], "gantt": {"start": "s", "end": "e", "label": "l"}})
    df = pd.DataFrame({"yb_label": ["a"], "yb_start": [date(2026, 3, 1)], "yb_end": [date(2026, 3, 3)]})
    rows = gantt.bars(df, report, datetime(2026, 3, 2)).rows
    assert (rows["from"][0], rows["to"][0]) == ("01.03.2026", "03.03.2026")


# --- the page -----------------------------------------------------------------------------------------------------------------


@pytest.fixture
def page(tmp_path, monkeypatch):
    (tmp_path / "datasources.yml").write_text("default: 'duckdb:///:memory:'\n")
    (tmp_path / "board.yml").write_text("region: de-DE\n")
    (tmp_path / "r.yml").write_text(yaml.safe_dump({**REPORT, "sql": """
        select date '2026-03-01' as day, timestamp '2026-03-01 08:30' as ts, 'a' as code, 1234.5 as amount union all
        select date '2026-04-02', timestamp '2026-04-02 09:00', 'b', 2000000.25""", "view": {
            "rows": ["day"], "grains": {"day": "day"}, "measures": [{"field": "amount", "aggregation": "sum"}]}}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["advanced"] = True
    return at


def test_the_detail_the_pivot_and_the_filters(page):
    page.run()
    page.segmented_control(key="r:mode:advanced").set_value(["Chart", "Pivot", "Detail"]).run()
    assert not page.exception and not page.error
    assert detail_of(page).iloc[1].tolist() == ["02.04.2026", "02.04.2026 09:00:00+00:00", "b", "2.000.000,25"]
    assert page.selectbox(key="r:number_style").value == "1.234,56"
    assert charts_of(page)
    styled = page.dataframe[0].proto.arrow_data.styler  # the texts Streamlit shows in place of the values
    assert b"2.000.000,25" in styled.display_values and b"02.04.2026" in styled.display_values
    page.segmented_control(key="r:grain:day").set_value(Grain.MONTH).run()
    assert b"04.2026" in page.dataframe[0].proto.arrow_data.styler.display_values and not page.exception


@pytest.mark.parametrize("links", [False, True])
@pytest.mark.parametrize("how", ["region: de-DE", "", "currency"])
def test_a_pivot_too_wide_to_format_shows_plain(page, tmp_path, monkeypatch, how, links):
    """2,000 rows by 180 columns of 9,000 groups: Streamlit refuses to style so many cells, and the page stopped."""
    monkeypatch.setenv(i18n.VAR, "fr" if how == "" else "en")
    (tmp_path / "board.yml").write_text(how if how.startswith("region") else "")
    fields = [{**f, "groupable": True, "currency": "EUR"} if f["name"] == "amount" and how == "currency" else {**f, "groupable": f["name"] != "amount"}
              for f in REPORT["fields"]]
    if links:
        fields = [{**f, "link": {"report": "other", "filters": {"code": "code"}}} if f["name"] == "code" else f for f in fields]
    (tmp_path / "r.yml").write_text(yaml.safe_dump({**REPORT, "fields": fields, "sql": """
        select date '2026-01-01' + cast(i % 180 as integer) as day, timestamp '2026-03-01 08:30' as ts, 'c' || (i % 2000) as code,
               1234.5 as amount from range(9000) t(i)""", "view": {
            "rows": ["code"], "columns": ["day"], "grains": {"day": "day"}, "measures": [{"field": "amount", "aggregation": "sum"}]}}))
    (tmp_path / "z.yml").write_text("id: other\ntitle: Z\nsql: select 1 as code\nfields: [{name: code, filterable: true}]")
    page.query_params["report"] = "r"
    page.run()
    page.segmented_control(key="r:mode:advanced").set_value(["Pivot"]).run()
    assert not page.exception and not page.error
    table = page.dataframe[0]
    assert table.value.shape == (2000, 181) and not table.proto.arrow_data.styler.display_values
    assert table.value.iloc[:, 1:].sum().sum() == 9000 * 1234.5  # numbers still: they sort
    assert any(("100,000" in c.value or "100\u202f000" in c.value) for c in page.caption)


def test_only_a_table_that_would_be_formatted_is_too_large():
    wide = pd.DataFrame(0.5, index=range(1001), columns=range(100))
    assert not report_view.too_large(wide, formats.PLAIN) and report_view.written(wide, formats.PLAIN) is wide
    assert report_view.too_large(wide, formats.PLAIN, {0: ("€", "")}) and report_view.too_large(wide, Formats(numbers="1 234,56"))
    assert not report_view.too_large(wide.head(1000), Formats(numbers="1 234,56"))


def test_an_import_of_the_separators_still_wins(page):
    page.session_state["r:number_style"] = "1,234.56"
    page.run()
    page.segmented_control(key="r:mode:advanced").set_value(["Detail"]).run()
    assert detail_of(page).iloc[1, 3] == "2,000,000.25"


def test_downloads_and_the_sql_are_the_same(page, tmp_path):
    from yamlboard.cli import main

    out = tmp_path / "x.csv"
    assert main(["export", "r", "--reports", str(tmp_path), "--view", "detail", "--format", "csv", "-o", str(out), "--log-dir", "-"]) == 0
    assert "2026-03-01" in out.read_text() and "1234.5" in out.read_text()

