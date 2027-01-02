"""The lists people choose a value from (``choices``): what a report may say, and the SQL that searches them."""

import json
import re

import duckdb
import pytest
import yaml

from tests.conftest import db_url
from yamlboard import choices, propose
from yamlboard import query as q
from yamlboard.cli import main
from yamlboard.dialects import DIALECTS, for_name
from yamlboard.engine import columns_for, dialect_of, engine_for, run
from yamlboard.schema import ReportError, parse_report

LIST = {"sql": "select * from point", "value": "id", "label": "description", "show": ["unit"],
        "search": {"description": "anywhere", "id": "start"}, "narrowed_by": {"area": "area"}}
ROWS = [("S1/A_1", "Main pump 50%", "bar", "north"), ("S1/A-1", "main PUMP 500", "bar", "north"), ("S1/B1", "Valve \\ left", "C", "south"),
        ("s2/C1", "Pumpe Kühlung", None, "south"), ("S2/D1", None, "C", "north"), ("S2/E1", "it's a pump", "C", "south"), ("X[1]", "a_b", "C", "north")]


def report(over=None, field=None, **more):
    """A report with a parameter's list, ``over`` its keys (None: taken out), and a field's."""
    c = {k: v for k, v in {**LIST, **(over or {})}.items() if v is not None}
    doc = {"id": "r", "title": "R", "datasource": "shop", "sql": "select * from measure where point = :point and area = coalesce(:area, area)",
           "parameters": [{"name": "area"}, {"name": "point", "required": True, "default": "S1/B1", "choices": c}],
           "result_columns": [{"name": "point", "filterable": True}, {"name": "area", "filterable": True},
                              {"name": "customer", "filterable": True, **({"choices": field} if field is not None else {})}, {"name": "at", "type": "timestamp"}]}
    return yaml.safe_dump({**doc, **more})


def read(*args, **more):
    return parse_report(report(*args, **more))


# --- what a report may say ----------------------------------------------------------------------------------------------

def test_a_report_with_lists_loads():
    r = read(field={})
    point, customer = r.searched
    assert (point.choices.shown, point.choices.min_length, point.choices.limit) == (("id", "description", "unit"), 3, 50)
    assert choices.datasource(r, point) == "shop" and choices.datasource(r, customer) is None
    assert parse_report(report()).field_map["customer"].choices is None


@pytest.mark.parametrize("over, said", [
    ({"search": {"secret": "anywhere"}}, "choices.search: 'secret' is searched but not shown: a reader could guess what it holds"),
    ({"search": None}, "say which columns are searched"),
    ({"value": None}, "say which column of its `sql` is the `value`"),
    ({"sql": None}, "a parameter's list needs a `sql` of its own"),
    ({"narrowed_by": {"area": "nowhere"}}, "'nowhere' is not another parameter"),
    ({"narrowed_by": {"area": "point"}}, "'point' is not another parameter"),
    ({"narrowed_by": {"id": "area"}}, "'id' is the value to choose"),
    ({"sql": "select * from point where area = :area"}, "it binds :area, and takes only the signed-in reader's values"),
    ({"sql": "select * from point where site in (:reader_sites)"}, "it uses :reader_sites, and the report does not"),
    ({"limit": 0}, "choices.limit"), ({"min_length": "3"}, "choices.min_length"), ({"colour": "red"}, "colour"), ({"search": {"id": "end"}}, "choices.search.id")])
def test_what_a_parameter_s_list_may_not_say(over, said):
    with pytest.raises(ReportError, match=re.escape(said)):
        read(over)


@pytest.mark.parametrize("field, said", [
    ({"search": {"area": "anywhere"}}, "'area' is not 'customer': without a `sql`, only the field itself"),
    ({"label": "x"}, "choices.label: only with a `sql`"), ({"datasource": "x"}, "choices.datasource: only with a `sql`"),
    ({"sql": "select 1 as id, 'a' as t", "value": "id", "search": {"id": "start"}, "narrowed_by": {"t": "at"}}, "'at' is not another filterable field")])
