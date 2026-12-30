"""``yamlboard import``: Metabase's and Redash's saved SQL as report drafts, and nothing converted to something else.

The documents are written after the tools' own serializers and schemas, not taken from a running server.
"""

from __future__ import annotations

import json
import os
from datetime import date

import duckdb
import pytest
import yaml
from sqlalchemy import text

from yamlboard import cli, dashboards, discover, import_cmd
from yamlboard import engine as engines
from yamlboard import query as q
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
    ("select $${{x}}$$ from t", PLAIN, r"\$\$"),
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
    assert not by.ranges and "period: opens on its saved dates, 2026-12-01 to 2026-12-10" in said
    assert "add `ranges: [{start: period_start, end: period_end}]`" in said
    for name, values in (("by-product", ()), ("many", ("-p", "p=Book", "-p", "d=2026-12-02"))):
        alone = shop / name  # a folder of its own: its parameters are its own
        alone.mkdir()
        for file in ("datasources.yml", f"{name}.yml"):
            (alone / file).write_text((out / file).read_text("utf-8"), "utf-8")
        assert cli.main(["check", str(alone), *values]) == 0, capsys.readouterr().err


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
    assert set(drafted.reports) == {"good"} and "shape" in dict(drafted.skipped)["1 (odd)"]


# --- what the review found ---------------------------------------------------

def number(value, **more):
    return {"name": "n", "type": "number", "value": value, **more}


def redash(name, sql, *parameters, **more):
    return {"id": name, "name": name, "query": sql, "options": {"parameters": list(parameters)}, **more}


def only(*queries, **options):
    drafted = import_cmd.draft("redash", [list(queries)], **options)
    assert not drafted.skipped, drafted.skipped
    return drafted


@pytest.mark.parametrize("kind", ["sqlite", "duckdb", "postgresql"])
def test_a_number_gives_what_it_gave_in_the_original(kind, tmp_path, request):
    if kind == "postgresql":
        url = os.environ.get("YAMLBOARD_TEST_PG_URL") or pytest.skip("no PostgreSQL")
    else:
        url = f"{kind}:///{(tmp_path / 'x.db').as_posix()}"
    engine = engines.engine_for(url)
    table = f"yb_import_{os.getpid()}"
    with engine.begin() as db:
        db.execute(text(f"create table {table}(id bigint, zip varchar(9), total integer)"))
        db.execute(text(f"insert into {table} values (9007199254740993, '7', 7), (9007199254740992, '07', 9)"))
    try:
        for sql, value, original in (
                ("select total / {{n}} as a from T order by a", 2, "select total / 2 as a from T order by a"),
                ("select id as a from T where id = {{n}}", 9007199254740993,
                 "select id as a from T where id = 9007199254740993"),
                ("select zip as a from T where zip = '{{n}}'", 7, "select zip as a from T where zip = '7'")):
            report = only(redash("q", sql.replace("T", table), number(value)),
                          run=lambda *a: [("a", FieldType.STRING)]).reports["q"]
            values = {p["name"]: q.coerce(FieldType(p["type"]), p.get("default")) for p in report["parameters"]}
            got = discover.preview(engine, report["sql"], values).values.tolist()
            assert got == discover.preview(engine, original.replace("T", table)).values.tolist(), sql
    finally:
        with engine.begin() as db:
            db.execute(text(f"drop table {table}"))


@pytest.mark.parametrize(("value", "kind", "note"), [
    (2, "integer", "decimals are now refused"), ("50", "integer", "decimals are now refused"),
    (2.0, "number", "loses digits"), (2.5, "number", "loses digits"), (None, "number", "loses digits"),
])
def test_a_number_is_an_integer_only_when_its_default_is_whole(value, kind, note):
    drafted = only(redash("q", "select a from t where a = {{n}}", number(value)))
    assert drafted.reports["q"]["parameters"][0]["type"] == kind and note in " ".join(drafted.notes["q"])


@pytest.mark.parametrize("value", [2.7, "inf"])
def test_a_limit_drops_a_default_that_is_not_whole(value):
    drafted = only(redash("q", "select a from t limit {{n}}", number(value)))
    parameter = drafted.reports["q"]["parameters"][0]
    assert parameter["type"] == "integer" and "default" not in parameter


def test_only_a_redash_range_becomes_a_period():
    pair = redash("pair", "select a from t where a between {{p_start}} and {{p_end}}",
                  {"name": "p_start", "type": "number", "value": 1}, {"name": "p_end", "type": "number", "value": 9})
    period = redash("period", "select a from t where d between '{{p.start}}' and '{{p.end}}'",
                    {"name": "p", "type": "date-range", "value": None})
    reports = only(pair, period).reports
    assert "ranges" not in reports["pair"]
    assert reports["period"]["ranges"] == [{"start": "p_start", "end": "p_end"}]


