"""``yamlboard validate --strict``: the keys a report does not know, and what its dashboards would leave out."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from yamlboard import cli, init_cmd, settings
from yamlboard.schema import load_reports

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = sorted({p.parent for p in (ROOT / "examples").rglob("datasources.yml")}
                 | {p.parent for p in (ROOT / "examples" / "gallery").glob("*/report.yml")})

REPORT = """\
id: sales
title: Sales
sql: select 1 as amount, 'North' as region, 'Book' as product, current_date as day
result_columns:
  - {name: amount, type: integer, measures: [sum]}
  - {name: region, filterable: true, groupable: true, colors: {North: "#2a78d6", anything: "#eb6834"}}
  - {name: product}
  - {name: day, type: date, filterable: true, groupable_rows: true, grains: [month]}
"""


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', "utf-8")
    (tmp_path / "sales.yml").write_text(REPORT, "utf-8")
    (tmp_path / "dashboards").mkdir()
    return tmp_path


def strict(folder, capsys, *more) -> tuple[int, str]:
    code = cli.main(["validate", str(folder), "--strict", *more])
    out = capsys.readouterr()
    return code, out.err + out.out


def board(folder, **doc) -> None:
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, **doc}), "utf-8")


@pytest.mark.parametrize("example", FOLDERS, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_every_example_passes(example, tmp_path, capsys):
    if example == ROOT / "examples" / "embedding" / "reports":  # its keys are made by `portal.py`, as it starts
        jwk = pytest.importorskip("joserfc.jwk")
        example = shutil.copytree(example, tmp_path / "reports")
        key = jwk.ECKey.generate_key("P-256", {"kid": "a"}).as_dict(private=False)
        (example / "portal-keys.json").write_text(json.dumps({"keys": [key]}), "utf-8")
    code, said = strict(example, capsys)
    assert code == 0, said


@pytest.mark.parametrize(("was", "now", "hint"), [
    ("title: Sales", "titel: Sales", "unknown key titel: did you mean title?"),
    ("result_columns:", "result_colums:", "unknown key result_colums: did you mean result_columns?"),
    ("{name: product}", "{nmae: product}", "unknown key result_columns.2.nmae: did you mean name?"),
    ("id: sales", "id: sales\nmap: {latitde: amount, longitude: amount}", "unknown key map.latitde: did you mean lat"),
    ("{name: product}", "{name: product, link: {reprt: r, filters: {a: b}}}", "unknown key result_columns.2.link.reprt: did you mean report?"),
    ("id: sales", "id: sales\nsources: {s: {datasorce: x, sql: select 1}}", "unknown key sources.s.datasorce: did you mean datasource?")])
def test_a_misspelt_key_is_named_where_one_is_missing(folder, capsys, was, now, hint):
    """On the board and without ``--strict``: it only said that a key was required."""
    assert was in REPORT
    (folder / "sales.yml").write_text(REPORT.replace(was, now), "utf-8")
    assert cli.main(["validate", str(folder)]) == 1
    said = "".join(capsys.readouterr())
    assert "Field required" in said and hint in said
    assert hint in next(iter(load_reports(folder)[1].values()))
    assert strict(folder, capsys)[1].count(hint) == 1


def test_a_misspelt_key_in_the_shared_sources(folder, capsys):
    (folder / "snippets").mkdir()
    (folder / "snippets" / "sources.yml").write_text("s: {datasorce: x, sql: select 1}\n", "utf-8")
    assert cli.main(["validate", str(folder)]) == 1
    assert "s: unknown key datasorce: did you mean datasource?" in "".join(capsys.readouterr())


def test_a_misspelt_key_that_is_not_needed_passes_as_before(folder, capsys):
    (folder / "sales.yml").write_text(REPORT.replace("filterable", "filtrable"), "utf-8")
    assert cli.main(["validate", str(folder)]) == 0 and "did you mean" not in "".join(capsys.readouterr())


def test_a_new_project_passes_and_its_ci_asks_for_it(tmp_path, capsys):
    assert init_cmd.init(str(tmp_path / "p")) == 0
    assert strict(tmp_path / "p", capsys)[0] == 0
    assert "yamlboard validate . --strict --format github" in (tmp_path / "p/.github/workflows/reports.yml").read_text("utf-8")


@pytest.mark.parametrize(("old", "new", "said"), [
    ("filterable: true, groupable: true", "filtrable: true, groupable: true",
     "unknown key result_columns.1.filtrable: did you mean filterable?"),
    ("id: sales", "id: sales\nzzz: 1", "unknown key zzz\n"),
    ("id: sales", "id: sales\nview: {row: [day]}", "unknown key view.row: did you mean rows?"),
    ("id: sales", "id: sales\nview: {measures: [{field: amount, aggregation: sum, agg: 1}]}", "unknown key view.measures.0.agg"),
    ("id: sales", "id: sales\nview: {axes: {primary: {unit: thousands}}}", "unknown key view.axes.primary.unit: did you mean units?"),
    ("id: sales", "id: sales\nparameters: [{name: p, defaut: 1}]", "unknown key parameters.0.defaut: did you mean default?"),  # not loaded either
])
def test_a_key_yamlboard_does_not_know_is_named_with_its_file(folder, capsys, old, new, said):
    (folder / "sales.yml").write_text(REPORT.replace(old, new, 1), "utf-8")
    code, text = strict(folder, capsys)
    assert code == 1 and f"error  {folder / 'sales.yml'}: {said}" in text


@pytest.mark.parametrize(("more", "said"), [
    ("slice: {zz: 1, rows: [day]}", "unknown key slice.zz\n"),
    ("options: {chart: {typ: line}}", "unknown key options.chart.typ: did you mean type?"),
    ("customParametersFormType: [{type: DATE_RANGE, paramsId: s, optionalParamsId: e, feild: day}]",
     "unknown key customParametersFormType.0.feild: did you mean field?"),
    ("metadata: {team: a}", "unknown key metadata\n"),
])
def test_the_older_sections_are_read_too(folder, capsys, more, said):
    (folder / "sales.yml").write_text(REPORT + "parameters: [{name: s, type: date}, {name: e, type: date}]\n" + more, "utf-8")
    code, text = strict(folder, capsys)
    assert code == 1 and said in text and text.count("unknown key") == 1


def test_an_older_name_is_not_suggested(folder, capsys):
    (folder / "sales.yml").write_text(REPORT.replace("filterable: true, groupable: true", "filterable: true, aggregations: [sum]", 1), "utf-8")
    code, text = strict(folder, capsys)
    assert code == 1
    assert "unknown key result_columns.1.aggregations" in text
    assert "agregation" not in text


def test_a_key_of_the_authors_own_starts_with_x(folder, capsys):
    (folder / "sales.yml").write_text("x-base: &b {type: integer, anything: 1}\n" + REPORT, "utf-8")
    assert strict(folder, capsys)[0] == 0
    (folder / "sales.yml").write_text(REPORT.replace("{name: product}", "{name: product, x-note: 1}"), "utf-8")
    assert "unknown key result_columns.2.x-note" in strict(folder, capsys)[1]


def test_a_key_written_twice(folder, capsys):
    (folder / "sales.yml").write_text(REPORT + "title: Other\n", "utf-8")
    code, text = strict(folder, capsys)
    assert code == 1 and f"{folder / 'sales.yml'}: line {len(REPORT.splitlines()) + 1}: this key is written twice" in text


def test_a_mistake_the_model_refuses_is_said_once(folder, capsys):
    (folder / "sales.yml").write_text(REPORT + "alerts: [{name: a, wen: {above: 1}, notify: [x]}]\n", "utf-8")
    code, text = strict(folder, capsys)
    assert code == 1 and text.count("alerts.0.wen: did you mean when?") == 1


def test_without_the_option_nothing_changes(folder, capsys):
    (folder / "sales.yml").write_text(REPORT + "zzz: 1\n", "utf-8")
    board(folder, cells=[{"report": "nope"}])
    assert cli.main(["validate", str(folder)]) == 0
    out = capsys.readouterr()
    assert out.out == "ok     sales\n" and out.err == ""


def test_older_names_anchors_and_merge_keys_pass(folder, capsys):
    (folder / "sales.yml").write_text("""\
