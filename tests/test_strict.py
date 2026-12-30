"""``yamlboard validate --strict``: the keys a report does not know, and what its dashboards would leave out."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from yamlboard import cli, init_cmd, settings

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
def test_every_example_passes(example, capsys):
    code, said = strict(example, capsys)
    assert code == 0, said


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


def test_a_report_that_is_not_active_is_not_drawn(folder, capsys):
    (folder / "sales.yml").write_text(REPORT + "active: false\n", "utf-8")
    board(folder, cells=[{"report": "sales"}])
    assert "the report is not active" in strict(folder, capsys)[1]


def test_what_one_chart_cannot_take_of_the_dashboard_is_a_warning(folder, capsys):
    (folder / "other.yml").write_text("id: other\ntitle: O\nsql: select 1 as a\nresult_columns: [{name: a}]\n", "utf-8")
    board(folder, cells=[{"report": "sales"}, {"report": "other"}], variables=[{"field": "region", "values": ["North"]}])
    code, text = strict(folder, capsys)
    assert code == 0 and "warn   dashboards/d.json: chart 2 (other): left out: filter on region" in text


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
