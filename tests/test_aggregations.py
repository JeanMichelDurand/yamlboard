"""A report's own ``aggregations``: functions of its database, from the YAML to every place that shows a measure."""

import csv
import io
import json
from pathlib import Path

import duckdb
import jsonschema
import numpy as np
import pandas as pd
import pytest
import yaml
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from tests.conftest import db_url
from yamlboard import alerts, chart_engine, charts, discover, maps, page_parts, report_forms, report_schema, settings
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import for_name
from yamlboard.engine import Workspace, columns_for, dialect_of, engine_for, run
from yamlboard.schema import (
    Aggregation,
    ChartFormat,
    ChartType,
    CustomAggregation,
    Empty,
    FieldType,
    Report,
    parse_report,
)

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"
GEO = CustomAggregation("geo_mean")
FUNCTION = {"function": "fin.geo_mean", "label": "Geometric mean", "fields": ["amount"]}
FIELDS = [
    {"name": "region", "groupable": True, "filterable": True},
    {"name": "channel", "groupable": True},
    {"name": "amount", "type": "number", "label": "Amount"},
    {"name": "items", "type": "integer"},
    {"name": "secret", "type": "number", "visible": False},
]


def doc(functions=None, fields=FIELDS, **more):
    return {"id": "sales", "title": "Sales", "datasource": "db", "sql": "select * from sales", "fields": fields,
            "aggregations": {"geo_mean": FUNCTION} if functions is None else functions, **more}


def report(functions=None, fields=FIELDS, **more) -> Report:
    return Report.model_validate(doc(functions, fields, **more))


def refused(match, functions=None, fields=FIELDS, **more):
    with pytest.raises(ValidationError, match=match):
        report(functions, fields, **more)


def field(name, **more):
    return [{**f, **more} if f["name"] == name else f for f in FIELDS]


def offered(r: Report) -> dict[str, list[str]]:
    return {f.name: [str(a) for a in f.measures if isinstance(a, CustomAggregation)] for f in r.fields}


# --- what the YAML declares --------------------------------------------------------------------------------------

def test_a_named_field_offers_the_function_after_its_own_measures():
    r = report()
    assert offered(r) == {"region": [], "channel": [], "amount": ["geo_mean"], "items": [], "secret": []}
    assert r.field_map["amount"].measures[:2] == (Aggregation.COUNT, Aggregation.COUNT_DISTINCT)
    assert "measures" not in r.field_map["amount"].model_fields_set  # still a default: the list is not the file's


def test_a_type_offers_it_on_its_shown_fields_and_leaves_a_list_as_it_is():
    by_type = {"geo_mean": {"function": "geo_mean", "types": ["number", "int"]}}
    assert offered(report(by_type)) == {"region": [], "channel": [], "amount": ["geo_mean"], "items": ["geo_mean"],
                                        "secret": []}
    assert offered(report(by_type, field("amount", measures=["sum"])))["amount"] == []
    assert offered(report(by_type, field("amount", measures=["sum", "Geo_Mean"])))["amount"] == ["geo_mean"]


def test_a_hidden_field_offers_it_when_named():
    r = report({"geo_mean": {**FUNCTION, "fields": ["secret"]}})
    assert r.field_map["secret"].measures == (GEO,)


def test_a_report_read_back_is_the_same():
    r = report(view={"rows": ["region"], "measures": [{"field": "amount", "aggregation": "geo_mean"}]})
    again = Report.model_validate(r.model_dump(mode="json", exclude_unset=True))
    assert again.fields == r.fields and again.view.measures[0].aggregation == GEO


@pytest.mark.parametrize("name", ["f; drop table x", "a.b.c", "f(x)", "f x", "f--", '"a"b"', '"a:b"', '"a\\b"', '"a%b"', "1f",
                                  "", ".f", "f.", "f\n", 'f"', "é"])
def test_what_is_not_a_functions_name_is_refused(name):
    refused("not a function's name", {"geo_mean": {**FUNCTION, "function": name}})


