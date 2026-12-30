"""``yamlboard dbt``: reports drafted from a small made-up manifest, validated and run on a temporary DuckDB."""

from __future__ import annotations

import json

import duckdb
import pytest

from yamlboard import dbt
from yamlboard.cli import main
from yamlboard.schema import FieldType, default_measures, load_report


def model(name, columns, **node):
    return {"resource_type": "model", "name": name, "relation_name": f'"warehouse"."marts"."{name}"',
            "columns": {c: {"name": c, **info} for c, info in columns.items()}, **node}


def manifest(*models, adapter="duckdb"):
    return {"metadata": {"adapter_type": adapter},
            "nodes": {f"model.shop.{m['name']}": m for m in models} | {"test.shop.t": {"resource_type": "test"}}}


ORDERS = model("orders", {
    "order_id": {"data_type": "bigint"},
    "ordered_on": {"data_type": "date", "description": "Day of the order"},
    "country": {"data_type": "varchar(2)", "description": "Where <it> ships: ${not} {{ expanded }}"},
    "amount": {"data_type": "decimal(10,2)"},
    "Unit Price": {"data_type": "double", "quote": True},
    "order": {},
    "tags": {"data_type": "varchar[]"},
}, description="One row per order.\n\nRefunds: excluded.")


def written(tmp_path, data, *args):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return main(["dbt", str(path), str(tmp_path / "reports"), *args])


@pytest.mark.parametrize(("data_type", "expected"), [
    ("VARCHAR(20)", "string"), ("int64", "integer"), ("NUMBER(38,0)", "integer"), ("numeric(10, 2)", "number"),
    ("double precision", "number"), ("boolean", "boolean"), ("date", "date"), ("TIMESTAMP_NTZ(9)", "timestamp"),
    ("timestamp with time zone", "timestamp"), ("interval", "string"), ("ARRAY<INT64>", "string"),
    ("struct(a int)", "string"), (None, "string"),
])
def test_field_type(data_type, expected):
    assert dbt.field_type(data_type) is FieldType(expected)


def test_drafted_reports_validate_and_run(tmp_path, monkeypatch, capsys):
    con = duckdb.connect(str(tmp_path / "warehouse.duckdb"))
    con.execute('CREATE SCHEMA marts; CREATE TABLE marts.orders (order_id BIGINT, ordered_on DATE, country VARCHAR, '
                'amount DECIMAL(10,2), "Unit Price" DOUBLE, "order" VARCHAR, tags VARCHAR[])')
    con.execute("INSERT INTO marts.orders VALUES (1, DATE '2026-01-05', 'FR', 10, 2.5, 'a', ['x'])")
    con.close()
    monkeypatch.chdir(tmp_path)  # the run log
    assert written(tmp_path, manifest(ORDERS)) == 0
    assert "drafted as string: order" in capsys.readouterr().out
    reports = tmp_path / "reports"
    assert main(["validate", str(reports)]) == 0  # as is: no datasources.yml yet
    (reports / "datasources.yml").write_text(f'default: "duckdb:///{(tmp_path / "warehouse.duckdb").as_posix()}"\n')
    assert main(["check", str(reports)]) == 0

    report = load_report(reports / "orders.yml")
    fields = report.field_map
    assert fields["order_id"].measures == ("count_distinct",)
    assert fields["amount"].type is FieldType.NUMBER
    assert fields["amount"].measures == default_measures(FieldType.NUMBER)  # none listed: what its type offers
    assert not fields["tags"].filterable and not fields["tags"].groupable_rows
    assert fields["tags"].measures == ()  # nor counted: not every database can count an array distinct
    assert report.view.rows == ("ordered_on",) and report.view.measures[0].field == "amount"
    assert report.description == "One row per order."
    assert "Refunds: excluded." in report.readme
    assert "Where &lt;it&gt; ships: ${not} {{ expanded }}" in report.readme


