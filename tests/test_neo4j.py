"""Neo4j sources (``cypher``): the request, the answer's types and errors on a local server that gives made-up answers in
the form 5.26 and 2026.11 gave on 2026-12-30, then the same on a real one (``YAMLBOARD_TEST_NEO4J_URL``)."""

import json
import re
import threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from pydantic import ValidationError

from tests.conftest import db_url
from tests.test_rest import Server
from yamlboard import cli, neo4j, rest, sources, times
from yamlboard import engine as eng
from yamlboard import query as q
from yamlboard.dialects import for_name
from yamlboard.engine import Workspace, run
from yamlboard.rest import ApiSource, Request, RestError
from yamlboard.schema import Aggregation, ReportError, parse_report

ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / "examples" / "neo4j"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    sources.forget()
    monkeypatch.setattr(rest, "_sleep", lambda s: None)
    monkeypatch.setattr(eng, "_SECRETS", {})
    monkeypatch.setattr(rest, "_HELD", {})
    yield
    sources.forget()


@pytest.fixture
def server():
    server = Server()
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def typed(kind, value):
    return {"$type": kind, "_value": value}


def answers(fields, *rows, status=202, **more):
    body = {"data": {"fields": fields, "values": [list(r) for r in rows]}, "bookmarks": ["FB:x"], **more}
    return lambda call: (status, {"Content-Type": neo4j.MEDIA}, body)


def ask(server, cypher="RETURN 1 AS n", params=None, values=None, *, max_rows=1000, max_bytes=1_000_000, notes=None,
        source=None, **request):
    return rest.fetch(ApiSource(api=server.address, **(source or {})), Request(cypher=cypher, params=params or {}, **request),
                      values or {}, max_rows=max_rows, max_bytes=max_bytes, notes=notes)


def refused(server, *args, **kwargs) -> str:
    with pytest.raises(RestError) as e:
        ask(server, *args, **kwargs)
    return str(e.value)


# --- the request ---


def test_every_value_goes_typed_apart_from_the_text(server):
    server.answer = answers(["n"], [typed("Integer", "1")])
    cypher = "MATCH (n) WHERE n.a IN [$text, $whole, $part, $yes, $day, $at, $list, $none, $fixed, $map] RETURN 1 AS n"
    names = ["text", "whole", "part", "yes", "day", "at", "list", "none"]
    evil = "x' OR 1=1 // $day"
    ask(server, cypher, {n: f":{n}" for n in names} | {"fixed": date(2026, 1, 2), "map": {"a": ":day", "b": [1, ":text"]}},
        {"text": evil, "whole": 9007199254740993, "part": 0.1, "yes": True, "day": date(2026, 12, 1),
         "at": datetime(2026, 12, 1, 9, tzinfo=timezone(timedelta(hours=1))), "list": ("North", "South"), "none": None},
        optional=["none"], database="sales", source={"auth": {"type": "basic", "user": "u", "password": "p"}})
    call = server.calls[0]
    sent = json.loads(call.raw)
    assert (call.method, call.target, call.headers["Content-Type"], call.headers["Accept"]) == (
        "POST", "/db/sales/query/v2", neo4j.MEDIA, neo4j.MEDIA)
    assert call.headers["Authorization"].startswith("Basic ")
    assert sent["statement"] == cypher
    assert (sent["accessMode"], sent["maxExecutionTime"]) == ("READ", 30)
    assert sent["parameters"] == {
        "text": typed("String", evil), "whole": typed("Integer", "9007199254740993"), "part": typed("Float", "0.1"),
        "yes": typed("Boolean", True), "day": typed("Date", "2026-12-01"), "at": typed("OffsetDateTime", "2026-12-01T08:00:00Z"),
        "list": typed("List", [typed("String", "North"), typed("String", "South")]), "none": typed("Null", None),
        "fixed": typed("Date", "2026-01-02"),
        "map": typed("Map", {"a": typed("Date", "2026-12-01"), "b": typed("List", [typed("Integer", "1"), typed("String", evil)])})}


@pytest.mark.parametrize(("style", "sent"), [
    ("iso", typed("OffsetDateTime", "2026-12-01T08:00:00.500000Z")), ("space", typed("String", "2026-12-01 08:00:00.500000")),
    ("epoch", typed("Integer", "1796112000")), ("epoch_ms", typed("Integer", "1796112000500"))])
def test_a_timestamp_as_the_graph_holds_it(server, style, sent):
    server.answer = answers(["n"])
    ask(server, "RETURN $at AS n", {"at": ":at"}, {"at": datetime(2026, 12, 1, 8, 0, 0, 500000)}, timestamps=style)
    assert json.loads(server.calls[0].raw)["parameters"]["at"] == sent