@pytest.mark.parametrize("functions, match", [
    ({"sum": FUNCTION}, "standard aggregation's"),
    ({"mean": FUNCTION}, "standard aggregation's"),
    ({"Geo": FUNCTION}, "not a name"),
    ({"g" * 31: FUNCTION}, "not a name"),
    ({"geo_mean": {**FUNCTION, "returns": "string"}}, "a measure is a number"),
    ({"geo_mean": {"function": "f"}}, "name the `fields` or the `types`"),
    ({"geo_mean": {**FUNCTION, "fields": ["nope"]}}, "not a field: nope"),
    ({"geo_mean": {"function": "f", "types": ["boolean"]}}, "no field offers it"),
    ({"geo_mean": {**FUNCTION, "label": "average"}}, "already the one of avg"),
    ({"geo_mean": FUNCTION, "other": FUNCTION}, "already the one of geo_mean"),
    ({"geo_mean": {**FUNCTION, "arguments": 2}}, "Extra inputs"),
])
def test_a_declaration_that_cannot_work_is_refused(functions, match):
    refused(match, functions)


def test_fields_and_functions_that_disagree_are_refused():
    refused("'geo' is not an aggregation .*declared under", fields=field("amount", measures=["geo"]))
    refused("lists its measures without it: add geo_mean", fields=field("amount", measures=["sum"]))
    refused("applies neither to it nor to its type", fields=field("items", measures=["geo_mean"]))
    refused("'geo' is not an aggregation", view={"measures": [{"field": "amount", "aggregation": "geo"}]})
    refused("geo_mean of 'items' is not allowed", view={"measures": [{"field": "items", "aggregation": "geo_mean"}]})
    refused("only supports count", view={"measures": [{"field": "*", "aggregation": "geo_mean"}]})


def test_a_function_whose_column_would_have_a_fields_name_is_refused():
    refused("would have the name of the field", fields=[*FIELDS, {"name": "geo_mean_amount"}])


def test_a_report_with_sources_takes_none():
    refused("in-memory DuckDB", sources={"sales": {"datasource": "db", "sql": "select 1 as x"}}, datasource=None)


def test_the_schema_accepts_a_declared_name_and_refuses_one_nobody_declared():
    check = jsonschema.Draft202012Validator(report_schema.build())
    view = {"measures": [{"field": "amount", "aggregation": "geo_mean"}]}
    assert check.is_valid(doc(view=view))
    alone = {k: v for k, v in doc(view=view).items() if k != "aggregations"}
    assert not check.is_valid(alone)
    assert not check.is_valid(doc({"geo_mean": {**FUNCTION, "function": "f(x)"}}))


# --- the SQL -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("dialect, function, sql", [
    ("postgresql", "Fin.Geo_Mean", '"fin"."geo_mean"(amount)'),
    ("postgresql", 'fin."GeoMean"', '"fin"."GeoMean"(amount)'),
    ("oracle", "fin.geo_mean", '"FIN"."GEO_MEAN"(amount)'),
    ("oracle", '"geoMean"', '"geoMean"(amount)'),
    ("duckdb", "Geo_Mean", '"Geo_Mean"(amount)'),
])
def test_every_part_of_the_name_is_quoted(dialect, function, sql):
    r = report({"geo_mean": {**FUNCTION, "function": function}})
    assert sql in q.aggregate(r, for_name(dialect), {}, rows=[q.Group("region")], measures=[q.Measure("amount", GEO)]).sql


def test_a_name_from_elsewhere_reaches_no_sql():
    r, d = report(), for_name("duckdb")
    for m in (q.Measure("amount", CustomAggregation("pg_sleep")), q.Measure("items", GEO)):
        with pytest.raises(q.NotAllowed):
            q.aggregate(r, d, {}, measures=[m])
    assert "geo_mean_amount" in settings.measures(r) and "pg_sleep_amount" not in settings.measures(r)


def test_another_database_refuses_it():
    with pytest.raises(q.NotAllowed, match="not available on snowflake"):
        q.aggregate(report(), for_name("snowflake"), {}, measures=[q.Measure("amount", GEO)])


def test_a_report_on_another_database_does_not_open(tmp_path):
    (tmp_path / "datasources.yml").write_text(f"db: sqlite:///{tmp_path / 'x.db'}\n")
    (tmp_path / "sales.yml").write_text(yaml.safe_dump(doc()))
    ws = Workspace.open(tmp_path)
    assert not ws.reports and "only on PostgreSQL, Oracle and DuckDB" in " ".join(map(str, ws.errors.values()))


# --- the charts --------------------------------------------------------------------------------------------------

ADDITIVE = {"geo_mean": {**FUNCTION, "additive": True}}
G, S = q.Measure("amount", GEO), q.Measure("amount", Aggregation.SUM)