def test_what_cannot_be_drafted():
    drafted = dbt.draft(manifest(
        model("eph", {"a": {}}, relation_name=None),
        model("bare", {}),
        model("nested", {"address": {"data_type": "struct"}, "address.city": {}, "a:b": {}}),
        model("access", {"a": {}}),
        model("channels", {"a": {}}),
    ))
    assert sorted(drafted.skipped) == ["model.shop.bare", "model.shop.eph"]
    assert [f["name"] for f in drafted.reports["nested"]["result_columns"]] == ["address"]
    assert "access-report" in drafted.reports  # access.yml is the folder's sign-in file
    assert "channels-report" in drafted.reports  # channels.yml says where alerts go


def test_same_name_in_two_packages_and_selection():
    data = manifest(model("users", {"a": {}}), model("other", {"a": {}}))
    data["nodes"]["model.crm.users"] = model("users", {"a": {}})
    assert set(dbt.draft(data).reports) == {"shop-users", "crm-users", "other"}
    assert set(dbt.draft(data, select=["model.crm.users"]).reports) == {"crm-users"}
    with pytest.raises(dbt.ManifestError, match="no such model: nope"):
        dbt.draft(data, select=["nope"])


def test_an_alert_on_a_drafted_report(tmp_path, monkeypatch, capsys):
    with duckdb.connect(str(tmp_path / "warehouse.duckdb")) as con:
        con.execute("CREATE SCHEMA marts; CREATE TABLE marts.sales (country VARCHAR, amount DECIMAL(10,2))")
        con.execute("INSERT INTO marts.sales VALUES ('FR', 10), ('DE', 1)")
    monkeypatch.chdir(tmp_path)  # the run log and the alert state
    sales = model("sales", {"country": {"data_type": "varchar"}, "amount": {"data_type": "decimal(10,2)"}})
    assert written(tmp_path, manifest(sales)) == 0
    reports = tmp_path / "reports"
    (reports / "datasources.yml").write_text(f'default: "duckdb:///{(tmp_path / "warehouse.duckdb").as_posix()}"\n')
    (reports / "channels.yml").write_text(
        'channels:\n  team: {type: slack, webhook: "https://hooks.slack.invalid/x"}\n')
    with (reports / "sales.yml").open("a", encoding="utf-8") as f:
        f.write("alerts:\n  - name: High sales\n    measure: {field: amount, aggregation: sum}\n"
                "    by: country\n    when: {above: 5}\n    notify: [team]\n")
    assert main(["validate", str(reports)]) == 0
    capsys.readouterr()
    assert main(["alert", str(reports), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "High sales" in out and "FR" in out and "DE" not in out


def test_redshift_is_not_drafted_as_postgresql():
    data = manifest(model("m", {"tag": {"data_type": "int"}, "orderDate": {"data_type": "date"}}), adapter="redshift")
    assert '  "tag",\n  orderDate\n' in dbt.draft(data).reports["m"]["sql"]  # `tag` is a word Redshift reserves


def test_adapter_without_median():
    data = manifest(model("m", {"x": {"data_type": "int"}}), adapter="bigquery")
    assert "measures" not in dbt.draft(data).reports["m"]["result_columns"][0]  # ``dialects.as_offered`` trims them


def test_clickhouse_quotes_with_backticks():
    data = manifest(model("m", {"Unit Price": {"data_type": "Float64", "quote": True}}, relation_name="`marts`.`m`"), adapter="clickhouse")
    assert dbt.draft(data).reports["m"]["sql"] == "SELECT\n  `Unit Price`\nFROM `marts`.`m`\n"


def test_existing_files_and_reports_are_kept(tmp_path, capsys):
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "orders.yml").write_text("edited by hand\n")
    assert written(tmp_path, manifest(ORDERS)) == 0
    assert (reports / "orders.yml").read_text() == "edited by hand\n"
    assert "kept" in capsys.readouterr().out


@pytest.mark.parametrize("content", ["{", "[]", '{"a": 1}'])
def test_not_a_manifest(tmp_path, content, capsys):
    path = tmp_path / "manifest.json"
    path.write_text(content)
    assert main(["dbt", str(path), str(tmp_path / "out")]) == 1
    assert "yamlboard:" in capsys.readouterr().err
