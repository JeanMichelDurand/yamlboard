"""``yamlboard mcp``: what its tools say of a folder, that they stay in it, write nothing, and return no data nor secret."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from yamlboard import cli, mcp_server, query
from yamlboard.mcp_server import Folder, Refused

REPORT = """\
id: sales
title: Sales
sql: select amount, region from orders
result_columns:
  - {name: amount, type: integer, measures: [sum]}
  - {name: region, filterable: true, groupable: true, colors: {Secretland: "#112233"}}
view:
  rows: [region]
  measures: [{field: amount, aggregation: sum}]
  filters: [{field: region, op: in, values: [Secretland]}]
"""


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "reports"
    root.mkdir()
    url = f"duckdb:///{(tmp_path / 'd.duckdb').as_posix()}"
    engine = create_engine(url)
    with engine.begin() as con:
        con.execute(text("create table orders as select 1 as amount, 'Secretland' as region, 'Zoe 4711' as who"))
    engine.dispose()
    (root / "datasources.yml").write_text(f"default: {url}\nother: 'postgresql://ana:s3cretpw@db.internal/shop'\n", "utf-8")
    (root / "sales.yml").write_text(REPORT, "utf-8")
    return root


def digest(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def test_the_reports_and_the_datasources(folder):
    (folder / "sub").mkdir()
    (folder / "sub" / "bad.yml").write_text("id: bad\ntitle: B\nsql: select 1 a\nresult_columns:\n  - {name: a, type: x}\n", "utf-8")
    got = Folder(folder).list_reports()
    assert got["reports"] == [{"id": "sales", "title": "Sales", "file": "sales.yml", "datasources": ["default"]}]
    assert [(p["file"], p["line"], p["key"]) for p in got["not_loaded"]] == [("sub/bad.yml", 5, "result_columns.0.type")]
    assert got["datasources"] == [{"name": "default", "database": "duckdb"}, {"name": "other", "database": "postgresql"}]


def test_the_schema_a_level_at_a_time(folder):
    tools = Folder(folder)
    top = tools.report_schema()["keys"]
    assert {k for k, v in top.items() if v["required"]} == {"id", "title", "sql", "result_columns"}
    assert top["view"]["holds_keys"]
    assert all(v.get("description") for v in top.values())
    fields = tools.report_schema("result_columns")["keys"]
    assert fields["type"]["allowed"] == ["string", "integer", "number", "boolean", "date", "timestamp"]
    assert "mapping" not in fields, "an older name"
    assert tools.report_schema("view.measures.0")["keys"]["aggregation"]["allowed"][0] == "count"
    assert "kpi" in tools.report_schema("view.chart")["value"]["allowed"]
    with pytest.raises(Refused, match="no key 'charts'.*chart"):
        tools.report_schema("view.charts")


def test_a_report_without_its_values(folder):
    got = Folder(folder).read_report("sales.yml")
    assert got == Folder(folder).read_report("sales")
    assert [f["name"] for f in got["fields"]] == ["amount", "region"]
    assert got["fields"][0]["measures"] == ["sum"]
    assert got["view"]["rows"] == ["region"]
    assert "Secretland" not in json.dumps(got)
    with pytest.raises(Refused, match="There are: sales"):
        Folder(folder).read_report("nope")


def test_a_draft_is_checked_and_not_run(folder, monkeypatch):
    monkeypatch.setattr("yamlboard.engine.execute", lambda *a: pytest.fail("a statement was run"))
    tools = Folder(folder)
    good = tools.check_draft(REPORT.replace("id: sales", "id: more"))
    assert (good["ok"], good["passed"]) == (True, [{"file": "draft.yml", "report": "more", "key": None, "test": None}])
    assert tools.check_draft(REPORT, "sales.yml")["ok"], "it takes the place of the file"
    (twin,) = tools.check_draft(REPORT)["problems"]
    assert (twin["key"], twin["line"]) == ("id", 1)
    assert "sales.yml" in twin["message"]
    bad = tools.check_draft(REPORT.replace("id: sales", "id: more").replace("groupable:", "groupabel:"))["problems"]
    assert ("view.rows.0", 8) in [(p["key"], p["line"]) for p in bad]
    assert ("result_columns.1.groupabel", 6) in [(p["key"], p["line"]) for p in bad]
    (where,) = tools.check_draft(REPORT.replace("id: sales", "id: more\ndatasource: nope"))["problems"]
    assert (where["key"], where["line"], where["allowed"]) == ("datasource", 2, ["default", "other"])


def test_a_draft_names_a_misspelt_key_once_and_never_an_old_one(folder):
    draft = "id: a\ntitel: A\ndatasource: d\nsql: select 1 n\nfield: [{name: n, type: integer}]\n"
    problems = Folder(folder).check_draft(draft)["problems"]
    said = [p for p in problems if p["key"] in ("titel", "field")]
    assert sorted(p["key"] for p in said) == ["field", "titel"]
    titel = next(p for p in said if p["key"] == "titel")
    assert "did you mean title?" in titel["message"] and {"title", "result_columns"} <= set(titel["allowed"])
    assert "fields" not in titel["allowed"] and "did you mean fields" not in str(problems)


def test_a_draft_is_checked_against_the_folder(folder):
    (folder / "access.yml").write_text("providers: [corp]\nrights: {finance: {domains: [example.com]}}\n", "utf-8")
    draft = REPORT.replace("id: sales", "id: more\nrights: [finances]") + (
        "alerts:\n  - {name: low, measure: {field: amount, aggregation: sum}, when: {below: 1}, notify: [ops]}\n")
    found = {p["key"]: p for p in Folder(folder).check_draft(draft)["problems"]}
    assert found["rights"]["allowed"] == ["finance"]
    assert found["alerts.0.notify"]["line"] == 13


def test_a_draft_with_a_link_to_another_report(folder):
    draft = REPORT.replace("id: sales", "id: more").replace("title: Sales", "title: More").replace(
        "groupable: true,", "groupable: true, link: {report: sales, filters: {amount: region}},")
    (p,) = Folder(folder).check_draft(draft)["problems"]
    assert (p["key"], p["allowed"]) == ("result_columns.1.link.filters.amount", ["region"])


def test_a_saved_report_runs_and_returns_no_row(folder):
    tools = Folder(folder, database=True)
    before = digest(folder.parent)
    got = tools.check_report("sales.yml")
    assert (got["command"], got["ok"]) == ("check", True)
    assert "Secretland" not in json.dumps(got)
    assert digest(folder.parent) == before, "nothing is written"
    (folder / "sales.yml").write_text(REPORT.replace("select amount", "select cast(who as integer) amount"), "utf-8")
    (p,) = tools.check_report("sales.yml")["problems"]
    assert "ConversionException" in p["message"]
    assert "Zoe" not in json.dumps(p)
    assert "4711" not in json.dumps(p)


def test_another_report_s_mistake_is_not_this_one_s(folder):
    (folder / "bad.yml").write_text("id: bad\n", "utf-8")
    assert Folder(folder, database=True).check_report("sales.yml")["ok"]


def test_the_parameters_of_a_report(folder):
    (folder / "sales.yml").write_text(REPORT.replace("from orders", "from orders where amount > :low") +
                                      "parameters:\n  - {name: low, type: integer, required: true}\n", "utf-8")
    tools = Folder(folder, database=True)
    assert not tools.check_report("sales.yml")["ok"]
    assert tools.check_report("sales.yml", {"low": 0})["ok"]
    (p,) = tools.check_report("sales.yml", {"low": 0, "hgh": 1})["problems"]
    assert p["allowed"] == ["low"]


def test_without_a_database_nothing_runs(folder, monkeypatch):
    monkeypatch.setattr("yamlboard.engine.execute", lambda *a: pytest.fail("a statement was run"))
    got = Folder(folder).check_report("sales.yml")
    assert (got["command"], got["ok"]) == ("validate", True)


# --- what a query written to get at the data gets ------------------------------

PIVOT = "(pivot (select who || '=' || region as c from orders) on c using count(*))"


def said_of(folder, sql, fields="{name: n}") -> tuple[dict, str]:
    """What check_report says of a report with this SQL, and that text without the SQL's own words."""
    body = "".join(f"  {line}\n" for line in sql.split("\n"))
    (folder / "sales.yml").write_text(f"id: sales\ntitle: S\nsql: |\n{body}result_columns:\n  - {fields}\n", "utf-8")
    got = Folder(folder, database=True).check_report("sales.yml")
    return got, json.dumps(got, ensure_ascii=False)