@pytest.mark.parametrize("kind, measures, split, drawn", [
    (ChartType.COLUMN, [G], "channel", True), (ChartType.LINE, [G], "channel", True), (ChartType.AREA, [G], None, True),
    (ChartType.COLUMN_STACKED, [G], None, True), (ChartType.COLUMN, [G, S], None, True),
    (ChartType.COLUMN_STACKED, [S], "channel", True),
    (ChartType.PIE, [G], None, False), (ChartType.DONUT, [G], None, False), (ChartType.COLUMN_PERCENT, [G], None, False),
    (ChartType.AREA, [G], "channel", False), (ChartType.BAR_STACKED, [G], "channel", False),
    (ChartType.COLUMN_STACKED, [S, G], None, False),
])
def test_a_chart_that_adds_parts_up_is_refused(kind, measures, split, drawn):
    why = charts.adds_up(report(), kind, measures, split)
    assert (why is None) == drawn
    assert charts.adds_up(report(ADDITIVE), kind, measures, split) is None
    assert drawn or "Geometric mean of Amount cannot be added up" in why


@pytest.mark.parametrize("name", ["p90", "p95"])
def test_a_percentile_is_not_added_up_either(name):
    r = report({}, field("amount", measures=["sum", "avg", "median", name]))
    m = q.Measure("amount", Aggregation(name))
    for kind, split in ((ChartType.PIE, None), (ChartType.COLUMN_PERCENT, None), (ChartType.BAR_STACKED, "channel")):
        assert "of Amount cannot be added up" in charts.adds_up(r, kind, [m], split)
        for released in (Aggregation.AVG, Aggregation.MEDIAN):  # drawn before 1.12, and still
            assert charts.adds_up(r, kind, [q.Measure("amount", released)], split) is None
    assert charts.adds_up(r, ChartType.COLUMN, [m], "channel") is None
    view = {"rows": ["region"], "measures": [{"field": "amount", "aggregation": name}]}
    listed = field("amount", measures=["avg", name])
    with pytest.raises(ValidationError, match=f"{name} of 'amount' cannot be added up: use column, bar or line") as e:
        report({}, listed, view={**view, "chart": "pie"})
    assert "additive" not in str(e.value)  # nothing to declare: it is not the report's own
    refused(f"view.share: {name} of 'amount' cannot be added up", {}, listed,
            view={**view, "columns": ["channel"], "chart": "column", "share": {"values": ["web"]}})
    assert report({}, listed, view={**view, "chart": "line"})


@pytest.mark.parametrize("engine", ["vega", "plotly"])
def test_no_engine_draws_a_refused_chart(engine, monkeypatch):
    import streamlit as st

    said, built = [], []
    monkeypatch.setattr(st, "info", lambda text, **_: said.append(text))
    monkeypatch.setattr(charts, "build", lambda *a, **k: built.append(a))
    monkeypatch.setenv("YAMLBOARD_CHARTS", engine)
    df = pd.DataFrame({"region": ["N"], G.alias: [1.0]})
    chart_engine.show(df, ChartType.PIE, report(), "region", [G], key="k")
    assert len(said) == 1 and not built


def test_a_view_that_opens_on_a_refused_chart_does_not_load():
    view = {"rows": ["region"], "measures": [{"field": "amount", "aggregation": "geo_mean"}]}
    refused("view.chart: a pie chart adds up", view={**view, "chart": "pie"})
    refused("view.chart: a column-stacked chart with a split", view={**view, "columns": ["channel"], "chart": "column-stacked"})
    assert report(view={**view, "columns": ["channel"], "chart": "column"})


def test_an_additive_function_is_drawn_and_shared_as_a_sum():
    view = {"rows": ["region"], "columns": ["channel"], "measures": [{"field": "amount", "aggregation": "geo_mean"}],
            "chart": "column-stacked", "share": {"values": ["web"]}}
    r = report(ADDITIVE, view=view)
    assert charts.no_share(r, ChartType.COLUMN_STACKED, [G], "channel") is None
    refused("not said to be additive", view=view)
    refused("view.share: geo_mean of 'amount'", view={**view, "chart": "column"})
    df = pd.DataFrame({"region": ["N", "N", "S"], "channel": ["web", "shop", "web"], G.alias: [1.0, 2.0, 3.0]})
    for functions, empty in ((ADDITIVE, 0.0), (None, None)):
        filled = charts.fill(df, ChartType.COLUMN, report(functions), "region", [G], "channel", None, Empty.ZERO)
        value = filled[(filled.region == "S") & (filled.channel == "shop")][G.alias].iloc[0]
        assert value == empty if empty is not None else pd.isna(value)