def test_a_parameter_without_a_value_stops_the_request(server):
    assert "'team' has no value" in refused(server, "RETURN $team AS n", {"team": ":team"}, {"team": None})
    assert "64 bits" in refused(server, "RETURN $n AS n", {"n": ":n"}, {"n": 2**63})
    assert not server.calls


@pytest.mark.parametrize("cypher", [
    "RETURN 1 AS n", "RETURN '$day' AS n", 'RETURN "it\\"s $day" AS n', "RETURN 1 AS n // $day", "RETURN 1 /* \n $day */ AS n",
    "RETURN 1 AS `$day`", "RETURN $days + $Day AS n"])
def test_a_parameter_the_query_does_not_use_is_refused(cypher):
    params = {"day": ":day"} | ({"days": 1, "Day": 1} if "$days" in cypher else {})
    with pytest.raises(ValidationError, match=r"the query does not use \$day"):
        Request(cypher=cypher, params=params)


# Neo4j 5.26 and 2026.11 went to the address in $a for each one (test_real_fetches).
FETCHES = [
    "LOAD CSV FROM $a AS l RETURN l", "load csv\n WITH HEADERS FROM '' + $a AS l RETURN l", "LOAD/**/CSV FROM ('' + $a) AS l RETURN l",
    "UNWIND $a AS u LOAD CSV FROM u AS l RETURN l", "WITH $a AS u LOAD CSV FROM u AS l RETURN l", "LOAD CSV FROM $ a AS l RETURN l",
    "LOAD CSV FROM $`a` AS l RETURN l", "LO\\u0041D CSV FROM $a AS l RETURN l", "LOAD CSV FROM '\\u0027 + $a + '\\u0027 AS l RETURN l, $a AS b"]
APOC_FETCHES = [
    "CALL apoc.load.json($a) YIELD value RETURN value", "CALL apoc.load.json('' + $a, '$.b') YIELD value RETURN value",
    "CALL `apoc`.`load`.`json`($a) YIELD value RETURN value", "CALL apoc.`load`.json($a) YIELD value RETURN value",
    "CALL apoc . load /* */ . json ($a) YIELD value RETURN value", "CALL apoc.load.json(coalesce(null, $a)) YIELD value RETURN value",
    "CALL apoc.load.json(left('x', 0) + $a) YIELD value RETURN value", "WITH $a AS u CALL apoc.load.json(u) YIELD value RETURN value",
    "CALL \\u0061poc.load.json($a) YIELD value RETURN value",
    "CALL apoc.cypher.run('LOAD CSV FROM $u AS l RETURN l', {u: $a}) YIELD value RETURN value",
    "CALL apoc.cypher.run('LOAD CSV FROM u AS l RETURN l', {u: $a}) YIELD value RETURN value",
    "CALL apoc.cypher.run('LOAD\\nCSV\\tFROM u AS l RETURN l', {u: $a}) YIELD value RETURN value",
    "CALL apoc.cypher.run('LO\\\\u0041D CSV FROM x AS l RETURN l', {x: $a}) YIELD value RETURN value",
    "CALL apoc.cypher.run('LO\\u005cu0041D CSV FROM x AS l RETURN l', {x: $a}) YIELD value RETURN value",
    "CALL apoc.cypher.run('CALL apoc.cypher.run(\\'LO\\\\\\\\u0041D CSV FROM x AS l RETURN l\\', {x: $x}) YIELD value RETURN value', {x: $a})",
    "CALL apoc.when(true, 'LOAD CSV FROM $u AS l RETURN l', '', {u: $a}) YIELD value RETURN value"]


@pytest.mark.parametrize("cypher", [*FETCHES, *APOC_FETCHES, "CALL apoc.load.json YIELD value RETURN value, $a AS a"])
def test_a_value_does_not_choose_what_the_server_fetches(cypher):
    with pytest.raises(ValidationError, match="must not choose what the server fetches"):
        Request(cypher=cypher, params={"a": ":a"})


@pytest.mark.parametrize("cypher", [
    "LOAD CSV FROM 'file:///a.csv' AS l WITH l WHERE l[0] = $a RETURN l",
    "LOAD CSV WITH HEADERS FROM ( 'file:///a.csv' ) AS l WITH l WHERE l.a = $a RETURN l",
    "CALL apoc.load.jsonParams('https://example.com/', {}, $a) YIELD value RETURN value",
    'CALL `apoc`.load.json("https://example.com/\\"x\\"") YIELD value WHERE value.a = $a RETURN value',
    "CALL apoc.cypher.run('MATCH (s) WHERE s.a = $b RETURN s', {b: $a}) YIELD value RETURN value",
    "MATCH (s) WHERE s.name IN ['LOAD CSV FROM u', 'apoc.load.json(u)', $a] RETURN s.load AS csv // LOAD CSV FROM $a"])
def test_a_value_beside_a_fixed_address(cypher):
    assert Request(cypher=cypher, params={"a": ":a"}).parameters == {"a"}


