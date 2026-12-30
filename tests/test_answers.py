"""``validate``, ``check`` and ``test`` with ``--format json``: the file, the line, the key, what it takes, and no value of the
data nor a secret."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path

import jsonschema
import pytest
from sqlalchemy import create_engine, text

from yamlboard import answers, cli
from yamlboard.said import Said, hushed

ROOT = Path(__file__).resolve().parents[1]
REPORT = """\
id: sales
title: Sales
sql: |
  select amount, region, day
  from (values (1, 'North', date '2026-01-01')) t(amount, region, day)
result_columns:
  - {name: amount, type: integer, measures: [sum]}
  - name: region
    filterable: true
    groupable: true
  - {name: day, type: date, filterable: true, groupable_rows: true, grains: [month]}
"""


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', "utf-8")
    (tmp_path / "sales.yml").write_text(REPORT, "utf-8")
    return tmp_path


def answer(capsys, command, folder, *more, code=None) -> dict:
    got = cli.main([command, str(folder), "--format", "json", *more])
    out = capsys.readouterr()
    assert out.err == ""
    doc = json.loads(out.out)  # and nothing else
    jsonschema.validate(doc, answers.SCHEMA)
    assert doc["command"] == command
    assert got == (0 if doc["ok"] else 1)
    if code is not None:
        assert got == code, doc
    return doc


def one(doc) -> dict:
    assert len(doc["problems"]) == 1, doc["problems"]
    return doc["problems"][0]


def line_of(file: Path, words: str) -> int:
    lines = file.read_text("utf-8").splitlines()
    return next(i for i, x in enumerate(lines, 1) if words in x)


def test_the_published_schema_is_the_one_of_the_code():
    published = (ROOT / "docs" / "schema" / "answer.json").read_text("utf-8")
    assert json.loads(published) == answers.SCHEMA, "run: python -m yamlboard.answers docs/schema/answer.json"
    jsonschema.Draft202012Validator.check_schema(answers.SCHEMA)


@pytest.mark.parametrize("command", ["validate", "check", "test"])
def test_a_folder_without_a_mistake(folder, capsys, command):
    (folder / "sales.yml").write_text(REPORT + "tests:\n  - not_null: [amount]\n", "utf-8")
    doc = answer(capsys, command, folder, code=0)
    file = (folder / "sales.yml").as_posix()
    assert (doc["version"], doc["ok"], doc["problems"]) == (1, True, [])
    tested = {"key": "tests.0", "test": "not_null(amount)"} if command == "test" else {"key": None, "test": None}
    assert doc["passed"] == [{"file": file, "report": "sales", **tested}]


@pytest.mark.parametrize(("old", "new", "key", "words", "allowed"), [
    ("type: integer", "type: integr", "result_columns.0.type", "integr", "integer"),
    ("[month]", "[month, wek]", "result_columns.2.grains.1", "wek", "week"),
    ("filterable: true\n    group", "filterable: maybe\n    group", "result_columns.1.filterable", "maybe", "true"),
    ("groupable: true\n", "groupable: true\n    colors:\n      South: '#ffffff'\n      North: red\n", "result_columns.1.colors", "North: red",
     None),
    ("grains: [month]}\n", "grains: [month]}\nview:\n  chart: column\n  rows:\n    - day\n    - amount\n", "view.rows.1", "    - amount",
     "region"),
    ("grains: [month]}\n", "grains: [month]}\nview:\n  measures:\n    - field: amount\n      aggregation: avg\n",
     "view.measures.0.aggregation", "aggregation: avg", "sum"),
    ("grains: [month]}\n", "grains: [month]}\nview:\n  measures:\n    - aggregation: sum\n      field: amont\n",
     "view.measures.0.field", "field: amont", "amount"),
    ("grains: [month]}\n", "grains: [month]}\nparameters:\n  - {name: a}\n  - name: b\nranges: []\nrules:\n  - {param: b, rule: max}\n",
     "rules.0.value", "rule: max", None),
    ("select amount", "select :since amount", "sql", "sql:", None),
    ("  select amount", "  {{ snippet('nope') }} amount", "sql", "snippet", None),
    ("grains: [month]}\n", ("grains: [month]}\nalerts:\n  - name: low\n    measure: {field: amount, aggregation: sum}\n"
                            "    when: {below: 1}\n    notify:\n      - ops\n"), "alerts.0.notify", "notify", None),
], ids=lambda x: x if isinstance(x, str) and re.fullmatch(r"[\w.]+", x) else "")
def test_the_line_and_the_key(folder, capsys, old, new, key, words, allowed):
    file = folder / "sales.yml"
    assert REPORT.count(old) == 1
    file.write_text(REPORT.replace(old, new), "utf-8")
    doc = answer(capsys, "validate", folder, code=1)
    found = next(p for p in doc["problems"] if p["key"] == key)
    assert (found["file"], found["line"], found["report"], found["level"]) == (file.as_posix(), line_of(file, words), "sales", "error")
    assert allowed is None or allowed in found["allowed"]


def test_the_names_a_message_needs_stay(folder, capsys):
    (folder / "sales.yml").write_text(REPORT.replace("groupable: true", "groupable: true\n    link: {report: more, filters: {zone: region}}") +
                                      "alerts:\n  - {name: low, measure: {field: amount, aggregation: sum}, when: {below: 1}, notify: [ops]}\n", "utf-8")
    (folder / "more.yml").write_text(REPORT.replace("sales", "more").replace("Sales", "More"), "utf-8")
    link, alert, _ = answer(capsys, "validate", folder, code=1)["problems"]  # and there is no `operations` channel
    assert "'zone' is not a field of report 'more'" in link["message"]
    assert (link["key"], link["line"]) == ("result_columns.1.link.filters.zone", 11)
    assert "unknown channel 'ops'" in alert["message"]


def test_an_unknown_key_and_one_written_twice(folder, capsys):
    file = folder / "sales.yml"
    file.write_text(REPORT.replace("    filterable: true\n", "    filterabel: true\n    label: a\n    label: b\n"), "utf-8")
    doc = answer(capsys, "validate", folder, "--strict", code=1)
    wrong, twice = doc["problems"]
    assert (wrong["key"], wrong["line"]) == ("result_columns.1.filterabel", line_of(file, "filterabel"))
    assert "filterable" in wrong["allowed"]
    assert "rowGroupable" not in wrong["allowed"]
    assert twice["line"] == line_of(file, "label: b")


def test_several_mistakes_are_several_problems(folder, capsys):
    (folder / "sales.yml").write_text(REPORT + "view:\n  rows: [zz, day]\n  columns: [amount]\n", "utf-8")
    keys = [(p["key"], p["line"]) for p in answer(capsys, "validate", folder)["problems"]]
    assert keys == [("view.rows.0", 13), ("view.columns.0", 14)]


def test_an_older_name_is_found_as_the_file_writes_it(folder, capsys):
    old = REPORT.replace("result_columns:", "fields:") + "slice:\n  rows:\n    - uniqueName: amount\n"
    (folder / "sales.yml").write_text(old, "utf-8")
    p = one(answer(capsys, "validate", folder))
    assert (p["key"], p["line"]) == ("slice.rows.0", 14)
    (folder / "sales.yml").write_text(old.replace("uniqueName: amount", "day").replace("type: integer", "type: x"), "utf-8")
    p = one(answer(capsys, "validate", folder))
    assert (p["key"], p["line"]) == ("fields.0.type", 7)


def test_a_key_under_an_anchor(folder, capsys):
    text_ = REPORT.replace("result_columns:\n", "x-common: &all\n  type: strin\nresult_columns:\n").replace(
        "  - name: region\n", "  - name: region\n    <<: *all\n")
    (folder / "sales.yml").write_text(text_, "utf-8")
    assert one(answer(capsys, "validate", folder))["line"] == 7


def test_a_dashboard(folder, capsys):
    (folder / "dashboards").mkdir()
    file = folder / "dashboards" / "d.json"
    file.write_text('{"yamlboard_dashboard": 1,\n "cells": [\n\t{"report": "sales",\n\t "view": {"chrt": "bar"}},\n  {"report": "nope"}]}', "utf-8")
    view, cell = answer(capsys, "validate", folder, "--strict", code=1)["problems"]
    assert (view["file"], view["line"], view["key"], view["report"]) == (file.as_posix(), 4, "cells.0.view.chrt", None)
    assert (cell["line"], cell["key"], cell["allowed"]) == (5, "cells.1.report", ["sales"])
    file.write_text('{"yamlboard_dashboard": 1,\n "cells": [}', "utf-8")
    assert one(answer(capsys, "validate", folder, "--strict"))["line"] == 2


def test_the_shared_sources_and_the_datasources(folder, capsys):
    (folder / "snippets").mkdir()
    (folder / "snippets" / "sources.yml").write_text("orders:\n  datasource: shop\n  sql: select 1 a\n  max_row: 3\n", "utf-8")
    (folder / "sales.yml").write_text("id: s\ntitle: S\nsources: shared\nsql: select a from orders\nresult_columns:\n  - {name: a}\n", "utf-8")
    p = one(answer(capsys, "validate", folder))
    assert (Path(p["file"]).name, p["line"], p["key"]) == ("sources.yml", 4, "orders.max_row")
    assert "max_rows" in p["allowed"]
    (folder / "snippets" / "sources.yml").write_text("orders:\n  datasource: shop\n  sql: select 1 a\n", "utf-8")
    p = one(answer(capsys, "validate", folder))
    assert (Path(p["file"]).name, p["line"], p["key"], p["allowed"]) == ("sources.yml", 2, "orders.datasource", ["default"])


@pytest.mark.parametrize("command", ["validate", "check", "test"])
def test_the_settings_of_the_board(folder, capsys, command):
    (folder / "board.yml").write_text("region: fr-FR\nfirst_day: mondey\n", "utf-8")
    p = one(answer(capsys, command, folder, code=1))
    assert (Path(p["file"]).name, p["line"], p["key"], p["allowed"]) == ("board.yml", 2, "first_day", ["monday", "saturday", "sunday"])
    (folder / "board.yml").write_text("region: fr-FR\ntime_zone: a: b\n", "utf-8")
    p = one(answer(capsys, command, folder, code=1))
    assert (Path(p["file"]).name, p["line"]) == ("board.yml", 2)


def test_a_key_of_the_board_in_a_report(folder, capsys):
    (folder / "sales.yml").write_text(REPORT + "time_zone: Europe/Paris\n", "utf-8")
    p = one(answer(capsys, "validate", folder, code=0))
    assert (p["level"], p["line"], p["key"]) == ("warning", 12, "time_zone")
    p = one(answer(capsys, "validate", folder, "--strict", code=1))
    assert (p["level"], p["line"], p["key"]) == ("error", 12, "time_zone")


def test_translations_and_the_keys_of_a_number(folder, capsys):
    (folder / "sales.yml").write_text(REPORT + "translations:\n  fr:\n    title: Ventes\n    fields:\n      amont: {label: Montant}\n", "utf-8")
    p = one(answer(capsys, "validate", folder, code=1))
    assert (p["line"], p["key"], p["allowed"]) == (16, "translations.fr.fields.amont", ["amount", "day", "region"])
    (folder / "sales.yml").write_text(REPORT.replace("    filterable: true\n", "    filterable: true\n    currency: EUR\n"), "utf-8")
    p = one(answer(capsys, "validate", folder, code=1))
    assert (p["line"], p["key"]) == (10, "result_columns.1.currency")


def test_a_column_and_the_time_zone_of_the_board(folder, capsys):
    (folder / "board.yml").write_text("time_zone: Europe/Paris\n", "utf-8")
    (folder / "sales.yml").write_text("id: s\ntitle: S\nsql: select timestamp '2026-01-01 10:00:00' as at\nresult_columns:\n"
                                      "  - {name: at, type: timestamp}\n", "utf-8")
    p = one(answer(capsys, "check", folder, code=0))
    assert (p["level"], p["line"], p["key"]) == ("warning", 5, "result_columns.0")


def test_a_folder_that_is_not_there_and_a_file_in_its_place(folder, capsys):
    p = one(answer(capsys, "check", folder / "nope", code=1))
    assert (p["file"], p["line"], p["key"]) == (None, None, None)
    p = one(answer(capsys, "validate", folder / "sales.yml", code=0))
    assert (p["level"], "Give its folder" in p["message"]) == ("warning", True)


# --- check and test ----------------------------------------------------------


def test_check_says_the_columns_there_are(folder, capsys):
    file = folder / "sales.yml"
    file.write_text(REPORT.replace("name: region", "name: regio"), "utf-8")
    p = one(answer(capsys, "check", folder, code=1))
    assert (p["line"], p["key"], p["allowed"]) == (8, "result_columns.1.name", None)
    assert "'regio' is not in the SQL result" in p["message"]
    file.write_text(REPORT.replace("select amount", "select amont as amount"), "utf-8")
    p = one(answer(capsys, "check", folder, code=1))
    assert (p["line"], p["key"]) == (3, "sql")
    assert "a column that the SQL names does not exist" in p["message"]
    assert "amo" not in p["message"], "no name of the database's sentence"


SECRET = "Zoe O'Hara 4711"  # a cell


def cell_in_an_error(folder, tests="") -> None:
    cell = SECRET.replace("'", "''")
    (folder / "sales.yml").write_text(
        f"id: sales\ntitle: Sales\nsql: select cast(who as integer) as n from people -- {len(cell)}\nresult_columns:\n"
        "  - {name: n, type: integer, measures: [sum]}\nview:\n  measures: [{field: n, aggregation: sum}]\n" + tests, "utf-8")


def no_cell(doc) -> None:
    said = json.dumps(doc)
    assert not any(word in said for word in ("Zoe", "O'Hara", "4711")), said


def test_no_cell_of_the_data(folder, capsys):
    url = f"duckdb:///{(folder / 'd.duckdb').as_posix()}"
    engine = create_engine(url)
    with engine.begin() as con:
        con.execute(text("create table people (who varchar)"))
        con.execute(text("insert into people values (:w)"), {"w": SECRET})
    engine.dispose()
    (folder / "datasources.yml").write_text(f"default: {url}\n", "utf-8")
    cell_in_an_error(folder, "tests:\n  - {name: few, expression: \"n < 3\"}\n")
    assert cli.main(["check", str(folder)]) == 1
    assert "Zoe" in capsys.readouterr().err, "the database quotes the cell: else this test proves nothing"
    p = one(answer(capsys, "check", folder, code=1))
    no_cell(p)
    assert "ConversionException" in p["message"]
    p = one(answer(capsys, "test", folder, code=1))
    no_cell(p)
    assert (p["key"], p["line"]) == ("tests.0", 9)


@pytest.mark.db("postgres")
def test_postgres(folder, capsys):
    url = os.environ["YAMLBOARD_TEST_PG_URL"]
    engine = create_engine(url)
    with engine.begin() as con:
        con.execute(text("drop table if exists people"))
        con.execute(text("create table people (who text)"))
        con.execute(text("insert into people values (:w)"), {"w": SECRET})
    try:
        (folder / "datasources.yml").write_text(f"default: {url}\n", "utf-8")
        cell_in_an_error(folder)
        p = one(answer(capsys, "check", folder, code=1))
        no_cell(p)
        assert "22P02" in p["message"]
        file = folder / "sales.yml"
        file.write_text(file.read_text("utf-8").replace("cast(who as integer)", "whoo"), "utf-8")
        said = one(answer(capsys, "check", folder, code=1))["message"]
        assert "42703: a column that the SQL names does not exist" in said
        assert "who" not in said
    finally:
        with engine.begin() as con:
            con.execute(text("drop table people"))
        engine.dispose()


def test_sqlite(folder, capsys):
    con = sqlite3.connect(folder / "d.sqlite")
    con.execute("create table people (who text)")
    con.commit()
    con.close()
    (folder / "datasources.yml").write_text(f"default: sqlite:///{(folder / 'd.sqlite').as_posix()}\n", "utf-8")
    (folder / "sales.yml").write_text("id: s\ntitle: S\nsql: select whoo as n from people\nresult_columns:\n  - {name: n}\n", "utf-8")
    assert "a column that the SQL names does not exist" in one(answer(capsys, "check", folder, code=1))["message"]


def test_a_source_of_a_joined_report(folder, capsys):
    (folder / "sales.yml").write_text(
        "id: s\ntitle: S\nsql: select n from people\nresult_columns:\n  - {name: n}\nsources:\n  people:\n    datasource: default\n"
        "    types: {n: integer}\n    sql: select 'Zoe 4711' as n\n", "utf-8")
    p = one(answer(capsys, "check", folder, code=1))
    no_cell(p)
    assert (p["key"], p["line"]) == ("sources.people", 7)
    assert "column 'n': a value is not a integer" in p["message"]


def test_no_reader_of_a_test(folder, capsys):
    (folder / "access.yml").write_text(
        "providers: [corp]\nallow: {domains: [example.com]}\nreader:\n  regions:\n    - {values: [Secretland], emails: [zoe@example.com]}\n", "utf-8")
    (folder / "sales.yml").write_text(REPORT.replace("day)\n", "day)\n  where region in (:reader_regions)\n") +
                                      "tests:\n  - reader: {email: zoe@example.com}\n    not_null: [amount]\n", "utf-8")
    doc = answer(capsys, "test", folder, code=1)
    assert one(doc)["key"] == "tests.0"
    assert "zoe" not in json.dumps(doc)
    assert "Secretland" not in json.dumps(doc)


# --- secrets -----------------------------------------------------------------


@pytest.mark.parametrize("url", ["postgresql://u:s3cretpw@h/db: x", "*s3cretpw", '"s3cretpw', "[s3cretpw", "!s3cretpw x"])
@pytest.mark.parametrize("command", ["validate", "check", "test"])
def test_a_datasources_file_that_is_no_yaml(folder, capsys, url, command):
    (folder / "datasources.yml").write_text(f"default:\n  url: {url}\n", "utf-8")
    doc = answer(capsys, command, folder, code=1)
    assert "s3cretpw" not in json.dumps(doc)
    p = one(doc)
    assert Path(p["file"]).name == "datasources.yml"
    assert p["line"] in (2, 3)
    assert p["message"].startswith("invalid YAML: ")


def test_a_key_that_holds_a_value_for_want_of_a_space(folder, capsys):
    (folder / "access.yml").write_text("providers: [corp]\nallow: {emails: [a@example.com], https://x/s3cretpw}\n", "utf-8")
    (folder / "channels.yml").write_text("channels:\n  team: {type: slack, webhook:https://x/s3cretpw}\n", "utf-8")
    (folder / "sales.yml").write_text(REPORT + "view: {chart: column, note:s3cretpw}\n", "utf-8")
    doc = answer(capsys, "validate", folder, "--strict", code=1)
    assert "s3cretpw" not in json.dumps(doc)
    assert {Path(p["file"]).name for p in doc["problems"]} >= {"access.yml", "channels.yml", "sales.yml"}


def test_a_password_the_driver_quotes(folder, capsys, monkeypatch):
    monkeypatch.setenv("DB_PW", "s3cretpw")
    (folder / "datasources.yml").write_text("default: sqlite:////nowhere/${DB_PW}/x.db?token=${DB_PW}\n", "utf-8")
    doc = answer(capsys, "check", folder, code=1)
    assert "s3cretpw" not in json.dumps(doc)
    assert one(doc)["report"] == "sales"


def test_settings_with_a_bad_value(folder, capsys):
    (folder / "access.yml").write_text("providers: [corp]\nallow:\n  emails: s3cret@example.com\n", "utf-8")
    p = answer(capsys, "validate", folder, code=1)["problems"][0]
    assert "s3cret" not in json.dumps(p)
    assert (Path(p["file"]).name, p["line"], p["key"]) == ("access.yml", 3, "allow.emails")


@pytest.mark.parametrize("section", [
    "view:\n  filters:\n    - {field: amount, op: in, values: ['Zoe 4711']}\n",
    "view:\n  filters:\n    - {field: day, op: between, values: ['2026-02-01', '4711']}\n",
    "view:\n  filters:\n    - {field: day, op: in, values: [4711]}\n",
    "view:\n  rows: [day]\n  columns: [region]\n  share: {values: [{Zoe: 4711}]}\n",
])
def test_no_value_of_a_filter(folder, capsys, section):
    (folder / "sales.yml").write_text(REPORT.replace("measures: [sum]}", "measures: [sum], filterable: true}") + section, "utf-8")
    p = answer(capsys, "check", folder, code=1)["problems"][0]
    no_cell(p)
    assert p["line"] >= 13


@pytest.mark.parametrize(("said", "kept"), [
    ("near 'O'Brien' at line 1", "near '…' at line 1"),
    ("'a' b' is wrong", "'…'…"),
    ("value 'cut sho", "value …"),
    ("don't touch the report's `sql`", "don't touch the report's `sql`"),
    ("no 'amount' like \"Zoe\"", "no 'amount' like \"…\""),
])
def test_hushed(said, kept):
    assert hushed(said, ["amount"]) == kept


def test_a_sentence_with_a_place_is_a_text_like_another():
    import copy
    import pickle

    said = Said("a: b", ("x", 1), ["y"], 3, ["one"], "b")
    for other in (copy.copy(said), pickle.loads(pickle.dumps(said))):
        assert (other, other.path, other.allowed, other.line, other.parts, other.bare) == ("a: b", ("x", 1), ("y",), 3, ("one",), "b")


def test_a_second_statement_is_refused(folder, capsys, monkeypatch):
    monkeypatch.setattr("yamlboard.engine.execute", lambda *a: pytest.fail("a statement was run"))
    file = folder / "sales.yml"
    file.write_text("id: s\ntitle: S\nsql: select 1 as n) x, (select 2 as m\nresult_columns:\n  - {name: n, type: integer}\n"
                    "tests:\n  - {expression: 'n = 1) or (n = 1'}\n", "utf-8")
    assert [(p["level"], p["key"], p["line"]) for p in answer(capsys, "check", folder, code=1)["problems"]] == [("error", "sql", 3)]
    assert [p["key"] for p in answer(capsys, "test", folder, code=1)["problems"]] == ["sql", "tests.0.expression"]
    assert cli.main(["check", str(folder)]) == 1
    assert "a report is one query" in capsys.readouterr().err


def test_what_cannot_be_told_is_a_warning(folder, capsys):
    (folder / "sales.yml").write_text("id: s\ntitle: S\nsql: \"select 1 as n -- a\\r\"\nresult_columns:\n  - {name: n, type: integer}\n"
                                      "tests:\n  - row_count: {min: 1}\n", "utf-8")
    file = folder / "sales.yml"
    file.write_text(file.read_text("utf-8").replace("-- a\\r", "-- a\\r-- b"), "utf-8")
    for command in ("check", "test"):
        doc = answer(capsys, command, folder, code=0)
        assert [(p["level"], p["key"]) for p in doc["problems"]] == [("warning", "sql")]


def test_a_final_semicolon_changes_nothing(folder, capsys):
    (folder / "sales.yml").write_text(REPORT.replace("t(amount, region, day)", "t(amount, region, day);"), "utf-8")
    assert answer(capsys, "check", folder, code=0)["problems"] == []


def test_the_errors_of_a_data_test_do_not_quote_a_cell(folder, capsys):
    (folder / "sales.yml").write_text(
        "id: s\ntitle: S\nsql: |\n  select zz as n from (pivot (select 'Zoe 4711' as c) on c using count(*))\nresult_columns:\n  - {name: n}\n"
        "tests:\n  - row_count: {min: 1}\n", "utf-8")
    doc = answer(capsys, "test", folder, code=1)
    assert "a column that the SQL names does not exist" in json.dumps(doc)
    assert not re.search("zz|pivoted|Candidate|Zoe", json.dumps(doc))
    (folder / "sales.yml").write_text((folder / "sales.yml").read_text("utf-8").replace("'Zoe 4711'", "'Zoe ' || 4711"), "utf-8")
    assert "Zoe 4711" not in json.dumps(answer(capsys, "test", folder, code=1))


def test_the_numbers_of_the_data():
    """What says how a result is wrong, and could give a figure of it."""
    import pandas as pd

    from yamlboard import query as q
    from yamlboard.schema import FieldType, parse_report
    from yamlboard.sources import BadRows, Rows, _without_numbers

    report = parse_report("id: a\ntitle: A\nsql: select 1 as n\nresult_columns: [{name: n, type: integer, measures: [m]}]\n"
                          "aggregations: {m: {function: f, returns: integer, fields: [n]}}\n", "a.yml")
    said = q.aggregation_problem(report, "m", pd.DataFrame([[1, 4711.5]]))
    assert "4711.5" in said
    assert "4711" not in said.bare
    assert "3" not in q.aggregation_problem(report, "m", pd.DataFrame([[1, 1]] * 3)).bare
    rows = Rows(["n"], {}, [None], 10**6, max_bytes=100)
    with pytest.raises(BadRows, match="at row 50") as e:
        rows.add([("x" * 9,)] * 50)
    assert "50" not in e.value.args[0].bare
    with pytest.raises(BadRows, match="no such column: b") as e:
        Rows(["n"], {"b": FieldType.DATE}, [None], 9)
    assert "b" not in e.value.args[0].bare.replace("types: a column that it names is not in the result", "")
    assert _without_numbers("GET /v2/x: answered 401: 12 rows where the API counts 4,711.") == "GET /v2/x: answered 401: … rows where the API counts …"