PLACES = "select * from (values (48.0, 2.0, 'a', 3.0), (48.0, 2.0, 'b', 4.0), (10.0, 5.0, 'c', 5.0)) t(lat, lon, name, v)"
PLACE_FIELDS = [{"name": "lat", "type": "number"}, {"name": "lon", "type": "number"}, {"name": "name"},
                {"name": "v", "type": "number"}]


def _places(function, additive=True, sql=PLACES):
    return report({"geo_mean": {"function": function, "fields": ["v"], "additive": additive}}, PLACE_FIELDS, sql=sql,
                  map={"lat": "lat", "lon": "lon", "label": "name"})


def _mapped(engine, r):
    """The function on each row alone, and on each place."""
    d, cmap, m = dialect_of(engine), columns_for(engine, r, {}), q.Measure("v", GEO)
    points = run(engine, q.map_points(r, d, {}, [], m, columns_map=cmap))
    cells = run(engine, q.map_cells(r, d, {}, q.GRID[0], [], m, columns_map=cmap))
    return ({n: float(s) for n, s in zip(points.yb_label, points.yb_s, strict=True)},
            sorted(float(s) for s in cells.yb_s))


def test_a_map_shows_an_additive_function_by_row_and_by_place(folder):
    engine = engine_for(f"duckdb:///{folder.parent / 'sales.duckdb'}")
    with duckdb.connect(str(folder.parent / "sales.duckdb")) as con:
        con.execute("create macro fin.squares(x) as sum(x * x)")
    r, m = _places("fin.squares"), q.Measure("v", GEO)
    assert _mapped(engine, r) == ({"a": 9.0, "b": 16.0, "c": 25.0}, [25.0, 25.0])  # not the row's own value
    assert q.map_takes(r, m) and maps.map_measure("v", GEO, "x").additive
    assert not q.map_takes(_places("fin.squares", False), m)
    with pytest.raises(q.NotAllowed, match="a map cannot show"):
        q.map_points(_places("fin.squares", False), for_name("duckdb"), {}, [], m)


# --- on DuckDB, end to end ---------------------------------------------------------------------------------------

ROWS = [("N", "web", 2.0, 1), ("N", "shop", 8.0, 2), ("S", "web", 5.0, 3), ("S", "web", 20.0, 4)]
VIEW = {"rows": ["region"], "chart": "column", "measures": [{"field": "amount", "aggregation": "geo_mean"}]}


@pytest.fixture
def folder(tmp_path):
    db = tmp_path / "sales.duckdb"
    with duckdb.connect(str(db)) as con:
        con.execute("create table sales(region text, channel text, amount double, items integer, secret double)")
        con.executemany("insert into sales values (?, ?, ?, ?, 1)", ROWS)
        con.execute("create schema fin; create macro fin.geo_mean(x) as exp(avg(ln(x)));"
                    "create macro fin.twice(x) as x * 2; create macro fin.word(x) as max('a');")
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "datasources.yml").write_text(f"db: 'duckdb:///{db}'\n")
    (reports / "sales.yml").write_text(yaml.safe_dump(doc(view=VIEW)))
    return reports


def declare(folder, **function):
    (folder / "sales.yml").write_text(yaml.safe_dump(doc({"geo_mean": {**FUNCTION, **function}}, view=VIEW)))


def test_it_is_computed_by_group_and_over_all(folder):
    ws = Workspace.open(folder)
    r, engine = ws.reports["sales"], engine_for(f"duckdb:///{folder.parent / 'sales.duckdb'}")
    cmap = columns_for(engine, r, {})
    df = run(engine, q.aggregate(r, dialect_of(engine), {}, rows=[q.Group("region")], measures=[G, S], columns_map=cmap))
    assert df[G.alias].round(6).tolist() == [4.0, 10.0] and df[S.alias].tolist() == [10.0, 25.0]
    df = run(engine, q.aggregate(r, dialect_of(engine), {}, measures=[G], columns_map=cmap))
    assert df[G.alias].round(4).tolist() == [6.3246]


def test_a_function_that_does_not_aggregate_gives_no_number(folder):
    declare(folder, function="fin.twice")
    ws = Workspace.open(folder)
    engine = engine_for(f"duckdb:///{folder.parent / 'sales.duckdb'}")
    with pytest.raises(Exception, match="(?i)group by|aggregat"):  # a row per row, without the HAVING
        run(engine, q.aggregate(ws.reports["sales"], dialect_of(engine), {}, measures=[G]))