id: sales
title: Sales
sql: select 1 as amount, 'North' as region
fields:
  - &base {mapping: amount, type: integer, filtrage: true}
  - {<<: *base, mapping: region, type: string}
""", "utf-8")
    code, said = strict(folder, capsys)
    assert code == 0, said


@pytest.mark.parametrize(("cell", "said"), [
    ({"report": "nope"}, "chart 1 (nope): no such report"),
    ({"report": "sales", "view": {"row": "product"}}, "chart 1 (sales): sales: row 'product' is not allowed"),
    ({"report": "sales", "view": {"measures": ["avg_amount"]}}, "sales: measures ['avg_amount'] is not allowed"),
    ({"report": "sales", "view": {"rows": ["region"]}}, "unknown key view.rows: did you mean row?"),
    ({"report": "sales", "view": {"sort": [{"field": "day", "desc": True}]}}, "unknown key view.sort.0.desc"),
    ({"report": "sales", "view": {"axes": {"primary": {"unts": "thousands"}}}}, "view.axes.primary.unts: did you mean units?"),
    ({"report": "sales", "view": {"series": {"sum_amount": {"chrt": "line"}}}}, "view.series.sum_amount.chrt: did you mean chart?"),
    ({"report": "sales", "view": {"filters": [{"field": "region", "op": "in", "values": ["North"], "valus": []}]}},
     "unknown key view.filters.0.valus: did you mean values?"),
    ({"report": "sales", "titel": "x"}, "unknown key titel: did you mean title?"),
    ({"report": "sales", "settings": {"period": "last_week"}}, "chart 1 (sales): period 'last_week' is none of"),
    ({"view": "views/none.json"}, "view file 'views/none.json'"),
])
def test_a_chart_that_would_leave_something_out(folder, capsys, cell, said):
    board(folder, cells=[cell])
    code, text = strict(folder, capsys)
    assert code == 1 and "error  dashboards/d.json: " in text and said in text


def test_the_dashboards_own_mistakes(folder, capsys):
    board(folder, cells=[{"report": "sales"}], variable=[], variables=[{"field": "regio", "values": []}])
    (folder / "dashboards" / "bad.json").write_text("{bad", "utf-8")
    code, text = strict(folder, capsys)
    assert code == 1
    assert "dashboards/d.json: unknown key variable: did you mean variables?" in text
    assert "dashboards/d.json: variable regio: no chart's report has a filterable field of that name" in text
    assert "dashboards/bad.json: not JSON" in text


def test_the_dashboards_own_mistakes_one_level_down(folder, capsys):
    board(folder, cells=[{"report": "sales"}], grid={"colums": 3}, colors={"regio": {"North": "#2a78d6"}, "__measure": {"a": "#2a78d6"}},
          variables=[{"field": "region", "values": [], "label": "R"}])
    code, text = strict(folder, capsys)
    assert code == 1 and text.count("error ") == 3
    assert "unknown key grid.colums: did you mean columns?" in text and "unknown key variables.0.label" in text
    assert "colors.regio: no chart's report has a field of that name" in text


@pytest.mark.parametrize("doc", [
    {"cells": [{"report": "sales", "view": {"filters": [{"field": "product", "op": "in", "values": ["SECRETV"]}]}}]},
    {"cells": [{"report": "sales", "view": {"filters": [{"field": "day", "op": "between", "values": ["SECRETV", None]}]}}]},
    {"cells": [{"report": "sales", "view": {"filters": {"SECRETV": 1}}}]},
    {"cells": [{"report": "sales", "view": {"share": {"day": ["SECRETV"]}}}]},
    {"cells": [{"report": "sales", "view": {"colors": {"region": {"SECRETV": "red"}}}}]},
    {"cells": [{"report": "sales"}], "variables": [{"field": "day", "values": ["SECRETV", "SECRETV"]}]},
    {"cells": [{"report": "sales"}], "variables": [{"feild": "day", "values": ["SECRETV"]}]},
    {"cells": [{"report": "sales"}], "colors": {"region": ["SECRETV"]}},
    {"cells": [["SECRETV"]]},
    {"cells": ["SECRETV"]},
    {"cells": [{"report": "sales", "settings": "SECRETV"}]},
    {"cells": [{"report": "sales"}], "variables": ["SECRETV"]},
    {"cells": [{"report": "sales"}], "variables": "SECRETV"},
    {"cells": [{"report": "sales"}], "settings": "SECRETV"},
    {"cells": [{"report": "sales"}], "colors": "SECRETV"},
    {"cells": [{"report": "sales"}], "grid": "SECRETV"},
])
def test_no_message_quotes_a_value(folder, capsys, doc):
    board(folder, **doc)
    text = strict(folder, capsys)[1]
    assert re.search("(error|warn) +dashboards/d.json: ", text) and "SECRETV" not in text


def test_a_report_that_did_not_load_is_not_said_to_be_missing(folder, capsys):
    (folder / "sales.yml").write_text(REPORT.replace("title: Sales\n", ""), "utf-8")
    board(folder, cells=[{"report": "sales"}])
    text = strict(folder, capsys)[1]
    assert "chart 1 (sales): its report did not load" in text and "no such report" not in text


def test_a_report_that_is_not_active_is_not_drawn(folder, capsys):
    (folder / "sales.yml").write_text(REPORT + "active: false\n", "utf-8")
    board(folder, cells=[{"report": "sales"}])
    assert "the report is not active" in strict(folder, capsys)[1]


@pytest.mark.parametrize("values", [["North"], ["a"], []])
def test_what_one_chart_cannot_take_of_the_dashboard_is_a_warning(folder, capsys, values):
    (folder / "other.yml").write_text("id: other\ntitle: O\nsql: select 1 as a\nresult_columns: [{name: a}]\n", "utf-8")
    board(folder, cells=[{"report": "sales"}, {"report": "other"}], variables=[{"field": "region", "values": values}])
    code, text = strict(folder, capsys)
    assert code == 0 and text.count("warn") == 1 and "warn   dashboards/d.json: chart 2 (other): left out: filter on region: the report has no such filter" in text


def test_a_dashboard_without_a_mistake_is_said_to_be_read(folder, capsys):
    board(folder, cells=[{"report": "sales"}])
    assert strict(folder, capsys) == (0, "ok     sales\nok     dashboards/d.json\n")


def test_github_annotates_the_file(folder, capsys):
    board(folder, cells=[{"report": "nope"}])
    text = strict(folder, capsys, "--format", "github")[1]
    assert re.search(r"::error file=.*dashboards/d\.json,title=yamlboard error::dashboards/d\.json: chart 1 \(nope\)", text)


def test_the_keys_of_a_view_are_those_the_board_reads():
    """``settings.KEYS`` names what ``_restore_report`` reads: a key it learns to read goes there too."""
    code = Path(settings.__file__).read_text("utf-8")
    body = code[code.index("def _restore_report("):]
    read = set(re.findall(r'\bs\["(\w+)"\]|\bs\.get\("(\w+)"|"(\w+)" in s\b|_items\(s, "(\w+)"', body))
    flags = {"trim_empty", "sort_by_value", "split_first"}  # read in a loop
    assert {x for group in read for x in group if x} | flags == set(settings.KEYS)