def test_saved_dates_are_those_the_report_opens_on(shop, capsys):
    """On the board, in a dashboard and in an export without -p: not the last 7 days."""
    query = redash("days", "select \"day\", id from orders where \"day\" between '{{p.start}}' and '{{p.end}}'",
                   {"name": "p", "type": "date-range", "value": {"start": "2026-12-03", "end": "2026-12-04"}})
    (shop / "q.json").write_text(json.dumps([query]), "utf-8")
    out = shop / "reports"
    assert cli.main(["import", "redash", str(shop / "q.json"), "--out", str(out), "--run"]) == 0
    assert cli.main(["export", "days", "--reports", str(out), "--view", "detail", "--format", "csv", "-o", str(shop / "o.csv"),
                     "--log-dir", str(shop / "logs")]) == 0
    lines = (shop / "o.csv").read_text("utf-8").splitlines()[1:]
    assert len(lines) == 10 and {line[:10] for line in lines} == {"2026-12-03", "2026-12-04"}
    report = load_reports(out)[0]["days"]
    plan = dashboards.plan(dashboards.Cell("days"), report)
    assert plan.raw_params == {"p_start": date(2026, 12, 3), "p_end": date(2026, 12, 4)}


def test_a_range_with_hours_and_one_that_ends_before_it_starts_are_said():
    def notes(kind, start, end):
        drafted = only(redash("q", "select a from t where d between '{{p.start}}' and '{{p.end}}'",
                              {"name": "p", "type": kind, "value": {"start": start, "end": end}}))
        return "ranges" in drafted.reports["q"], " ".join(drafted.notes["q"])

    ranges, said = notes("datetime-range", "2026-12-01", "2026-12-10")  # hours, saved as plain days
    assert ranges and "p: opens on a period ending now, not on its saved times" in said
    ranges, said = notes("date-range", "2026-12-10", "2026-12-01")
    assert not ranges and "its saved end, 2026-12-01, is before its start, 2026-12-10" in said


@pytest.mark.parametrize("kind, value, ranges, said", [
    ("date-range", {"start": "2026-12-01", "end": "2026-12-10"}, False, "opens on its saved dates"),
    ("date-range", "d_last_month", True, "no default"), ("date-range", {"start": "2026-12-01"}, True, "no default"),
    ("datetime-range", {"start": "2026-12-01 08:00", "end": "2026-12-10 18:30"}, True, "is not kept")])
def test_a_range_without_two_saved_days_stays_a_period(kind, value, ranges, said):
    drafted = only(redash("q", "select a from t where d between '{{p.start}}' and '{{p.end}}'", {"name": "p", "type": kind, "value": value}))
    assert ("ranges" in drafted.reports["q"]) is ranges
    assert said in " ".join(drafted.notes["q"]), drafted.notes


GOOD = {"id": 99, "name": "good", "query": "select 1 as n"}


@pytest.mark.parametrize("odd", [
    {"query_result": {"data": {"columns": []}}},
    {"query_result": {"id": 3, "data": [1]}},
    {"query_result": {"id": [1], "data": {"columns": []}}},
    {"id": 1, "name": "x", "query": "select 1 as n", "latest_query_data_id": [1]},
    {"id": 1, "name": "x", "query": "select 1 as n", "options": []},
    {"id": 1, "name": "x", "query": "select 1 as n", "options": {"parameters": 5}},
])
def test_one_odd_item_leaves_the_others(odd):
    assert "good" in import_cmd.draft("redash", [[odd, GOOD]]).reports


def test_a_long_title_and_a_name_that_cannot_be_written_leave_the_others(tmp_path, capsys):
    (tmp_path / "x.json").write_text(json.dumps([
        redash("x" * 300, "select 1 as n"), redash("bad", "select '\ud800' as a"), GOOD]), "utf-8")
    assert cli.main(["import", "redash", str(tmp_path / "x.json"), "--out", str(tmp_path / "out")]) == 0
    said = capsys.readouterr().out
    assert {p.name for p in (tmp_path / "out").iterdir()} == {"x" * 80 + ".yml", "good.yml"}
    assert "surrogate" in said and "2 drafted, 1 not converted" in said


def test_a_file_that_cannot_be_written_leaves_the_others_and_the_listing(tmp_path, monkeypatch, capsys):
    (tmp_path / "x.json").write_text(json.dumps([redash("first", "select 1 as n"), GOOD, redash("no", "delete")]),
                                     "utf-8")

    def full(path, *args, **kwargs):
        if path.name == "first.yml":
            raise OSError(28, "No space left on device")
        return open(path, *args, **kwargs)

    monkeypatch.setattr(import_cmd, "open", full, raising=False)
    assert cli.main(["import", "redash", str(tmp_path / "x.json"), "--out", str(tmp_path / "out")]) == 1
    said = capsys.readouterr()
    assert "failed " in said.err and "No space left" in said.err and (tmp_path / "out" / "good.yml").is_file() and "Not converted (1)" in said.out


def test_a_driver_error_without_a_message_is_named():
    def run(*args):
        raise TimeoutError

    assert "TimeoutError" in " ".join(only(GOOD, run=run).notes["good"])