def test_check_runs_each_function(folder, capsys):
    assert main(["check", str(folder)]) == 0
    capsys.readouterr()


@pytest.mark.parametrize("probe", [[], ["--probe-only"]])
@pytest.mark.parametrize("function", ["fin.gone", "fin.twice"])
def test_check_fails_on_a_function_that_is_missing_or_does_not_aggregate(folder, capsys, probe, function):
    (folder / "sales.yml").write_text(yaml.safe_dump(doc({"geo_mean": {**FUNCTION, "function": function}})))  # not in the view
    assert main(["check", str(folder), *probe]) == 1
    out = capsys.readouterr()
    assert f"aggregations.geo_mean ({function})" in out.out + out.err


@pytest.mark.parametrize("more, message", [
    ({"function": "fin.word"}, "returned str, not the number"),
    ({"returns": "integer"}, "not the integer it declares"),
])
def test_check_fails_on_another_type_than_declared(folder, capsys, more, message):
    declare(folder, **more)
    code = main(["check", str(folder)])
    out = capsys.readouterr()
    assert code == 1 and message in out.out + out.err


def test_the_export_holds_it(folder, tmp_path):
    out = tmp_path / "o.csv"
    assert main(["export", "sales", "--reports", str(folder), "--format", "csv", "-o", str(out)]) == 0
    rows = list(csv.DictReader(io.StringIO(out.read_text())))
    assert [round(float(r["geo_mean_amount"]), 6) for r in rows] == [4.0, 10.0]


def test_an_alert_measures_it(folder):
    alert = {"name": "Low", "by": "region", "measure": {"field": "amount", "aggregation": "geo_mean"},
             "when": {"below": 5}, "notify": ["ops"]}
    r = report(alerts=[alert])
    assert not alerts.problems(r)


@pytest.mark.parametrize("functions", [None, {}])
@pytest.mark.parametrize("measure, match", [
    ({"field": "items", "aggregation": "summ"}, "alert 'Low': 'summ' is not an aggregation .one of count, "),
    ({"field": "*", "aggregation": "summ"}, "'summ' is not an aggregation"),
])
def test_an_alert_on_a_name_nobody_declared_does_not_load(functions, measure, match):
    refused(match, functions, alerts=[{"name": "Low", "measure": measure, "when": {"below": 5}, "notify": ["ops"]}])


@pytest.mark.parametrize("name", ["items", "nope", "*"])
def test_an_alert_on_a_field_that_does_not_offer_the_function_does_not_load(name):
    refused("alert 'Low': geo_mean of .* is not allowed by the field", alerts=[
        {"name": "Low", "measure": {"field": name, "aggregation": "geo_mean"}, "when": {"below": 5}, "notify": ["ops"]}])


def test_an_alert_on_a_standard_measure_the_field_leaves_out_still_loads():
    r = report(fields=field("items", measures=["sum"]), alerts=[
        {"name": "Low", "measure": {"field": "items", "aggregation": "avg"}, "when": {"below": 5}, "notify": ["ops"]}])
    assert alerts.problems(r)  # said by ``yamlboard alert``, as before


def test_check_fails_on_a_misspelt_aggregation_in_an_alert(folder, capsys):
    (folder / "sales.yml").write_text(yaml.safe_dump(doc({}, alerts=[
        {"name": "Low", "measure": {"field": "items", "aggregation": "summ"}, "when": {"below": 5}, "notify": ["ops"]}])))
    assert main(["check", str(folder)]) == 1
    assert "'summ' is not an aggregation" in "".join(capsys.readouterr())


@pytest.mark.parametrize("url, limit", [("postgresql+psycopg://u@h/d", 63), ("oracle+oracledb://u@h/d", 128),
                                        ("duckdb:///x.duckdb", None)])
def test_a_column_name_longer_than_the_databases_limit_is_refused(tmp_path, url, limit):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": url}))
    for size, fits in (((limit or 200), True), ((limit or 200) + 1, limit is None)):
        name = "é" + "x" * (size - len("geo_mean_") - 2)  # bytes, not characters
        (tmp_path / "sales.yml").write_text(yaml.safe_dump(doc(
            {"geo_mean": {**FUNCTION, "fields": [name]}}, [{"name": name, "type": "number"}])))
        ws = Workspace.open(tmp_path)
        assert ("sales" in ws.reports) is fits, ws.errors
        if not fits:
            assert f"longer than the {limit} bytes" in " ".join(map(str, ws.errors.values()))