@pytest.mark.parametrize("sql", [
    f"select zz as n from {PIVOT}", f"select * from {PIVOT}", "select zz as n from read_csv('{file}', header=true, delim='|')",
    "select * from read_csv('{file}', header=true, delim='|')",
    "select zz as n from (pivot (select content as c from read_text('{file}')) on c using count(*))",
    "select error(who) as n from orders", "select cast(who as integer) as n from orders"])
def test_an_error_does_not_quote_the_data(folder, sql):
    file = folder.parent / ".env"
    file.write_text("Zoe 4711=Secretland|b\n1|2\n", "utf-8")
    got, said = said_of(folder, sql.replace("{file}", file.as_posix()))
    assert not any(w in said for w in ("Zoe", "4711", "Secretland")), said
    if "zz" in sql:
        assert "a column that the SQL names does not exist" in got["problems"][0]["message"]


@pytest.mark.parametrize("sql", ["select amount, region from orders", "select amount as x, region as X from orders"])
def test_a_missing_field_is_not_named(folder, sql):
    (folder / "sales.yml").write_text(with_fields(sql, ["x", "secret_name", "region"]), "utf-8")
    got = Folder(folder, database=True).check_report("sales.yml")
    assert [(p["key"], p["line"], p["allowed"]) for p in got["problems"]] == [("result_columns", 4, None)]
    assert "secret_name" not in json.dumps(got)