def test_what_a_field_s_list_may_not_say(field, said):
    with pytest.raises(ReportError, match=re.escape(said)):
        read(field=field)


def test_a_date_a_range_and_a_field_that_is_not_filterable_have_none():
    columns = [{"name": "point"}, {"name": "at", "type": "timestamp", "filterable": True, "choices": {"limit": 9}}, {"name": "x", "choices": {"limit": 9}}]
    with pytest.raises(ReportError) as e:
        read({"narrowed_by": None}, result_columns=columns)
    assert "field 'at': choices: not for a timestamp" in str(e.value) and "field 'x': choices: the field is not `filterable`" in str(e.value)
    with pytest.raises(ReportError, match="the end of a range"):
        read({"narrowed_by": None}, ranges=[{"start": "area", "end": "point"}])


RIGHTS = "select * from measure where point = :point and area = coalesce(:area, area) and site in (:reader_sites)"


def test_the_list_has_the_rights_of_the_rows():
    with pytest.raises(ReportError, match="by :reader_sites, and this list does not: it would show what they may not see"):
        read(sql=RIGHTS)
    assert read({"sql": "select * from point where site in (:reader_sites)"}, sql=RIGHTS)
    with pytest.raises(ReportError, match=r"used only as IN \(:reader_sites\)"):
        read({"sql": "select * from point where site = :reader_sites"}, sql=RIGHTS)
    joined = {"datasource": None, "sources": {"m": {"datasource": "shop", "sql": RIGHTS}, "n": {"datasource": "shop", "sql": "select 1 as a"}}}
    doc = yaml.safe_load(report(sql="select * from m", **joined))
    del doc["datasource"]
    with pytest.raises(ReportError) as e:
        parse_report(yaml.safe_dump(doc))
    assert "by :reader_sites" in str(e.value) and "name the `datasource` of this `sql`" in str(e.value)


def test_its_snippets_and_the_line_of_a_mistake():
    r = read({"sql": "{{ snippet('points', of='point') }}"}, snippets={"points": "select * from {{ of }}"})
    assert r.searched[0].choices.sql.strip() == "select * from point"
    text = report({"sql": "select *\nfrom {{ snippet('gone') }}"})
    with pytest.raises(ReportError) as e:
        parse_report(text)
    assert "gone" in str(e.value) and e.value.args[0].path == ("parameters", 1, "choices", "sql")


# --- the search ---------------------------------------------------------------------------------------------------------

@pytest.fixture(params=["duckdb", "sqlite", *(pytest.param(n, marks=pytest.mark.db(n)) for n in ("postgres", "mariadb"))])
def engine(request, tmp_path):
    name = request.param
    url = f"{name}:///{tmp_path / 'w.db'}" if name in ("duckdb", "sqlite") else db_url(name)
    db = engine_for(url)
    from sqlalchemy import text
    with db.begin() as con:
        con.execute(text("drop table if exists point"))
        con.execute(text("create table point (id varchar(40), description varchar(80), unit varchar(10), area varchar(20))"))
        for row in ROWS:
            con.execute(text("insert into point values (:a, :b, :c, :d)"), dict(zip("abcd", row, strict=True)))
    yield db
    with db.begin() as con:
        con.execute(text("drop table point"))


def found(engine, typed, over=None, params=None):
    r = read({"min_length": 0, **(over or {})})
    item, d = r.searched[0], dialect_of(engine)
    columns = columns_for(engine, choices.listing(r, item), {})
    return run(engine, choices.search(r, item, d, typed, params or {}, columns_map=columns))


@pytest.mark.parametrize("typed, ids", [
    ("pump", {"S1/A_1", "S1/A-1", "s2/C1", "S2/E1"}), ("PUMP", {"S1/A_1", "S1/A-1", "s2/C1", "S2/E1"}), ("50%", {"S1/A_1"}), ("50", {"S1/A_1", "S1/A-1"}),
    ("a_b", {"X[1]"}), ("s1/a_", {"S1/A_1"}), ("\\", {"S1/B1"}), ("it's", {"S2/E1"}), ("A-1", set()), ("S2", {"s2/C1", "S2/D1", "S2/E1"}),
    ("x[1", {"X[1]"}), ("' or 1=1 --", set()), ("Kühl", {"s2/C1"}), ("zzz", set())])