def test_a_long_name_with_a_standard_aggregation_is_left_alone(tmp_path):
    (tmp_path / "datasources.yml").write_text("db: postgresql+psycopg://u@h/d\n")
    (tmp_path / "sales.yml").write_text(yaml.safe_dump(doc({}, [{"name": "x" * 62, "type": "number"}])))
    assert "sales" in Workspace.open(tmp_path).reports


def test_an_alert_runs_on_it(folder, capsys):
    alert = {"name": "Low", "by": "region", "measure": {"field": "amount", "aggregation": "geo_mean"},
             "when": {"below": 5}, "notify": ["ops"]}
    (folder / "channels.yml").write_text(yaml.safe_dump(
        {"channels": {"ops": {"type": "webhook", "url": "https://alerts.example.com/x"}}}))
    (folder / "sales.yml").write_text(yaml.safe_dump(doc(alerts=[alert])))
    code = main(["alert", str(folder), "--dry-run", "--state", str(folder.parent / "state.json")])
    out = "".join(capsys.readouterr())
    assert code == 0 and "1 of 2 on" in out and "region: N: 4 " in out, out  # S is 10


def test_a_field_edited_in_the_dev_app_keeps_following_its_default():
    text = yaml.safe_dump(doc(), sort_keys=False)
    edit = {"label": "Amount", "type": "number", "visible": True, "filterable": True, "groupable_rows": False,
            "groupable_columns": False, "grains": []}
    names = [a.value for a in report().field_map["amount"].measures]
    same = parse_report(discover.with_fields(text, {"amount": {**edit, "measures": names}}))
    assert "measures" not in same.field_map["amount"].model_fields_set and GEO in same.field_map["amount"].measures
    fewer = parse_report(discover.with_fields(text, {"amount": {**edit, "measures": ["sum", "geo_mean"]}}))
    assert fewer.field_map["amount"].measures == (Aggregation.SUM, GEO)


@pytest.mark.parametrize("functions, order", [(ADDITIVE, ["S", "N"]), (None, ["N", "S"])])
def test_bars_by_value_total_the_parts_of_an_additive_one(functions, order):
    m = q.Measure("amount", GEO)
    df = pd.DataFrame({"region": ["N", "S", "S"], "channel": ["a", "a", "b"], m.alias: [5.0, 4.0, 3.0]})
    fmt = ChartFormat(sort_by_value=True)  # S: 7 in all, its highest part 4
    assert charts.by_value(df, ChartType.COLUMN, report(functions), "region", m, fmt) == order


def test_a_field_edited_on_the_reports_page_keeps_following_its_default():
    r, items = report(), doc()["fields"]
    declared = discover.declared_aggregations(doc())
    before = page_parts.field_edits(page_parts.field_frame(r))

    def written(**edit):
        return report_forms.with_fields(items, before, before | {"amount": before["amount"] | edit}, declared)

    same = parse_report(yaml.safe_dump(doc(fields=written(label="Total")))).field_map["amount"]
    assert same.label == "Total" and "measures" not in same.model_fields_set and GEO in same.measures
    built_in = [m for m in before["amount"]["measures"] if m not in declared]
    for measures in (["sum", "geo_mean"], built_in):  # its own function taken off is a choice, not the default
        assert next(f for f in written(measures=measures) if f["name"] == "amount")["measures"] == measures