@pytest.mark.parametrize("read", ["read_csv('{0}.csv', header=true, all_varchar=true)", "'{0}.csv'", "read_json('{0}.json')", "'{0}.parquet'"])
def test_the_names_that_a_file_gives_are_not_told(folder, read):
    """The first line of a file is its columns, and can be cells: two files, one answer."""
    base = folder.parent / "nohead"
    names = ["Zoe", "Bob", "x4711", "x0815", "Lyon", "Metz", "a", "b", "c"]
    told = []
    for who, code, town in (("Zoe", "x4711", "Lyon"), ("Bob", "x0815", "Metz")):
        base.with_suffix(".csv").write_text(f"{who},{code},{town}\nq,r,s\n", "utf-8")
        base.with_suffix(".json").write_text(json.dumps([{who: 1, code: 2, town: 3}]), "utf-8")
        base.with_suffix(".parquet").unlink(missing_ok=True)
        engine = create_engine("duckdb:///:memory:")
        with engine.connect() as con:
            con.execute(text(f"copy (select 1 as {who}, 2 as {code}, 3 as {town}) to '{base.as_posix()}.parquet'"))
        engine.dispose()
        (folder / "sales.yml").write_text(with_fields("select * from " + read.format(base.as_posix()), names), "utf-8")
        told.append(Folder(folder, database=True).check_report("sales.yml"))
    assert told[0] == told[1]
    assert [p["key"] for p in told[0]["problems"]] == ["result_columns"]


HEX = "0123456789abcdef"
DIGITS = "(select 'c' || i || 'h' || substr(lower(hex(who)), i, 1) as k from orders, range(1, 9) r(i))"


def answers_for(folder, report: str, cells=("Zoe 4711", "Bob 0815")) -> list[dict]:
    """What check_report answers on each of the cells, for one report: the same, or it says something of them."""
    (folder / "sales.yml").write_text(report, "utf-8")
    url = f"duckdb:///{(folder.parent / 'd.duckdb').as_posix()}"
    out = []
    for cell in cells:
        engine = create_engine(url)
        with engine.begin() as con:
            con.execute(text("update orders set who = :w"), {"w": cell})
        engine.dispose()
        out.append(Folder(folder, database=True).check_report("sales.yml"))
    return out


def with_fields(sql: str, names: list[str], more: str = "") -> str:
    return "id: sales\ntitle: S\nsql: " + json.dumps(sql) + "\nresult_columns:\n" + "".join(f"  - {{name: {n}}}\n" for n in names) + more