@pytest.mark.parametrize(("args", "good"), [
    ("'key', 'select a from t where b = ?', [$a]", True), ("'key', 'table'", True), ("'key', $a", False), ("'key', 'select ' + $a", False),
    ("'key', q, [$a]", False), ("$a, 'select 1'", False), ("'key'", False)])
@pytest.mark.parametrize("name", ["apoc.load.jdbc", "apoc.load.jdbcUpdate", "apoc.load.`jdbcParams`", "apoc . load . jdbc "])
def test_a_value_is_not_the_sql_of_another_database(name, args, good):
    cypher = f"WITH $a AS q CALL {name}({args}) YIELD row RETURN row"
    if good:
        assert Request(cypher=cypher, params={"a": ":a"}).parameters == {"a"}
    else:
        with pytest.raises(ValidationError, match="must not choose what the server fetches"):
            Request(cypher=cypher, params={"a": ":a"})


def test_without_a_parameter_the_author_writes_what_they_want():
    for cypher in ("UNWIND ['a', 'b'] AS u LOAD CSV FROM 'file:///' + u AS l RETURN l", "WITH 'RETURN 1' AS q CALL apoc.cypher.run(q, {}) YIELD value RETURN value"):
        assert Request(cypher=cypher).parameters == set()


@pytest.mark.parametrize("cypher", [
    "CALL apoc.cypher.run($a, {}) YIELD value RETURN value", "CALL `apoc`.cypher.`run`('RETURN ' + $a, {}) YIELD value RETURN value",
    "WITH $a AS q CALL apoc.cypher.run(q, {}) YIELD value RETURN value", "RETURN apoc.cypher.runFirstColumnSingle($a, {}) AS n",
    "CALL apoc.cypher.run('CALL apoc.cypher.run(q, {}) YIELD value RETURN value', {q: $a}) YIELD value RETURN value"])
def test_a_value_is_not_a_query(cypher):
    with pytest.raises(ValidationError, match="must not be read as Cypher"):
        Request(cypher=cypher, params={"a": ":a"})


@pytest.mark.parametrize(("over", "message"), [
    ({"cypher": "RETURN $a + $b AS n", "params": {"a": 1}}, "no value for \\$b"),
    ({"cypher": "RETURN 1 AS n", "path": "/x"}, "`path` does not go with `cypher`"),
    ({"cypher": "RETURN 1 AS n", "method": "GET"}, "`method` does not go"),
    ({"cypher": "RETURN 1 AS n", "paging": {"type": "offset"}}, "`paging` does not go"),
    ({"cypher": "RETURN 1 AS n", "graphql": "{ a }"}, "`graphql` does not go"),
    ({"cypher": "RETURN 1 AS n", "database": "a/../b"}, "database"),
    ({"cypher": "RETURN 1 AS n", "database": ".."}, "database"),
    ({"cypher": ""}, "cypher"),
    ({"params": {"a": 1}}, "`params` goes with .*, `cypher` or `aql`"),
    ({"database": "sales"}, "`database` goes with .*, `cypher` or `aql`"),
    ({"cypher": "RETURN 1 AS n", "influx_sql": "select 1", "database": "d"}, "`influx_sql` does not go with `cypher`"),
    ({"cypher": "RETURN 1 AS n", "flux": "x", "org": "o"}, "`flux` does not go with `cypher`"),
    ({"cypher": "RETURN 1 AS n", "org": "o"}, "`org` does not go with `cypher`"),
    ({"cypher": "RETURN $r AS n", "params": {"r": ":reader_x"}}, "fields: required"),
    ({"cypher": "RETURN $r AS n", "params": {"r": ":reader_x"}, "fields": ["n"], "optional": ["reader_x"]}, "optional: "),
    ({"cypher": "RETURN $r AS n", "params": {"r": float("nan")}}, "not a JSON value")])
def test_requests_refused_when_the_report_loads(over, message):
    with pytest.raises(ValidationError, match=message):
        Request(**over)


def test_what_an_influxdb_request_takes_is_not_changed():
    """The two share `params` and `database`: a database's name follows Neo4j's rule in a `cypher` request alone, and the
    values InfluxDB cannot take are refused in its own requests alone."""
    assert Request(influx_sql="select 1", database="my data/base").goes_to == "/api/v3/query_sql"
    with pytest.raises(ValidationError, match="is one value"):
        Request(influx_sql="select $a", database="d", params={"a": [1]})
    assert Request(cypher="RETURN $a, $b__c AS n", params={"a": [{"b": 1}], "b__c": 1}).goes_to == "/db/neo4j/query/v2"


# --- the answer ---

ANN = typed("Node", {"_element_id": "4:a:0", "_labels": ["Person", "Admin"],
                     "_properties": {"name": typed("String", "Ann"), "born": typed("Date", "1990-05-01")}})