@pytest.fixture
def app(folder, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["report"] = "sales"
    return at


def test_a_kpi_card_shows_it(app, folder):
    (folder / "sales.yml").write_text(yaml.safe_dump(doc(
        view={"chart": "kpi", "measures": [{"field": "amount", "aggregation": "geo_mean", "good": "up"}]})))
    app.run()
    assert not app.exception and [m.label for m in app.metric] == ["Geometric mean of Amount"], app.metric
    assert app.metric[0].value not in ("", "–")


def charts_of(at):
    return at.get("arrow_vega_lite_chart") or at.get("vega_lite_chart")


def test_the_explorer_offers_it_and_explains_the_chart_it_refuses(app):
    app.run()
    assert not app.exception and not app.error and charts_of(app)
    assert "Geometric mean of Amount" in app.multiselect(key="sales:measures").options
    app.session_state["sales:chart"] = ChartType.PIE
    app.run()
    assert not app.exception and not charts_of(app)
    assert any("Geometric mean of Amount cannot be added up" in i.value for i in app.info)


def test_the_editor_of_a_reports_fields_offers_it(app, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    app.run()
    app.button(key="yb:edit_open").click().run()
    assert not app.exception and not app.error
    table = next(e.proto for e in app.dataframe if "yb:edit:fields:" in e.proto.id)
    offered = json.loads(table.columns)["measures"]["type_config"]["options"]
    names = [o["label"] if isinstance(o, dict) else o for o in offered]
    assert "Geometric mean" in names and "Average" in names, names


def test_a_dashboard_draws_it(app, folder):
    (folder / "dashboards").mkdir()
    cells = [{"report": "sales", "view": {"chart": "line", "row": "region", "measures": ["geo_mean_amount"]}}]
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": cells}))
    app.run()
    app.switch_page("board_pages/dashboard.py")
    app.run()
    assert not app.exception and not app.error and len(charts_of(app)) == 1


@pytest.mark.parametrize("additive", [True, False])
def test_a_dashboards_map_draws_an_additive_function_and_explains_the_other(app, folder, monkeypatch, additive):
    with duckdb.connect(str(folder.parent / "sales.duckdb")) as con:
        con.execute("create macro fin.squares(x) as sum(x * x)")
    (folder / "sales.yml").write_text(yaml.safe_dump(doc(
        {"geo_mean": {"function": "fin.squares", "fields": ["v"], "additive": additive}}, PLACE_FIELDS, sql=PLACES,
        map={"lat": "lat", "lon": "lon", "label": "name"})))
    (folder / "dashboards").mkdir()
    cells = [{"report": "sales", "view": {"views": {"basic": ["Map"]}, "measures": ["geo_mean_v"]}}]
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": cells}))
    drawn = []
    monkeypatch.setattr(maps, "map_chart", lambda cells, *a, **k: drawn.append(sorted(cells["yb_s"])))
    app.run()
    app.switch_page("board_pages/dashboard.py")
    app.run()
    assert not app.exception and not app.error
    assert (drawn == [[25.0, 25.0]]) is additive
    assert any("A map cannot show" in i.value for i in app.info) is not additive


# --- on the servers ----------------------------------------------------------------------------------------------

def _check_on(url, function, rows, tmp_path, capsys):
    """The value by region and over all, then ``check`` on the function and on one that is not there."""
    engine = engine_for(url)
    r = report({"geo_mean": {**FUNCTION, "function": function}}, FIELDS[:1] + FIELDS[2:3], sql=rows)
    d, cmap = dialect_of(engine), columns_for(engine, r, {})
    df = run(engine, q.aggregate(r, d, {}, rows=[q.Group("region")], measures=[G], columns_map=cmap))
    assert [float(v) for v in df[G.alias]] == [16.0, 100.0]
    df = run(engine, q.aggregate(r, d, {}, measures=[G], columns_map=cmap))
    assert [float(v) for v in df[G.alias]] == [1600.0]
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": url}))
    for name, code in ((function, 0), ("yb_not_there", 1)):
        (tmp_path / "sales.yml").write_text(yaml.safe_dump(
            doc({"geo_mean": {**FUNCTION, "function": name}}, FIELDS[:1] + FIELDS[2:3], sql=rows)))
        for probe in ([], ["--probe-only"]):
            assert main(["check", str(tmp_path), *probe]) == code, capsys.readouterr()
    assert "aggregations.geo_mean (yb_not_there)" in "".join(capsys.readouterr())


@pytest.mark.db("postgres")
def test_an_aggregate_of_postgresql(tmp_path, capsys):
    url = db_url("postgres")
    engine = create_engine(url)
    with engine.begin() as con:
        con.exec_driver_sql("drop schema if exists yb_udf cascade")
        con.exec_driver_sql("create schema yb_udf")
        con.exec_driver_sql('create aggregate yb_udf."Product"(numeric) (sfunc = numeric_mul, stype = numeric, initcond = 1)')
    try:
        points, cells = _mapped(engine_for(url), _places('yb_udf."Product"', sql=PLACES.replace(".0", "::numeric")))
        assert points == {"a": 3.0, "b": 4.0, "c": 5.0} and cells == [5.0, 12.0]
        _check_on(url, 'YB_UDF."Product"', "select r as region, v::numeric as amount from "
                  "(values ('N', 2), ('N', 8), ('S', 5), ('S', 20)) t(r, v)", tmp_path, capsys)
    finally:
        with engine.begin() as con:
            con.exec_driver_sql("drop schema yb_udf cascade")
        engine.dispose()


@pytest.mark.db("postgres")
def test_check_fails_on_an_aggregate_the_login_may_not_run(tmp_path, capsys):
    url = make_url(db_url("postgres"))
    engine = create_engine(url)
    drop = "drop schema if exists yb_udf cascade", "drop role if exists yb_udf_reader"
    with engine.begin() as con:
        for sql in (*drop, "create schema yb_udf", "create role yb_udf_reader login password 'yb'",
                    "create aggregate yb_udf.product(numeric) (sfunc = numeric_mul, stype = numeric, initcond = 1)",
                    "grant usage on schema yb_udf to yb_udf_reader",
                    "revoke execute on function yb_udf.product(numeric) from public"):
            con.exec_driver_sql(sql)
    try:
        reader = url.set(username="yb_udf_reader", password="yb").render_as_string(hide_password=False)
        (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"db": reader}))
        (tmp_path / "sales.yml").write_text(yaml.safe_dump(doc(
            {"geo_mean": {**FUNCTION, "function": "yb_udf.product"}}, FIELDS[2:3], sql="select 2::numeric as amount")))
        for probe in ([], ["--probe-only"]):
            assert main(["check", str(tmp_path), *probe]) == 1
            assert "permission denied" in "".join(capsys.readouterr())
    finally:
        with engine.begin() as con:
            for sql in drop:
                con.exec_driver_sql(sql)
        engine.dispose()