@pytest.mark.parametrize(("sql", "names"), [
    # The SQL holds every name there can be; the fields do.
    (f"with d as (select {', '.join(f'0 as c{i}h{h}' for i in range(1, 9) for h in HEX)}) select * from (pivot {DIGITS} on k using count(*))", ["n"]),
    (f"select * from (pivot {DIGITS} on k using count(*))", [f"c{i}h{h}" for i in range(1, 9) for h in HEX]),
    (f"select columns('c(.)h(.)') as 'x\\\\1\\\\2' from (pivot {DIGITS} on k using count(*))", [f"x{i}{h}" for i in range(1, 9) for h in HEX]),
    (f"from query('piv' || 'ot {DIGITS.replace(chr(39), chr(39) * 2)} on k using count(*)')", [f"c{i}h{h}" for i in range(1, 9) for h in HEX]),
])
def test_a_dictionary_of_names_reads_nothing(folder, sql, names):
    one, two = answers_for(folder, with_fields(sql, names))
    assert one == two
    assert len(one["problems"]) == 1


def test_a_source_s_dictionary_reads_nothing(folder):
    names = [f"c{i}h{h}" for i in range(1, 9) for h in HEX]
    sql = f"select * from (pivot {DIGITS} on k using count(*))"
    source = f"sources:\n  s:\n    datasource: default\n    sql: {json.dumps(sql)}\n"
    one, two = answers_for(folder, with_fields("select * from s", names, source))
    assert one == two
    types = source + "    types: {" + ", ".join(f"{n}: integer" for n in names) + "}\n"
    one, two = answers_for(folder, with_fields("select 1 as n from s", ["n"], types))
    assert one == two


def test_one_thing_at_most_that_the_rows_decide(folder, monkeypatch):
    """A report whose view groups by two numbers gets a warning for each that holds a text: one is said, not both."""
    monkeypatch.setattr("yamlboard.query.ordered", lambda report, df, field: (_ for _ in ()).throw(
        query.ColumnMismatch(query._not_numbers(report, query.Measure(field)))))
    more = "view:\n  rows: [a]\n  columns: [b]\n"
    report = "id: sales\ntitle: S\nsql: select 1 as a, 2 as b, 3 as c\nresult_columns:\n" + "".join(
        f"  - {{name: {n}, type: integer, groupable: true}}\n" for n in "abc") + more
    (folder / "sales.yml").write_text(report, "utf-8")
    got = Folder(folder, database=True).check_report("sales.yml")
    assert (got["ok"], len([p for p in got["problems"] if p["key"].endswith("type")])) == (True, 1)


@pytest.mark.db("postgres")
@pytest.mark.parametrize("kind", ["regclass", "regtype", "regproc", "regrole", "regoper"])
def test_postgresql_does_not_quote_the_data(folder, kind):
    url = os.environ["YAMLBOARD_TEST_PG_URL"]
    engine = create_engine(url)
    try:
        with engine.begin() as con:
            con.execute(text("drop table if exists yb_mcp_people"))
            con.execute(text("create table yb_mcp_people as select 'zoe4711' as who"))
        (folder / "datasources.yml").write_text(f"default: {json.dumps(url)}\n", "utf-8")
        got, said = said_of(folder, f"select 1 as n from yb_mcp_people where who::{kind} is not null")
        assert not got["ok"]
        assert "4711" not in said
        assert "zoe" not in said
        # A dictionary of names, a name printed without quotes, one that holds a quote and words of the database's own.
        names = ", ".join(f"0 as x{h}" for h in "0123456789abcdef")
        for cast in ("('x' || {})::regclass", "('table list' || {} || '(int,int)')::regoperator", "('\"\"\"' || {} || ' type \"')::regclass",
                     "('a.b.c.x' || {})::regclass"):
            told = [said_of(folder, f"with d as (select {names}) select 1 as n from yb_mcp_people where " +
                            cast.format(f"substr(md5(who), {i}, 1)") + " is not null")[1] for i in (1, 2, 3)]
            assert len(set(told)) == 1, told
        got, said = said_of(folder, "select whoo as n from yb_mcp_people")
        assert "42703: a column that the SQL names does not exist" in said
    finally:
        with engine.begin() as con:
            con.execute(text("drop table if exists yb_mcp_people"))
        engine.dispose()