def test_what_is_typed_is_found_as_it_is(engine, typed, ids):
    assert set(found(engine, typed)["id"]) == ids


def test_the_columns_the_limit_and_what_narrows(engine):
    everything = found(engine, "")
    assert list(everything) == ["id", "description", "unit"] and len(everything) == len(ROWS), "not the column that narrows"
    assert len(found(engine, "", {"limit": 2})) == 3, "one more: there are others"
    assert set(found(engine, "pump", params={"area": "south"})["id"]) == {"s2/C1", "S2/E1"}
    assert len(found(engine, "pump", params={"area": None})) == 4, "nothing chosen narrows nothing"


def test_the_label_of_what_is_chosen(engine):
    r = read()
    item = r.searched[0]
    got = run(engine, choices.by_value(r, item, dialect_of(engine), ["S1/B1", "gone", "S2/D1"], columns_map=columns_for(engine, choices.listing(r, item), {})))
    assert dict(zip(got["id"], got["description"].fillna("none"), strict=True)) == {"S1/B1": "Valve \\ left", "S2/D1": "none"}


def test_a_field_s_own_values_with_the_other_filters():
    r = parse_report(yaml.safe_dump({"id": "r", "title": "R", "datasource": "shop", "sql": "select * from (values ('Ana', 'n'), ('Anatole', 's'), ('Bo', 'n')) t(customer, area)",
                                     "result_columns": [{"name": "customer", "filterable": True, "choices": {"search": {"customer": "start"}, "min_length": 2}},
                                                        {"name": "area", "filterable": True}]}))
    db = engine_for("duckdb:///:memory:")
    item = r.searched[0]

    def names(typed, *filters):
        return run(db, choices.search(r, item, dialect_of(db), typed, filters=filters))["customer"].tolist()

    assert names("an") == ["Ana", "Anatole"] and names("na") == []
    assert names("an", q.Filter("area", "in", ("s",)), q.Filter("customer", "in", ("Bo",))) == ["Anatole"], "its own filter hides nothing"
    with pytest.raises(q.NotAllowed, match="a search starts at 2 characters"):
        names("a")
    with pytest.raises(q.NotAllowed, match="200 characters at most"):
        names("a" * 201)


def test_another_field_s_filters_narrow_a_list():
    r = read(field={"sql": "select * from customer", "value": "name", "search": {"name": "anywhere"}, "narrowed_by": {"region": "area"}, "min_length": 0})
    stmt = choices.search(r, r.searched[1], for_name("duckdb"), "", filters=[q.Filter("area", "in", ("north",)), q.Filter("point", "in", ("x",))])
    assert "region IN (:yb_0)" in stmt.sql and stmt.binds == {"yb_0": "north"}


def test_the_reader_s_values_are_bound_and_needed():
    r = read({"sql": "select * from point where site in (:reader_sites)"}, sql=RIGHTS)
    item, d = r.searched[0], for_name("duckdb")
    for stmt in (choices.search(r, item, d, "pump", reader={"sites": ["a", "b"], "other": ["z"]}), choices.by_value(r, item, d, ["x"], {"sites": ["a", "b"]}),
                 choices.probe(r, item, d, {"sites": ["a", "b"]})):
        assert "site in (:yb_r_sites_0, :yb_r_sites_1)" in stmt.sql and stmt.binds["yb_r_sites_1"] == "b" and "z" not in stmt.binds.values()
    assert "site in (NULL)" in choices.search(r, item, d, "pump", reader={"sites": ()}).sql
    for asked in (None, {"other": ["z"]}):
        with pytest.raises(q.NotAllowed, match="their own rows"):
            choices.search(r, item, d, "pump", reader=asked)


