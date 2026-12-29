"""``yamlboard import``: Metabase's and Redash's saved SQL as report drafts, and nothing converted to something else.

The documents are written after the tools' own serializers and schemas, not taken from a running server.
"""

from __future__ import annotations

import json

import duckdb
import pytest
import yaml

from yamlboard import cli, import_cmd
from yamlboard.import_cmd import Unconvertible, Variable, convert_sql, select_names
from yamlboard.schema import FieldType, load_reports

TEXT = Variable(FieldType.STRING, "t", quoted=True)
NUMBER = Variable(FieldType.NUMBER, "n", quoted=None)
PLAIN = Variable(FieldType.STRING, "v")  # Metabase's: written without quotes
MANY = Variable(FieldType.STRING, "m", quoted=False, in_only=True)


@pytest.mark.parametrize(("sql", "variable", "converted"), [
    ("select a from t where a = '{{x}}'", TEXT, "select a from t where a = :x"),
    ("select a from t where a = '{{ x }}';", TEXT, "select a from t where a = :x"),
    ("select a from t where d > date '{{x}}'", TEXT, "select a from t where d >  cast(:x as date)"),
    ("select a from t where a = {{x}}::numeric", PLAIN, "select a from t where a = cast(:x as numeric)"),
    ("select a from t where a = {{x}} limit {{x}}", NUMBER, "select a from t where a = :x limit :x"),
    ("-- by {{y}}\nselect a from t where a in ({{x}})", MANY, "-- by {y}\nselect a from t where a in (:x)"),
    ("with b as (select '[[' as s) select a::text from b where a = {{x}}", PLAIN, None),
])
def test_a_variable_becomes_a_bound_parameter(sql, variable, converted):
    if converted is None:
        with pytest.raises(Unconvertible, match=r"\[\["):
            convert_sql(sql, {"x": variable})
    else:
        assert convert_sql(sql, {"x": variable})[0] == converted + "\n"


@pytest.mark.parametrize(("sql", "variable", "why"), [
    ("select a from t where 1=1 [[and a = {{x}}]]", PLAIN, "optional"),
    ("select a from t where a = {{x}}", TEXT, "without quotes"),
    ("select a from t where a like '%{{x}}%'", TEXT, "longer text"),
    ('select a from t where a = "{{x}}"', TEXT, "quoted text"),
    ("select a from t where a = '{{x}}'", PLAIN, "inside quotes"),
    ("select {{x}}_total from t", NUMBER, "glued"),
    ("select a from t_{{x}}", NUMBER, "glued"),
    ("select a from {{x}}", PLAIN, "FROM"),
    ("select a from t order by {{x}}", NUMBER, "'BY'"),
    ("select a from t group by 1, {{x}}", NUMBER, "','"),
    ("select a from t where d > now() - interval '{{x}}'", TEXT, "INTERVAL"),
    ("select a from t where a in ({{x}}, 'z')", MANY, "several values"),
    ("select a from t where a = {{x}}::double precision", PLAIN, "cast"),
    ("select a from t where a = {{y}}", PLAIN, "not declared"),
    ("select a from t {{#x}} where 1 {{/x}}", PLAIN, "not declared"),
    ("select a from t where a = :a and b = {{x}}", PLAIN, "read as a parameter"),
    ("delete from t where a = {{x}}", PLAIN, "not a SELECT"),
    ("select [{{x}}] from t", PLAIN, "glued"),
    ("select $${{x}}$$ from t", PLAIN, "glued"),
    ("select a from t; drop table t", PLAIN, "several statements"),
    ("select 'it\\'s' from t where a = {{x}}", PLAIN, "quotes"),
])
def test_what_a_bound_value_would_change_is_refused(sql, variable, why):
    with pytest.raises(Unconvertible, match=why):
        convert_sql(sql, {"x": variable})


def test_a_variable_never_takes_the_signed_in_readers_name():
    sql, names = convert_sql("select a from t where a = {{reader_email}} and b = {{a b}}",
                             {"reader_email": PLAIN, "a b": PLAIN})
    assert names == {"reader_email": "p_reader_email", "a b": "a_b"} and ":p_reader_email" in sql