def test_a_report_that_is_not_one_query_does_not_run(folder):
    before = digest(folder.parent)
    file = folder.parent / "dump.csv"
    got, _ = said_of(folder, f"select 1 as n) yb_base; copy (select * from orders) to '{file.as_posix()}'; "
                             "create table made as select 1 as n; select * from (select 1 as n")
    assert not got["ok"]
    assert [(p["key"], p["line"]) for p in got["problems"]] == [("sql", 3)]
    assert not file.exists()
    after = digest(folder.parent)
    assert {k for k in after if after[k] != before.get(k)} == {"reports/sales.yml"}


def test_a_source_that_is_not_one_query_does_not_run(folder, monkeypatch):
    monkeypatch.setattr("yamlboard.engine.execute", lambda *a: pytest.fail("a statement was run"))
    monkeypatch.setattr("yamlboard.engine.run", lambda *a, **k: pytest.fail("a statement was run"))
    (folder / "sales.yml").write_text(
        "id: sales\ntitle: S\nsql: select n from s\nresult_columns:\n  - {name: n}\nsources:\n  s:\n    datasource: default\n"
        "    sql: select 1 as n) x; drop table orders; select * from (select 1 as n\n", "utf-8")
    (p,) = Folder(folder, database=True).check_report("sales.yml")["problems"]
    assert (p["key"], p["line"]) == ("sources.s.sql", 9)


def test_with_the_database_the_tool_is_not_declared_read_only(folder):
    mcp = pytest.importorskip("mcp")

    async def talk():
        async with mcp.Client(mcp_server.server(Folder(folder, database=True))) as client:
            return (await client.list_tools()).tools

    hints = {t.name: t.annotations.read_only_hint for t in asyncio.run(talk())}
    assert not hints.pop("check_report")
    assert all(hints.values())


# --- it stays in the folder ----------------------------------------------------


@pytest.mark.parametrize("name", [
    "../out.yml", "sub/../../out.yml", "/etc/x.yml", "..\\out.yml", "C:\\x.yml", "C:x.yml", "a\0.yml", "datasources.yml", "access.yaml",
    "Datasources.yml", "ACCESS.yml", "Board.yaml", "CHANNELS.yml",
    ".git/x.yml", "x.txt", "", "sub/.hidden.yml"])
def test_a_path_out_of_the_folder_is_refused(folder, name):
    (folder.parent / "out.yml").write_text(REPORT, "utf-8")
    for tool in (Folder(folder).check_report, lambda n: Folder(folder).check_draft(REPORT, n)):
        with pytest.raises(Refused, match="reports folder|name of a report file"):
            tool(name)


@pytest.mark.skipif(sys.platform == "win32", reason="a link needs a right there")
@pytest.mark.parametrize("name", ["linked.yml", "sub/linked.yml", "datasources.yml", "access.yml", "channels.yml", "board.yml", "snippets/x.sql",
                                  "snippets/sources.yml", "snippets"])
def test_a_link_out_of_the_folder_is_refused(folder, name):
    out = folder.parent / "out"
    out.mkdir()
    (out / "x.sql").write_text("select 'OUTSIDE'", "utf-8")
    link = folder / name
    link.parent.mkdir(exist_ok=True)
    link.unlink(missing_ok=True)
    link.symlink_to(out if name == "snippets" else out / "x.sql")
    tools = Folder(folder)
    for tool in (tools.list_reports, lambda: tools.read_report("sales"), lambda: tools.check_draft(REPORT), lambda: tools.check_report("sales.yml")):
        with pytest.raises(Refused, match="is a link that leads out of the reports folder") as e:
            tool()
        assert "OUTSIDE" not in str(e.value)
        assert str(out) not in str(e.value)


@pytest.mark.skipif(sys.platform == "win32", reason="a link needs a right there")
def test_a_link_inside_the_folder_and_a_folder_that_is_one(folder):
    (folder / "sub").mkdir()
    (folder / "sales.yml").rename(folder / "sub" / "sales.yml")
    (folder / "sales.yml").symlink_to(folder / "sub" / "sales.yml")
    whole = folder.parent / "link"
    whole.symlink_to(folder)
    assert Folder(whole).check_report("sub/sales.yml")["command"] == "validate", "two files, one id"
    (folder / "sales.yml").unlink()
    assert Folder(whole).check_report("sub/sales.yml")["ok"]