BOB = typed("Node", {"_element_id": "4:a:1", "_labels": [], "_properties": {}})
KNOWS = typed("Relationship", {"_element_id": "5:a:0", "_start_node_element_id": "4:a:0", "_end_node_element_id": "4:a:1",
                               "_type": "KNOWS", "_properties": {"since": typed("Integer", "2020")}})


@pytest.mark.parametrize(("value", "expected"), [
    (typed("Integer", "9007199254740993"), {"v": 9007199254740993}),
    (typed("Float", "1.5E-7"), {"v": 1.5e-7}),
    (typed("Boolean", False), {"v": False}),
    (typed("Null", None), {"v": None}),
    (typed("String", "2026-01-02"), {"v": "2026-01-02"}),
    (typed("Date", "2026-01-02"), {"v": date(2026, 1, 2)}),
    (typed("OffsetDateTime", "2026-01-02T03:04Z"), {"v": datetime(2026, 1, 2, 3, 4)}),
    (typed("ZonedDateTime", "2026-01-02T03:04:05.123456789+01:00[Europe/Paris]"), {"v": datetime(2026, 1, 2, 2, 4, 5, 123456)}),
    (typed("ZonedDateTime", "1900-01-02T03:04:05+00:09:21[Europe/Paris]"), {"v": datetime(1900, 1, 2, 2, 54, 44)}),
    (typed("LocalDateTime", "2026-01-02T03:04:05.8"), {"v": datetime(2026, 1, 2, 3, 4, 5, 800000)}),
    (typed("Time", "09:49:20.8Z"), {"v": "09:49:20.8Z"}),
    (typed("LocalTime", "09:49"), {"v": "09:49"}),
    (typed("Duration", "P1Y2M3DT4H5.5S"), {"v": "P1Y2M3DT4H5.5S"}),
    (typed("Base64", "AQI="), {"v": "AQI="}),
    (typed("List", [typed("Integer", "1"), typed("Date", "2026-01-02"), typed("Null", None), typed("Float", "1.5")]),
     {"v": '[1, "2026-01-02", null, 1.5]'}),
    (typed("Map", {"a": typed("Integer", "1"), "b": typed("Map", {"c": typed("Date", "2026-01-02")})}),
     {"v_a": 1, "v_b_c": date(2026, 1, 2)}),
    (typed("Map", {}), {"v": None}),
    (typed("Point", "SRID=4326;POINT (2.3 -4.88E-8)"), {"v_srid": 4326, "v_longitude": 2.3, "v_latitude": -4.88e-8}),
    (typed("Point", "SRID=4979;POINT Z (2.3 48.8 3.0)"),
     {"v_srid": 4979, "v_longitude": 2.3, "v_latitude": 48.8, "v_height": 3.0}),
    (typed("Point", "SRID=7203;POINT (1.0 2.0)"), {"v_srid": 7203, "v_x": 1.0, "v_y": 2.0}),
    (typed("Point", "SRID=9157;POINT Z (1.0 2.0 3.0)"), {"v_srid": 9157, "v_x": 1.0, "v_y": 2.0, "v_z": 3.0}),
    (ANN, {"v_id": "4:a:0", "v_labels": '["Person", "Admin"]', "v_properties_name": "Ann", "v_properties_born": date(1990, 5, 1)}),
    (BOB, {"v_id": "4:a:1", "v_labels": "[]", "v_properties": None}),
    (KNOWS, {"v_id": "5:a:0", "v_type": "KNOWS", "v_start": "4:a:0", "v_end": "4:a:1", "v_properties_since": 2020})])
def test_each_type_as_columns(server, value, expected):
    server.answer = answers(["v"], [value])
    [row] = ask(server)
    assert row == expected
    assert [type(v) for v in row.values()] == [type(v) for v in expected.values()]


def test_a_path_as_columns(server):
    server.answer = answers(["p"], [typed("Path", [ANN, KNOWS, BOB])])
    [row] = ask(server)
    assert row["p_length"] == 1
    assert [n["id"] for n in json.loads(row["p_nodes"])] == ["4:a:0", "4:a:1"]
    assert json.loads(row["p_nodes"])[0]["properties"] == {"name": "Ann", "born": "1990-05-01"}
    assert [r["type"] for r in json.loads(row["p_relationships"])] == ["KNOWS"]


def test_fields_choose_and_convert(server):
    server.answer = answers(["a", "at", "x"], [ANN, typed("ZonedDateTime", "1900-01-02T03:04:05+00:09:21[Europe/Paris]"),
                                               typed("Float", "0.1")])
    fields = {"name": "a.properties.name", "label": "a.labels.0", "born": {"path": "a.properties.born", "type": "date"},
              "born_at": {"path": "a.properties.born", "type": "timestamp"}, "at": {"path": "at", "type": "timestamp"},
              "said": {"path": "at", "type": "string"}, "x": {"path": "x", "type": "decimal"}}
    [row] = ask(server, fields=fields)
    assert row == {"name": "Ann", "label": "Person", "born": date(1990, 5, 1), "born_at": datetime(1990, 5, 1),
                   "at": datetime(1900, 1, 2, 2, 54, 44), "said": "1900-01-02T03:04:05+00:09:21", "x": Decimal("0.1")}
    assert type(row["said"]) is str