@pytest.mark.parametrize(("sql", "names"), [
    ('select distinct t.a, "B c", sum(x) as total, extract(year from d) as y from t', ["a", "B c", "total", "y"]),
    ("with w as (select 1 as z) select z from w", ["z"]),
    ("select * from t", []),
    ("select count(*) from t", []),
    ("select count(*) n, sum(x) total from t", ["n", "total"]),
    ("select sum(x) over () from t", []),
    ("select a b from t", []),
    ("select 1 from t", []),
])
def test_column_names_are_read_from_the_select_list_or_not_at_all(sql, names):
    assert select_names(sql) == names


def card(number, name, sql, tags=None, **more):
    return {"id": number, "name": name, **more, "dataset_query": {
        "type": "native", "database": 2, "native": {"query": sql, "template-tags": tags or {}}}}


def tag(name, kind, **more):
    return {"name": name, "display-name": name.title(), "type": kind, **more}


CARDS = [
    card(1, "Sales by day",
         'SELECT "day", sum(total) AS total FROM orders WHERE "day" >= {{since}} AND product = {{product}} '
         'GROUP BY "day" ORDER BY "day" LIMIT {{n}}',
         {"since": tag("since", "date", default="2026-12-05"), "product": tag("product", "text", default="Book"),
          "n": tag("n", "number", default="50")},
         result_metadata=[{"name": "day", "base_type": "type/Date"}, {"name": "total", "base_type": "type/BigInteger"}]),
    {"id": 2, "name": "New format", "dataset_query": {"lib/type": "mbql/query", "database": 2, "stages": [
        {"lib/type": "mbql.stage/native", "native": "SELECT * FROM orders WHERE paid = {{paid}};",
         "template-tags": [tag("paid", "boolean", default=True)]}]}},
    {"id": 3, "name": "Built", "dataset_query": {"type": "query", "query": {"source-table": 1}}},
    card(4, "Optional", "SELECT id FROM orders WHERE 1=1 [[AND product = {{p}}]]", {"p": tag("p", "text")}),
    card(5, "Filtered", "SELECT id FROM orders WHERE {{p}}", {"p": tag("p", "dimension")}),
    card(6, "Old", "SELECT id FROM orders", archived=True),
]

QUERIES = {"count": 3, "page": 1, "page_size": 25, "results": [
    {"id": 7, "name": "By product", "data_source_id": 1, "query":
        "select product, count(*) as n, sum(total) total from orders\n"
        "where product = '{{ product }}' and \"day\" between '{{ period.start }}' and '{{ period.end }}' "
        "and total > {{min}}\ngroup by 1",
     "options": {"parameters": [
         {"name": "product", "title": "Product", "type": "enum", "enumOptions": "Book\nDesk", "value": "Book"},
         {"name": "period", "type": "date-range", "value": {"start": "2026-12-01", "end": "2026-12-10"}},
         {"name": "min", "type": "number", "value": 5}]}},
    {"id": 8, "name": "Many", "data_source_id": 1,
     "query": "select id from orders where product in ({{p}}) and \"day\" > '{{d}}'",
     "options": {"parameters": [
         {"name": "p", "type": "enum", "value": ["Book", "Desk"],
          "multiValuesOptions": {"prefix": "'", "suffix": "'", "separator": ","}},
         {"name": "d", "type": "date", "value": "d_last_week"}]}},
    {"id": 9, "name": "Raw", "query": "select {{col}} from orders",
     "options": {"parameters": [{"name": "col", "type": "text", "value": "id"}]}},
]}


@pytest.fixture
def shop(tmp_path):
    database = tmp_path / "shop.duckdb"
    with duckdb.connect(str(database)) as db:
        db.execute("create table orders as select i as id, date '2026-12-01' + cast(i % 20 as int) as \"day\", "
                   "case i % 2 when 0 then 'Book' else 'Desk' end as product, (i * 7) % 90 as total, "
                   "i % 2 = 0 as paid from range(100) t(i)")
    out = tmp_path / "reports"
    out.mkdir()
    (out / "datasources.yml").write_text(f"default: {json.dumps('duckdb:///' + database.as_posix())}\n", "utf-8")
    (tmp_path / "cards.json").write_text(json.dumps(CARDS), "utf-8")
    (tmp_path / "queries.json").write_text(json.dumps(QUERIES), "utf-8")
    return tmp_path