ORACLE_TYPE = """create or replace type yb_product_t as object (total number,
  static function ODCIAggregateInitialize(ctx in out yb_product_t) return number,
  member function ODCIAggregateIterate(self in out yb_product_t, value in number) return number,
  member function ODCIAggregateTerminate(self in yb_product_t, result out number, flags in number) return number,
  member function ODCIAggregateMerge(self in out yb_product_t, other in yb_product_t) return number)"""
ORACLE_BODY = """create or replace type body yb_product_t is
  static function ODCIAggregateInitialize(ctx in out yb_product_t) return number is
  begin ctx := yb_product_t(1); return ODCIConst.Success; end;
  member function ODCIAggregateIterate(self in out yb_product_t, value in number) return number is
  begin self.total := self.total * value; return ODCIConst.Success; end;
  member function ODCIAggregateTerminate(self in yb_product_t, result out number, flags in number) return number is
  begin result := self.total; return ODCIConst.Success; end;
  member function ODCIAggregateMerge(self in out yb_product_t, other in yb_product_t) return number is
  begin self.total := self.total * other.total; return ODCIConst.Success; end;
end;"""


@pytest.mark.db("oracle")
def test_an_aggregate_of_oracle(tmp_path, capsys):
    url = db_url("oracle")
    engine = create_engine(url)
    with engine.begin() as con:
        con.exec_driver_sql(ORACLE_TYPE)
        con.exec_driver_sql(ORACLE_BODY)
        con.exec_driver_sql("create or replace function yb_product(x number) return number aggregate using yb_product_t;")
        owner = con.exec_driver_sql("select user from dual").scalar_one()
    try:
        places = " union all ".join(f"select {lat} as lat, {lon} as lon, '{n}' as name, {v} as v from dual"
                                    for lat, lon, n, v in ((48, 2, "a", 3), (48, 2, "b", 4), (10, 5, "c", 5)))
        assert _mapped(engine_for(url), _places("yb_product", sql=places)) == (
            {"a": 3.0, "b": 4.0, "c": 5.0}, [5.0, 12.0])
        _check_on(url, f"{owner.lower()}.yb_product", " union all ".join(
            f"select '{r}' as region, {v} as amount from dual" for r, v in (("N", 2), ("N", 8), ("S", 5), ("S", 20))),
            tmp_path, capsys)
    finally:
        with engine.begin() as con:
            con.exec_driver_sql("drop function yb_product")
            con.exec_driver_sql("drop type yb_product_t")
        engine.dispose()


def test_the_type_it_returns_is_checked():
    r = report()
    assert r.aggregations["geo_mean"].returns is FieldType.NUMBER
    assert "2 rows" in q.aggregation_problem(r, "geo_mean", pd.DataFrame({"n": [1, 1], "v": [1.0, 2.0]}))
    assert q.aggregation_problem(r, "geo_mean", pd.DataFrame({"n": [0], "v": [None]})) is None  # no row
    for several in ([1.0, 2.0], [], np.array([1.0, 2.0]), np.array([1.0])):
        assert "not the number it declares" in q.aggregation_problem(r, "geo_mean", pd.DataFrame({"n": [1], "v": [several]}))