def test_a_date_no_column_holds(server):
    server.answer = answers(["v"], [typed("Date", "-0044-03-15")])
    assert "outside the years 1 to 9999" in refused(server)
    assert ask(server, fields={"v": {"path": "v", "type": "string"}}) == [{"v": "-0044-03-15"}]
    assert "not of type date" in refused(server, fields={"v": {"path": "v", "type": "date"}})
    server.answer = answers(["v"], [typed("OffsetDateTime", "+12026-01-01T00:00Z")])
    assert "outside the years" in refused(server)


@pytest.mark.parametrize(("body", "message"), [
    ({"data": {"fields": ["r"], "values": [[typed("Integer", "2")]]}, "errors": [{"code": "x", "message": "/ by zero"}]}, "/ by zero"),
    ({"data": {"fields": ["v"], "values": [[]]}}, "a value for each column"),
    ({"data": {"fields": ["v"], "values": [[1]]}}, "not in the typed form"),
    ({"data": {"fields": ["v"], "values": [[typed("Integer", "one")]]}}, "not in the typed form"),
    ({"data": {"fields": ["v"], "values": [[typed("Float", "NaN")]]}}, "NaN or Infinity"),
    ({"data": {"fields": ["v"], "values": [[typed("Point", "SRID=7203;POINT (1.0 NaN)")]]}}, "NaN or Infinity"),
    ({"data": {"fields": ["v"], "values": [[typed("Vector", "x")]]}}, "a type yamlboard does not read"),
    ({"data": {"fields": ["v"], "values": []}, "queryPlan": {}}, "EXPLAIN"),
    ({"data": {"fields": [], "values": []}}, "RETURN"),
    ({"results": []}, "not that of Neo4j's Query API"), ([], "not that of Neo4j's Query API")])
def test_an_answer_that_is_not_whole_is_an_error(server, body, message):
    server.answer = lambda call: (202, {}, body)
    assert message in refused(server)


def test_an_answer_cut_in_the_middle(server):
    whole = json.dumps({"data": {"fields": ["v"], "values": [[typed("Integer", "1")]] * 9}}).encode()
    server.answer = lambda call: (202, {}, whole[:-60])
    assert "not JSON" in refused(server)
    server.answer = lambda call: (202, {"Content-Length": str(len(whole))}, whole[:-60])
    assert "broke off" in refused(server, source={"timeout": 1}) or "no answer" in refused(server, source={"timeout": 1})


def test_a_refusal_gives_the_servers_reason(server):
    server.answer = lambda call: (400, {}, {"errors": [{"code": "Neo.ClientError.Statement.AccessMode",
                                                        "message": "Writing in read access mode not allowed."}]})
    said = refused(server)
    assert "POST /db/neo4j/query/v2" in said
    assert "answered 400: Writing in read access mode not allowed." in said


CUT = "cannot compare 'alice@cor'"  # a part of the reader's value: no search for the value finds it


@pytest.mark.parametrize("status", [400, 202])
def test_the_servers_words_are_not_logged_with_a_readers_values(server, status):
    server.answer = lambda call: (status, {}, {"errors": [{"code": "Neo.ClientError.Statement.TypeError", "message": CUT}]})
    for params, bound in (({"who": ":reader_who"}, {"reader_who": ("alice@corp",)}), ({"who": ":who"}, {"who": "x"})):
        with pytest.raises(RestError, match="alice@cor") as e:  # the reader's page has them
            ask(server, "RETURN $who AS n", params, bound, fields=["n"])
        kept = getattr(e.value, "for_log", str(e.value))
        assert ("alice" in kept) is ("who" in bound)
        assert "/db/neo4j/query/v2" in kept and "\x02" not in str(e.value) + kept


def test_a_warning_with_a_readers_values(server, caplog):
    server.answer = answers(["n"], [typed("Integer", "1")],
                            notifications=[{"code": "C", "title": "T", "severity": "WARNING", "description": CUT}])
    for params, bound in (({"who": ":reader_who"}, {"reader_who": ("alice@corp",)}), ({"who": ":who"}, {"who": "x"})):
        notes = []
        caplog.clear()
        ask(server, "RETURN $who AS n", params, bound, fields=["n"], notes=notes)
        assert len(notes) == 1 and "Neo4j warns" in notes[0]
        assert ("alice" in notes[0] + caplog.text) is ("who" in bound)
        assert "\x02" not in notes[0] + caplog.text