def test_metabase_questions_run_and_the_others_are_listed_with_their_reason(shop, capsys):
    out = shop / "reports"
    assert cli.main(["import", "metabase", str(shop / "cards.json"), "--out", str(out), "--run"]) == 0
    said = capsys.readouterr().out
    reports, errors = load_reports(out)
    assert set(reports) == {"sales-by-day", "new-format"} and not errors
    for why in ("3 (Built): made in the query builder", "(Optional): has an optional [[ ]] clause",
                "(Filtered): {{p}} is a field filter", "6 (Old): archived", "2 drafted, 4 not converted"):
        assert why in said
    sales = reports["sales-by-day"]
    assert [(p.name, p.type.value) for p in sales.parameters] == [("since", "date"), ("product", "string"),
                                                                  ("n", "integer")]
    assert [f.type.value for f in sales.fields] == ["date", "integer"]
    paid = reports["new-format"]  # no result_metadata: typed by running it
    assert {f.name: f.type.value for f in paid.fields}["day"] == "date"
    assert cli.main(["check", str(out)]) == 0, capsys.readouterr().err


def test_redash_queries_run_and_what_they_lost_is_said(shop, capsys):
    out = shop / "reports"
    assert cli.main(["import", "redash", str(shop / "queries.json"), "--out", str(out), "--run"]) == 0
    said = capsys.readouterr().out
    reports = load_reports(out)[0]
    assert set(reports) == {"by-product", "many"}
    assert "query 9 (Raw): {{col}} is put in the SQL as it is" in said
    for note in ("had a list of choices", "takes one now", "'d_last_week' is not kept", "no default",
                 "period.start is named period_start"):
        assert note in said
    by = reports["by-product"]
    assert [(r.start, r.end) for r in by.ranges] == [("period_start", "period_end")]
    assert cli.main(["check", str(out / "by-product.yml")]) == 0, capsys.readouterr().err
    assert cli.main(["check", str(out / "many.yml"), "-p", "p=Book", "-p", "d=2026-12-02"]) == 0


def test_a_file_already_there_is_kept(shop, capsys):
    out = shop / "reports"
    (out / "many.yml").write_text("mine", "utf-8")
    assert cli.main(["import", "redash", str(shop / "queries.json"), "--out", str(out)]) == 0
    assert (out / "many.yml").read_text("utf-8") == "mine" and "kept   " in capsys.readouterr().out


def test_without_a_database_the_select_list_names_the_columns_and_a_saved_result_types_them(shop):
    documents = [QUERIES]
    drafted = import_cmd.draft("redash", documents)
    assert [f["type"] for f in drafted.reports["by-product"]["result_columns"]] == ["string"] * 3
    query = dict(QUERIES["results"][0], latest_query_data_id=42)
    result = {"query_result": {"id": 42, "data": {"columns": [{"name": "total", "type": "integer"}]}}}
    drafted = import_cmd.draft("redash", [query, result], databases={"1": "warehouse"})
    assert drafted.reports["by-product"]["datasource"] == "warehouse"
    assert drafted.reports["by-product"]["result_columns"][0]["type"] == "integer"


def test_a_serialization_folder_and_two_questions_of_one_name(tmp_path):
    folder = tmp_path / "export" / "collections" / "main"
    folder.mkdir(parents=True)
    for number, database in (("aaa", "Shop"), ("bbb", "Stock")):
        one = {"name": "Count", "entity_id": number, "dataset_query": {"database": database, "stages": [
            {"lib/type": "mbql.stage/native", "native": "select 1 as n"}]}}
        (folder / f"{number}.yaml").write_text(yaml.safe_dump(one), "utf-8")
    (folder / "collection.yaml").write_text("name: c\n", "utf-8")
    drafted = import_cmd.draft("metabase", import_cmd.read([str(tmp_path / "export")]))
    assert set(drafted.reports) == {"count-aaa", "count-bbb"}
    assert "--database Shop=NAME" in " ".join(drafted.notes["count-aaa"])


@pytest.mark.parametrize("text", ["{", "[]", '{"hello": 1}'])
def test_a_file_without_queries_says_so(text, tmp_path, capsys):
    (tmp_path / "x.json").write_text(text, "utf-8")
    assert cli.main(["import", "redash", str(tmp_path / "x.json"), "--out", str(tmp_path / "o")]) == 1
    assert "yamlboard: " in capsys.readouterr().err


def test_a_query_of_another_shape_is_listed_and_the_others_are_read():
    documents = [[{"id": 1, "name": "odd", "query": "select 1 as n", "options": {"parameters": ["x"]}},
                  {"id": 2, "name": "good", "query": "select 1 as n"}]]
    drafted = import_cmd.draft("redash", documents)
    assert set(drafted.reports) == {"good"} and "shape" in drafted.skipped["1 (odd)"]