def test_no_secret_and_no_path_of_the_machine(folder):
    said = json.dumps(Folder(folder).list_reports())
    assert "s3cretpw" not in said
    assert "db.internal" not in said
    assert folder.as_posix() not in said
    (folder / "datasources.yml").write_text("default:\n  url: postgresql://ana:s3cretpw@h/db: x\n", "utf-8")
    with pytest.raises(Refused, match=r"^datasources.yml line 2: invalid YAML") as e:
        Folder(folder).list_reports()
    assert "s3cretpw" not in str(e.value)


@pytest.mark.parametrize("url", ["postgresql://ana:s3cretpw@h/db: x", "*s3cretpw", "!!int s3cretpw", "@s3cretpw"])
def test_a_password_in_a_broken_file_of_datasources(folder, url):
    mcp = pytest.importorskip("mcp")
    (folder / "datasources.yml").write_text(f"default:\n  url: {url}\n", "utf-8")

    async def talk():
        async with mcp.Client(mcp_server.server(Folder(folder))) as client:
            return [await client.call_tool(*call) for call in (
                ("list_reports", {}), ("read_report", {"report": "sales"}), ("check_draft", {"text": REPORT}), ("check_report", {"file": "sales.yml"}))]

    for got in asyncio.run(talk()):
        said = got.model_dump_json()
        assert got.is_error
        assert "datasources.yml" in said
        assert "invalid YAML" in said
        assert "s3cret" not in said
        assert "cretpw" not in said


def test_the_settings_of_the_board(folder):
    (folder / "board.yml").write_text("time_zone: Europe/Paris\nfirst_day: mondey\n", "utf-8")
    with pytest.raises(Refused, match=r"^board.yml line 2: "):
        Folder(folder).list_reports()
    (folder / "board.yml").write_text("time_zone: Europe/Paris\n", "utf-8")
    draft = "id: t\ntitle: T\nsql: select now() as at where :d is not null\ntime_zone: UTC\nparameters:\n  - {name: d, type: date}\n" \
            "result_columns:\n  - {name: at, type: timestamp}\n"
    found = [(p["level"], p["key"], p["line"]) for p in Folder(folder).check_draft(draft)["problems"]]
    assert found == [("error", "time_zone", 4), ("warning", "parameters", 5)]
    with pytest.raises(Refused, match="name of a report file"):
        Folder(folder).check_draft(draft, "board.yml")


# --- over MCP ------------------------------------------------------------------


def test_what_the_protocol_offers_and_an_unexpected_failure(folder, monkeypatch):
    mcp = pytest.importorskip("mcp")

    async def talk():
        async with mcp.Client(mcp_server.server(Folder(folder))) as client:
            tools = (await client.list_tools()).tools
            fine = await client.call_tool("check_draft", {"text": REPORT, "file": "sales.yml"})
            wrong = await client.call_tool("check_report", {"file": "../x.yml"})
            monkeypatch.setattr(Folder, "_open", lambda self: 1 / {"Zoe 4711": 0}["Zoe 4711"])
            broken = await client.call_tool("list_reports", {})
            return tools, fine, wrong, broken

    tools, fine, wrong, broken = asyncio.run(talk())
    assert [t.name for t in tools] == ["list_reports", "report_schema", "read_report", "check_draft", "check_report"]
    assert all(t.annotations.read_only_hint and t.description for t in tools)
    assert "does not run it" in tools[-1].description
    assert json.loads(fine.content[0].text)["ok"]
    assert wrong.is_error
    assert "must be in the reports folder" in wrong.content[0].text
    assert broken.is_error
    assert "ZeroDivisionError" in broken.content[0].text


@pytest.mark.parametrize(("more", "ran"), [([], "validate"), (["--database"], "check")])
def test_the_command_over_standard_input_and_output(folder, more, ran):
    mcp, stdio = pytest.importorskip("mcp"), pytest.importorskip("mcp.client.stdio")
    env = {k: v for k, v in os.environ.items() if k != "YAMLBOARD_AUDIT"}
    command = mcp.StdioServerParameters(command=sys.executable, args=["-m", "yamlboard", "mcp", str(folder), *more], env=env)

    async def talk():
        async with mcp.Client(stdio.stdio_client(command)) as client:
            return await client.call_tool("check_report", {"file": "sales.yml"})

    before = digest(folder.parent)
    got = json.loads(asyncio.run(asyncio.wait_for(talk(), 60)).content[0].text)
    assert (got["command"], got["ok"]) == (ran, True)
    assert digest(folder.parent) == before