def test_days_counted_from_today(server):
    server.answer = answers(["n"])
    ask(server, "RETURN $since AS n, $at AS m", {"since": ":since", "at": ":at"}, {"since": date(2026, 6, 3), "at": datetime(2026, 6, 3)},
        dates={"since": "today-180d", "at": "today-180d 00:00"})
    assert json.loads(server.calls[0].raw)["parameters"] == {
        "since": typed("Date", "2026-06-03"), "at": typed("OffsetDateTime", "2026-06-03T00:00:00Z")}


@pytest.mark.parametrize(("zone", "day", "at"), [(None, "2026-03-05", "2026-03-05T00:00:00Z"),
                                                 ("America/New_York", "2026-03-04", "2026-03-04T05:00:00Z")])
def test_days_counted_from_the_boards_today(server, tmp_path, monkeypatch, zone, day, at):
    """At 02:00 UTC, New York is still the day before: its day goes as a DATE, its first instant as a ZONED DATETIME."""
    monkeypatch.setattr(times, "today", lambda zone=None: times.wall(datetime(2026, 3, 12, 2), zone).date())
    server.answer = answers(["n"], [typed("Integer", "1")])
    query = {"cypher": "RETURN 1 AS n, $since AS s, $at AS a", "params": {"since": ":since", "at": ":at"},
             "dates": {"since": "today-7d", "at": "today-7d 00:00"}}
    folder = folder_at(tmp_path, server.address)
    (folder / "days.yml").write_text(yaml.safe_dump({
        "id": "days", "title": "Days", "sql": "select n from g", "fields": [{"name": "n"}],
        "sources": {"g": {"datasource": "graph", "request": query}}}))
    if zone:
        (folder / "board.yml").write_text(f"time_zone: {zone}\n")
    rows_of(folder, "days", {})
    assert json.loads(server.calls[0].raw)["parameters"] == {"since": typed("Date", day), "at": typed("OffsetDateTime", at)}


def test_the_limits_hold(server):
    server.answer = answers(["v"], *[[typed("Integer", str(n))] for n in range(11)])
    assert "more than 10 rows" in refused(server, max_rows=10)
    assert "larger than the source may be" in refused(server, max_bytes=300)
    assert len(ask(server, max_rows=11)) == 11


def test_the_servers_warnings_are_noted(server):
    server.answer = answers(["v"], notifications=[
        {"severity": "WARNING", "description": "the missing label name is: Nope"}, {"severity": "INFORMATION", "description": "no"}])
    notes = []
    assert ask(server, notes=notes) == []
    assert len(notes) == 1
    assert "Neo4j warns: the missing label name is: Nope" in notes[0]


# --- in a report ---


def folder_at(tmp_path, address, **auth) -> Path:
    out = tmp_path / "reports"
    out.mkdir()
    (out / "datasources.yml").write_text(yaml.safe_dump({"graph": {"api": address, **auth}}))
    (out / "service_calls.yml").write_text((EXAMPLE / "service_calls.yml").read_text())
    return out


def reader_report() -> str:
    return yaml.safe_dump({
        "id": "mine", "title": "Mine", "sql": "select * from s", "result_columns": [{"name": "name"}],
        "sources": {"s": {"datasource": "graph", "request": {
            "cypher": "MATCH (s:Service) WHERE s.team IN $teams RETURN s.name AS name ORDER BY name",
            "params": {"teams": ":reader_teams"}, "fields": ["name"]}}}})


def rows_of(folder, report_id, params):
    ws = Workspace.open(folder)
    report = ws.reports[report_id]
    place = q.place(report, ws.url(report), params)
    return run(sources.engine_at(place), q.detail(report, for_name("duckdb"), params))


def test_a_reader_without_a_value_sends_nothing(server, tmp_path):
    folder = folder_at(tmp_path, server.address)
    (folder / "mine.yml").write_text(reader_report())
    assert len(rows_of(folder, "mine", q.reader_params({"teams": ()}))) == 0
    assert not server.calls
    server.answer = answers(["name"], [typed("String", "shop")])
    assert len(rows_of(folder, "mine", q.reader_params({"teams": ("web",)}))) == 1
    assert json.loads(server.calls[0].raw)["parameters"] == {"teams": typed("List", [typed("String", "web")])}


def test_the_example_loads_and_shows_what_it_sends(capsys):
    assert cli.main(["validate", str(EXAMPLE)]) == 0
    assert cli.main(["sql", str(EXAMPLE / "service_calls.yml"), "-p", "team=sales"]) == 0
    out = capsys.readouterr().out
    assert "POST /db/neo4j/query/v2" in out
    assert '"day": {"$type": "Date", "_value": "2026-12-01"}' in out