@pytest.mark.parametrize("name", sorted({d.name for d in DIALECTS.values()}))
def test_nothing_typed_is_in_the_sql(name):
    r = read()
    stmt = choices.search(r, r.searched[0], for_name(name), "zq%_'x", {"area": "zqarea"})
    assert "zq" not in stmt.sql and "ORDER BY id" not in stmt.sql
    typed = [v for v in stmt.binds.values() if "'x" in str(v)]
    assert typed == [r"%zq\%\_'x%", r"zq\%\_'x%"]


@pytest.mark.db("postgres")
def test_postgresql_s_index_on_the_start_serves():
    from sqlalchemy import text
    db, r = engine_for(db_url("postgres")), read({"min_length": 0, "narrowed_by": None, "search": {"id": "start"}})
    with db.begin() as con:
        for s in ("drop table if exists point", "create table point as select 'S/' || i as id, 'd' as description, 'u' as unit, 'a' as area from generate_series(1, 50000) i",
                  "create index on point (lower(id) text_pattern_ops)", "analyze point"):
            con.execute(text(s))
    try:
        stmt = choices.search(r, r.searched[0], for_name("postgresql"), "S/4999")
        with db.connect() as con:
            plan = "\n".join(x[0] for x in con.execute(text("explain " + stmt.sql), stmt.binds))
        assert "Index" in plan and "Seq Scan" not in plan, plan
    finally:
        with db.begin() as con:
            con.execute(text("drop table point"))


def test_only_values_chosen_narrow_a_list():
    """On a column that is not shown, a part of a text would tell its letters one by one."""
    r = read(field={"sql": "select * from customer", "value": "name", "search": {"name": "anywhere"}, "narrowed_by": {"region": "area"}, "min_length": 0})
    item, duck = next(x for x in r.searched if x.name == "customer"), for_name("duckdb")
    for f in (q.Filter("area", "contains", ("n",)), q.Filter("area", "not_contains", ("n",)), q.Filter("area", "not_in", ("north",)), q.Filter("area", "is_null", ())):
        assert not choices.narrowing(item, {}, [f]) and "region" not in choices.search(r, item, duck, "", {}, [f]).sql
    assert choices.narrowing(item, {}, [q.Filter("area", "in", ("north",))]) == [q.Filter("region", "in", ("north",))]


# --- a report from before the key -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("old", [["a", "b"], [], "a,b", "", True, False, 3, {"a": "A"}, {1: "one"}, {"values": ["a", "b"]}, {}, None])
def test_a_key_that_was_ignored_still_is(tmp_path, capsys, old):
    doc = {"id": "r", "title": "R", "datasource": "shop", "sql": "select * from t where x = :x", "parameters": [{"name": "x", "choices": old}],
           "result_columns": [{"name": "a", "choices": old}, {"name": "d", "type": "date", "filterable": True, "choices": old}]}
    r = parse_report(yaml.safe_dump(doc))
    assert not r.searched and r == parse_report(yaml.safe_dump({**doc, "parameters": [{"name": "x"}], "result_columns": [
        {"name": "a"}, {"name": "d", "type": "date", "filterable": True}]}))
    (tmp_path / "r.yml").write_text(yaml.safe_dump(doc))
    (tmp_path / "datasources.yml").write_text("shop: 'duckdb:///:memory:'")
    for strict in ([], ["--strict"]):
        assert main(["validate", str(tmp_path), *strict]) == 0
        err = capsys.readouterr().err
        assert err.count("choices is not used: it is not a list to search") == (0 if old is None else 3), err


def test_an_empty_one_on_a_filter_is_a_list():
    assert [x.name for x in read(field={}).searched] == ["point", "customer"]


def test_a_mistake_in_a_list_is_still_one():
    with pytest.raises(ReportError, match="choices.labels"):
        read(field={"limit": 3, "labels": "x"})


# --- the commands -------------------------------------------------------------------------------------------------------