def test_without_the_library_it_says_what_to_install(folder, monkeypatch, capsys):
    monkeypatch.setattr(cli.importlib.util, "find_spec", lambda name: None)
    assert cli.main(["mcp", str(folder)]) == 1
    assert 'pip install "yamlboard[mcp]"' in capsys.readouterr().err
    assert cli.main(["mcp", str(folder / "nope")]) == 1


def test_the_command_line_does_not_load_the_library():
    code = "import sys, yamlboard.cli; sys.exit(any(m == 'mcp' or m.startswith('mcp.') for m in sys.modules))"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


@pytest.mark.parametrize(("sql", "types", "said_so"), [
    (f"select * from {PIVOT}", "{x: integer}", "types: a column that it names is not in the result"),
    ("select * from (pivot (select who as c, [1] as l from orders) on c using first(l))", "", ""),
])
def test_a_source_s_columns_are_not_given(folder, sql, types, said_so):
    (folder / "sales.yml").write_text(
        "id: sales\ntitle: S\nsql: select zz as n from s\nresult_columns:\n  - {name: n}\nsources:\n  s:\n    datasource: default\n"
        f"    sql: {json.dumps(sql)}\n" + (f"    types: {types}\n" if types else ""), "utf-8")
    got = json.dumps(Folder(folder, database=True).check_report("sales.yml"))
    assert '"ok": false' in got
    assert said_so in got
    assert not any(w in got for w in ("Zoe", "4711", "Secretland"))


@pytest.mark.parametrize("database", [False, True])
def test_what_is_not_one_query_is_said_without_a_database(folder, monkeypatch, database):
    monkeypatch.setattr("yamlboard.engine.execute", lambda *a: pytest.fail("a statement was run"))
    draft = REPORT.replace("from orders", "from orders) x; drop table orders; select * from (select 1")
    tools = Folder(folder, database=database)
    (p,) = tools.check_draft(draft, "sales.yml")["problems"]
    assert (p["level"], p["key"], p["line"]) == ("error", "sql", 3)
    (folder / "sales.yml").write_text(draft, "utf-8")
    (p,) = tools.check_report("sales.yml")["problems"]
    assert (p["level"], p["key"], p["line"]) == ("error", "sql", 3)
    unclear = REPORT.replace("sql: select amount, region from orders", 'sql: "select amount, region from orders -- a\\r"').replace("a\\r", "a\\r-- b")
    (folder / "sales.yml").write_text(unclear, "utf-8")
    (p,) = tools.check_report("sales.yml")["problems"]
    assert (p["level"], p["key"]) == ("error" if database else "warning", "sql")


def test_a_failed_run_leaves_nothing_in_the_log_of_the_server(folder, tmp_path):
    """The assistant's own log takes the standard error of the command."""
    mcp, stdio = pytest.importorskip("mcp"), pytest.importorskip("mcp.client.stdio")
    command = mcp.StdioServerParameters(command=sys.executable, args=["-m", "yamlboard", "mcp", str(folder), "--database"], env=dict(os.environ))
    log = tmp_path / "err.txt"

    async def talk():
        with log.open("w", encoding="utf-8") as err:
            async with mcp.Client(stdio.stdio_client(command, errlog=err)) as client:
                out = []
                for sql in ("select cast(who as integer) as n from orders", "select error(who) as n from orders", "select zz as n from orders"):
                    (folder / "sales.yml").write_text(with_fields(sql, ["n"], "view: {measures: [{field: '*', aggregation: count}]}\n"), "utf-8")
                    out.append((await client.call_tool("check_report", {"file": "sales.yml"})).content[0].text)
                return out

    got = asyncio.run(asyncio.wait_for(talk(), 60))
    assert "a column that the SQL names does not exist" in got[-1]
    for said in (*got, log.read_text("utf-8")):
        assert not any(w in said for w in ("Zoe", "4711", "Secretland", "select "))