def test_a_report_says_where_its_params_are_wrong():
    text = (EXAMPLE / "service_calls.yml").read_text().replace("c.since <= $day AND ", "")
    with pytest.raises(ReportError, match=r"does not use \$day"):
        parse_report(text)


def test_the_report_of_the_page_loads():
    page = (ROOT / "docs" / "how-to" / "neo4j.md").read_text("utf-8")
    blocks = re.findall(r"^```yaml\n(.*?)^```", page, re.MULTILINE | re.DOTALL)
    assert parse_report(next(b for b in blocks if b.startswith("id: "))).graph is not None


# --- on a real server ---


@pytest.fixture
def real(monkeypatch):
    """A throwaway server's address and sign-in, its graph replaced by the example's."""
    parts = urlsplit(db_url("neo4j"))
    monkeypatch.setenv("YB_NEO4J_PASSWORD", parts.password)
    out = {"api": f"{parts.scheme}://{parts.hostname}:{parts.port}",
           "auth": {"type": "basic", "user": parts.username, "password": "${YB_NEO4J_PASSWORD}"}}
    write(out, "MATCH (n) DETACH DELETE n")
    for statement in (EXAMPLE / "setup.cypher").read_text().split(";\n")[:2]:
        write(out, statement)
    return out


def write(source, cypher):
    """A statement sent without the access mode yamlboard always asks for."""
    client = rest._Client(ApiSource(**source), Request(cypher=cypher))
    answer = client.call("POST", client.api + neo4j.path(None), json.dumps(
        {"statement": cypher, "parameters": {}}).encode(), 1_000_000, 1)
    assert "errors" not in json.loads(answer.body), answer.body


def real_ask(source, cypher, params=None, values=None, max_rows=1000, **request):
    return rest.fetch(ApiSource(**source), Request(cypher=cypher, params=params or {}, **request), values or {},
                      max_rows=max_rows, max_bytes=10_000_000)


@pytest.mark.db("neo4j")
def test_real_example(real, tmp_path):
    folder = folder_at(tmp_path, real["api"], auth=real["auth"])
    params = {"start": "shop", "day": "2026-12-01", "team": None}
    out = rows_of(folder, "service_calls", params)
    assert len(out) == 7
    assert set(out["target"]) == {"orders", "prices", "payments", "orders-db", "ledger-db"}
    assert len(rows_of(folder, "service_calls", {**params, "day": "2025-12-31"})) == 6  # the date is compared as one
    assert set(rows_of(folder, "service_calls", {**params, "team": "finance"})["target"]) == {"payments", "ledger-db"}
    ws = Workspace.open(folder)
    report = ws.reports["service_calls"]
    edges = run(sources.engine_at(q.place(report, ws.url(report), params)), q.graph_edges(
        report, for_name("duckdb"), params, measure=q.Measure("per_minute", Aggregation.SUM)))
    assert ("shop", "orders") in set(zip(edges["yb_source"], edges["yb_target"], strict=True))


@pytest.mark.db("neo4j")
@pytest.mark.parametrize("cypher", [
    "CREATE (n:Written) RETURN 1 AS n", "MATCH (s:Service) SET s.team = 'x' RETURN 1 AS n",
    "MATCH (s:Service) DETACH DELETE s RETURN 1 AS n", "MERGE (n:Written) RETURN 1 AS n",
    "CALL { CREATE (n:Written) } IN TRANSACTIONS RETURN 1 AS n", "CALL db.createLabel('Written') RETURN 1 AS n",
    "CREATE INDEX written IF NOT EXISTS FOR (n:Written) ON (n.a)", "CREATE USER written SET PASSWORD 'abcdefgh'",
    "ALTER CURRENT USER SET PASSWORD FROM 'a' TO 'abcdefgh'"])
def test_real_write_is_refused(real, cypher):
    before = real_ask(real, "MATCH (n) RETURN count(n) AS n, count(n.team) AS teams, collect(DISTINCT n.team) AS all")
    with pytest.raises(RestError, match="Writing in read access mode not allowed"):
        real_ask(real, cypher)
    assert real_ask(real, "MATCH (n) RETURN count(n) AS n, count(n.team) AS teams, collect(DISTINCT n.team) AS all") == before


@pytest.mark.db("neo4j")
def test_real_fetches(real):
    """What ``validate`` refuses does reach the network: nothing listens there, and the server says that it tried."""
    def said(cypher):
        client = rest._Client(ApiSource(**real), Request(cypher="RETURN 1 AS n"))
        return client.call("POST", client.api + neo4j.path(None), json.dumps(neo4j.body(cypher, {"a": "http://127.0.0.1:1/x"}, 9)).encode(),
                           1_000_000, 1, (400,)).body.decode()

    answer = said("RETURN apoc.version() AS n")  # empty: a 400, which is how Neo4j refuses a function it does not know
    has_apoc = answer != "" and "errors" not in json.loads(answer)
    for cypher in FETCHES + APOC_FETCHES * has_apoc:
        assert re.search("load the external resource|Connection refused", said(cypher)), cypher