@pytest.mark.parametrize(("name", "content"), [
    ("x.txt", '{"results": [{"api_key": "SECRET123", "query": "select 1" "x": 2}]}'),
    ("x.yaml", '{"api_key": "SECRET123" "x": 2}'),
    ("y.yaml", 'api_key: SECRET123\n\tquery: x\n'),
    ("z.yaml", 'query: x\napi_key: *SECRET123\n'),
    ("w.yml", 'api_key: !!python/name:SECRET123 x\n'),
])
def test_an_unreadable_file_never_quotes_its_text(name, content, tmp_path, capsys):
    (tmp_path / name).write_text(content, "utf-8")
    assert cli.main(["import", "redash", str(tmp_path / name), "--out", str(tmp_path / "out")]) == 1
    said = "".join(capsys.readouterr())
    assert "SECRET123" not in said and name in said


def test_json_is_read_whatever_the_file_is_called(tmp_path):
    (tmp_path / "queries.txt").write_text(json.dumps([GOOD]), "utf-8")
    assert import_cmd.read([str(tmp_path / "queries.txt")]) == [[GOOD]]


def test_a_run_that_reads_no_row_says_its_columns_are_text(shop):
    run = import_cmd.database_runner(shop / "reports")
    drafted = only(redash("none", "select id, \"day\" from orders where product = '{{x}}'",
                          {"name": "x", "type": "text", "value": "nothing"}), run=run)
    assert [f["type"] for f in drafted.reports["none"]["result_columns"]] == ["string", "string"]
    assert "no value in the rows read" in " ".join(drafted.notes["none"])


def test_an_unknown_metabase_variable_is_refused():
    drafted = import_cmd.draft("metabase", [[card(1, "q", "select 1 as n from t where a = {{x}}",
                                                  {"x": tag("x", "brand-new")})]])
    assert not drafted.reports and "unknown type 'brand-new'" in drafted.skipped[0][1]


def test_two_of_one_name_are_counted_twice_and_names_are_escaped(tmp_path, capsys):
    hostile = "a\x1b[31m\nwrote /etc"
    documents = [{"name": hostile, "query": "delete"}, {"name": hostile, "query": "delete"}, GOOD]
    (tmp_path / "x.json").write_text(json.dumps(documents), "utf-8")
    assert cli.main(["import", "redash", str(tmp_path / "x.json"), "--out", str(tmp_path / "out")]) == 0
    said = capsys.readouterr().out
    assert "2 not converted" in said and "\x1b" not in said and "\nwrote /etc" not in said
    assert said.count("a\\x1b[31m\\nwrote /etc") == 2


@pytest.mark.parametrize(("sql", "variable", "why"), [
    ("select $$ {{x}} $$ as a", PLAIN, r"\$\$"),
    ("select $q$ it's '{{x}}' $q$ as a", TEXT, r"\$\$"),
    ("select a from t /* a /* b */ {{x}} */", PLAIN, "comment inside"),
    ("select to_date('{{x}}', 'YYYY-MM-DD') as d", Variable(FieldType.DATE, "d", quoted=True), "takes text"),
    ("select a from u, {{x}}", PLAIN, "','"),
    ("select a from t order by a {{x}}", PLAIN, "stands for SQL"),
    ("select a from t where a {{x}} 5", PLAIN, "stands for SQL"),
    ("select a from t where time '{{x}}' < b", TEXT, "stands for SQL"),
    ("select a from t where a = 1 collate {{x}}", PLAIN, "stands for SQL"),
    ("select {{x}}(a) as z from t", PLAIN, "stands for SQL"),
    ("select a from t left join lateral {{x}} on 1=1", PLAIN, "stands for SQL"),
    ("select a::{{x}} from t", PLAIN, "'::'"),
    ("select {'a':{{x}}} as a from t", PLAIN, "':'"),
])
def test_a_variable_where_no_value_can_be_is_refused(sql, variable, why):
    with pytest.raises(Unconvertible, match=why):
        convert_sql(sql, {"x": variable})


@pytest.mark.parametrize("sql", [
    "select a from t where a in (1, {{x}}) order by coalesce(a, {{x}})",
    "select case when a > 1 then {{x}} else {{x}} end as v from t where (b, c) = (1, {{x}})",
    "select sum(a) over (partition by b) + {{x}} as v from t where d between {{x}} and {{x}} or a not like {{x}}",
])
def test_the_places_of_a_value_are_still_converted(sql):
    assert "{{" not in convert_sql(sql, {"x": NUMBER})[0]


def test_a_yaml_value_that_yaml_cannot_build_is_an_error_not_a_traceback(tmp_path):
    from yamlboard.import_cmd import ImportFileError, _document
    with pytest.raises(ImportFileError, match=r"not JSON or YAML: a value does not fit its type"):
        _document(tmp_path / "cards.yaml", "a: !!timestamp abc\n")