@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "shop.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute("create table point as select * from (values ('S1/B1', 'Valve', 'C', 'south', 's1', 7)) t(id, description, unit, area, site, number)")
        con.execute("create table measure as select 'S1/B1' as point, 'south' as area, 's1' as site, 'Ana' as customer, now() as at")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"shop": f"duckdb:///{path}", "web": {"api": "https://h.example"}}))

    def write(*args, **more):
        (tmp_path / "r.yml").write_text(report(*args, **more))
        return str(tmp_path)

    return write


@pytest.mark.parametrize("over, said", [
    ({"sql": "select id, unit, description from point"}, "columns not in its `sql`: area"),
    ({"sql": "select * from gone"}, "gone"),
    ({"value": "number", "show": ["unit", "id"]}, "Conversion Error")])  # the parameter is a text, the column a number
def test_check_runs_a_list(folder, capsys, over, said):
    at = folder(over)
    assert main(["validate", at]) == 0
    assert main(["check", at]) == 1
    err = capsys.readouterr().err
    assert "report 'r': choices of the parameter 'point': " in err and said in err


def test_check_passes_and_says_nothing_of_the_list(folder, capsys):
    at = folder(field={})
    assert main(["check", at]) == 0
    assert "Valve" not in "".join(capsys.readouterr())
    folder({"sql": "select * from gone"})
    assert main(["check", at, "--format", "json"]) == 1
    answer = capsys.readouterr().out
    assert "choices of the parameter 'point'" in answer and json.loads(answer)
    assert main(["check", at, "--probe-only"]) == 1


@pytest.mark.parametrize("command", ["validate", "check"])
def test_two_statements_are_refused(folder, capsys, command):
    at = folder({"sql": "select * from point; drop table point"})
    assert main([command, at]) == 1
    assert "parameters.1.choices.sql" in capsys.readouterr().err


@pytest.mark.parametrize("name, said", [("nowhere", "unknown datasource 'nowhere'"), ("web", "is an API, which cannot be searched")])
def test_a_list_s_datasource_is_a_database_of_the_folder(folder, capsys, name, said):
    at = folder({"datasource": name})
    assert main(["validate", at]) == 1
    assert said in capsys.readouterr().err


def test_test_runs_the_list_as_its_reader(folder, tmp_path, capsys):
    at = folder({"sql": "select * from point where site in (:reader_sites) and 0 < (select cast(max(site) as integer) from point where site in (:reader_sites))"}, sql=RIGHTS,
                tests=[{"row_count": {"min": 1}, "reader": {"values": {"sites": ["s1"]}}}])
    assert main(["test", at]) == 1
    err = capsys.readouterr().err
    assert "choices of the parameter 'point'" in err and "'s1'" not in err
    folder({"sql": "select * from point where site in (:reader_sites)"}, sql=RIGHTS, tests=[{"row_count": {"min": 1}, "reader": {"values": {"sites": ["s1"]}}}])
    assert main(["test", at]) == 0


def test_a_change_to_a_list_is_told_as_what_people_can_read():
    before, after = read(), read({"sql": "select * from everything"})
    assert any("lists people choose from" in line for line in propose.changes(before, after))
    assert not any("lists people choose from" in line for line in propose.changes(before, read()))
    assert ("select * from everything", "shop") in propose.queries(after)


def test_an_assistant_is_told_what_is_wrong_and_nothing_of_the_list(folder):
    pytest.importorskip("mcp")
    from yamlboard.mcp_server import Folder

    at = folder()
    assert Folder(at, database=True).check_report("r.yml")["ok"]
    for sql in ("select * from gone", "select id, cast(description as integer) as description, unit, area from point", "select id from point"):
        folder({"sql": sql})
        got = Folder(at, database=True).check_report("r.yml")
        assert not got["ok"] and "Valve" not in str(got["problems"]) and "choices" in str(got["problems"])
    folder({"sql": "select * from point; drop table point"})
    for tools in (Folder(at), Folder(at, database=True)):
        assert not tools.check_report("r.yml")["ok"]