@pytest.mark.db("neo4j")
def test_real_values_are_not_read_as_cypher(real):
    for evil in ("x' OR 1=1 //", '"} RETURN 1 //', "$teams", "\\u0027 OR true //"):
        assert real_ask(real, "MATCH (s:Service) WHERE s.team = $team RETURN s.name AS n", {"team": ":team"}, {"team": evil}) == []
        assert real_ask(real, "RETURN $team AS n", {"team": ":team"}, {"team": evil}) == [{"n": evil}]


@pytest.mark.db("neo4j")
def test_real_types(real):
    [row] = real_ask(real, """
        MATCH p = (a:Service {name: 'shop'})-[r:CALLS]->(b {name: 'orders'})
        RETURN p, a, r, 9007199254740993 AS big, 0.1 AS part, true AS yes, null AS none, [1, 'a', date('2026-01-02')] AS list,
               {a: 1} AS map, date('2026-01-02') AS day, datetime('2026-01-02T03:04:05.123456789[Europe/Paris]') AS zoned,
               localdatetime('2026-01-02T03:04') AS local, duration('P1Y2M3DT4H5.5S') AS span, time('09:30Z') AS clock,
               point({longitude: 2.3, latitude: 48.8}) AS place, point({x: 1, y: 2, z: 3}) AS spot""")
    assert row.items() >= {
        "p_length": 1, "a_labels": '["Service"]', "a_properties_name": "shop", "r_type": "CALLS", "r_properties_per_minute": 420,
        "r_properties_since": date(2025, 3, 1), "big": 9007199254740993, "part": 0.1, "yes": True, "none": None,
        "list": '[1, "a", "2026-01-02"]', "map_a": 1, "day": date(2026, 1, 2), "zoned": datetime(2026, 1, 2, 2, 4, 5, 123456),
        "local": datetime(2026, 1, 2, 3, 4), "span": "P1Y2M3DT4H5.5S", "place_longitude": 2.3, "place_latitude": 48.8,
        "spot_x": 1.0, "spot_z": 3.0}.items()
    assert row["r_start"] == row["a_id"]
    assert row["clock"].startswith("09:30")


@pytest.mark.db("neo4j")
def test_real_parameters_keep_their_type(real):
    values = {"i": 9007199254740993, "f": 0.1, "b": True, "d": date(2026, 1, 2), "t": datetime(2026, 1, 2, 3, 4, 5, 6), "l": ("a", "b")}
    [row] = real_ask(real, "RETURN $i + 1 AS i, $f AS f, $b AS b, $d.year AS y, $t > datetime('2026-01-02T03:04:05Z') AS later, "
                           "localdatetime($t) AS local, 'b' IN $l AS has", {k: f":{k}" for k in values}, values)
    assert row == {"i": 9007199254740994, "f": 0.1, "b": True, "y": 2026, "later": True,
                   "local": datetime(2026, 1, 2, 3, 4, 5, 6), "has": True}


@pytest.mark.db("neo4j")
def test_real_error_in_the_middle(real):
    with pytest.raises(RestError, match="the API reports an error: .*by zero"):
        real_ask(real, "UNWIND range(5, 0, -1) AS x RETURN 10 / x AS r")


@pytest.mark.db("neo4j")
def test_real_limits(real):
    with pytest.raises(RestError, match="more than 1,000 rows"):
        real_ask(real, "UNWIND range(1, 1001) AS x RETURN x")
    with pytest.raises(RestError, match=r"no answer within|has not completed within"):
        real_ask(real | {"timeout": 1}, "UNWIND range(1, 15000) AS a UNWIND range(1, 15000) AS b WITH a * b AS c RETURN count(c) AS n, "
                                        "sum(sqrt(c)) AS s")


@pytest.mark.db("neo4j")
def test_real_reader_sees_their_rows(real, tmp_path):
    folder = folder_at(tmp_path, real["api"], auth=real["auth"])
    (folder / "mine.yml").write_text(reader_report())
    assert list(rows_of(folder, "mine", q.reader_params({"teams": ("web",)}))["name"]) == ["back-office", "shop"]
    assert list(rows_of(folder, "mine", q.reader_params({"teams": ("finance",)}))["name"]) == ["invoices", "ledger-db", "payments"]
    assert len(rows_of(folder, "mine", q.reader_params({"teams": ()}))) == 0


@pytest.mark.db("neo4j")
def test_real_sign_in_refused(real, monkeypatch):
    monkeypatch.setenv("YB_NEO4J_PASSWORD", "wrong-password")
    with pytest.raises(RestError, match="answered 401") as e:
        real_ask(real, "RETURN 1 AS n")
    assert "wrong-password" not in str(e.value)
