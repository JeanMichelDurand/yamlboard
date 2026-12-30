"""ArangoDB sources (``aql``): the exchange and its errors on a local server that answers as 3.11 and 3.12 did on 2026-12-30,
then the same on a real one (``YAMLBOARD_TEST_ARANGODB_URL``)."""

import json
import re
import threading
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from pydantic import ValidationError

from tests.conftest import db_url
from tests.test_rest import Server
from yamlboard import cli, rest, sources, times
from yamlboard import engine as eng
from yamlboard import query as q
from yamlboard.dialects import for_name
from yamlboard.engine import Workspace, run
from yamlboard.rest import ApiSource, Request, RestError
from yamlboard.schema import Aggregation, parse_report

ROOT = Path(__file__).parents[1]
EXAMPLE = ROOT / "examples" / "arangodb"
CURSOR, TRANSACTION = "/_db/_system/_api/cursor", "/_db/_system/_api/transaction"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    sources.forget()
    monkeypatch.setattr(rest, "_sleep", lambda s: None)
    monkeypatch.setattr(eng, "_SECRETS", {})
    monkeypatch.setattr(rest, "_HELD", {})
    yield
    sources.forget()


class Arango(Server):
    """The cursor API over ``rows``, ``size`` a batch. ``instead``: what it says at a path, in place of its own answer."""

    def __init__(self):
        super().__init__()
        self.rows, self.size, self.count, self.instead, self.warnings = [], 1000, None, {}, []
        self.answer = self.reply

    def reply(self, call):
        if (key := f"{call.method} {call.path}") in self.instead:
            return self.instead[key]
        if call.path == f"{TRANSACTION}/begin":
            return 201, {}, {"code": 201, "error": False, "result": {"id": "77", "status": "running"}}
        if call.method == "DELETE":
            return 200, {}, {"code": 200, "error": False}
        batch = int(call.path.rpartition("/")[2]) if call.path != CURSOR else 1
        left = len(self.rows) > batch * self.size
        return 201, {}, {"result": self.rows[(batch - 1) * self.size:batch * self.size], "hasMore": left, "error": False,
                         "count": len(self.rows) if self.count is None else self.count,
                         "extra": {"warnings": self.warnings}, **({"id": "88", "nextBatchId": str(batch + 1)} if left else {})}

    @property
    def said(self):
        return [f"{c.method} {c.path}" for c in self.calls]


@pytest.fixture
def server(monkeypatch):
    from tests import test_rest

    monkeypatch.setattr(test_rest.Handler, "do_DELETE", test_rest.Handler._serve, raising=False)
    server = Arango()
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(server, aql="RETURN 1", params=None, values=None, *, max_rows=1000, max_bytes=1_000_000, notes=None, source=None,
        **request):
    return rest.fetch(ApiSource(api=server.address, **(source or {})), Request(aql=aql, params=params or {}, **request),
                      values or {}, max_rows=max_rows, max_bytes=max_bytes, notes=notes)


def refused(server, *args, **kwargs) -> str:
    with pytest.raises(RestError) as e:
        ask(server, *args, **kwargs)
    return str(e.value)


CUT = "cannot compare 'alice@cor'"  # a part of the reader's value: no search for the value finds it
READER = ("RETURN @who", {"who": ":reader_who"}, {"reader_who": ("alice@corp",)})
PICKED = ("RETURN @who", {"who": ":who"}, {"who": "x"})


@pytest.mark.parametrize("path", [CURSOR, f"{TRANSACTION}/begin"])
def test_the_servers_words_are_not_logged_with_a_readers_values(server, path):
    server.instead = {f"POST {path}": (400, {}, {"error": True, "code": 400, "errorNum": 1, "errorMessage": CUT})}
    for asked in (READER, PICKED):
        with pytest.raises(RestError, match="alice@cor") as e:  # the reader's page has them
            ask(server, *asked, fields=["n"])
        kept = getattr(e.value, "for_log", str(e.value))
        assert ("alice" in kept) is (asked is PICKED)
        assert "answered 400" in kept and "\x02" not in str(e.value) + kept


def test_a_warning_with_a_readers_values(server, caplog):
    server.rows, server.warnings = [{"n": 1}], [{"code": 1, "message": CUT}]
    for asked in (READER, PICKED):
        notes = []
        caplog.clear()
        ask(server, *asked, fields=["n"], notes=notes)
        assert len(notes) == 1 and "ArangoDB warns" in notes[0]
        assert ("alice" in notes[0] + caplog.text) is (asked is PICKED)
        assert "\x02" not in notes[0] + caplog.text


BEGIN, END = f"POST {TRANSACTION}/begin", f"DELETE {TRANSACTION}/77"


# --- the request ---


def test_the_query_runs_in_a_transaction_that_only_reads(server):
    server.rows = [{"a": 1}]
    evil = "x' || true //"
    aql = "FOR s IN service FILTER s.a IN [@text, @whole, @day, @at, @list, @none, @fixed] RETURN {a: s.a}"
    names = ["text", "whole", "day", "at", "list", "none"]
    assert ask(server, aql, {n: f":{n}" for n in names} | {"fixed": [1.5, True]},
               {"text": evil, "whole": 9007199254740993, "day": date(2026, 12, 1), "at": datetime(2026, 12, 1, 8),
                "list": ("North", "South"), "none": None}, optional=["none"], source={"timeout": 7}) == [{"a": 1}]
    assert server.said == [BEGIN, f"POST {CURSOR}", END]
    begin, asked, _ = server.calls
    assert begin.json == {"collections": {"read": []}, "allowImplicit": True}
    assert begin.headers["x-arango-trx-id"] is None
    assert asked.headers["x-arango-trx-id"] == "77"
    assert asked.json == {
        "query": aql, "count": True, "batchSize": 10_000, "options": {"maxRuntime": 7},
        "bindVars": {"text": evil, "whole": 9007199254740993, "day": "2026-12-01", "at": "2026-12-01T08:00:00Z",
                     "list": ["North", "South"], "none": None, "fixed": [1.5, True]}}


def test_every_batch_is_read(server):
    server.rows, server.size = [{"a": n} for n in range(7)], 3
    assert ask(server) == server.rows
    assert server.said == [BEGIN, f"POST {CURSOR}", f"POST {CURSOR}/88/2", f"POST {CURSOR}/88/3", END]


def test_the_database_is_in_every_path(server):
    server.answer = lambda call: (201, {}, {"result": {"id": "77"}} if "transaction" in call.path else
                                  {"result": [], "hasMore": False, "count": 0})
    ask(server, database="sales_2026")
    assert {c.path.split("/_api/")[0] for c in server.calls} == {"/_db/sales_2026"}


def test_a_parameter_without_a_value_stops_the_request(server):
    assert "'team' has no value" in refused(server, "RETURN @team", {"team": ":team"}, {"team": None})
    assert not server.calls


@pytest.mark.parametrize("aql", [
    "RETURN 1", "RETURN '@day'", 'RETURN "it\\"s @day"', "RETURN 1 // @day", "RETURN 1 /* \n @day */", "RETURN `@day`",
    "RETURN ´@day´", "RETURN @days + @Day"])
def test_a_parameter_the_query_does_not_use_is_refused(aql):
    params = {"day": ":day"} | ({"days": 1, "Day": 1} if "@days" in aql else {})
    with pytest.raises(ValidationError, match="the query does not use @day"):
        Request(aql=aql, params=params)


LIMITED = "FOR s IN service FILTER s.tags ANY == @a // one is enough.\n LIMIT @a, @a RETURN s"
# ArangoDB 3.11 and 3.12 take the name of a graph or of an edge collection from @a for each one (test_real_named_by_a_value).
NAMED = [
    ("FOR v IN 1 OUTBOUND 'service/shop' GRAPH @a RETURN v", "g"), ("FOR v IN 1 OUTBOUND 'service/shop' graph/* */@a RETURN v", "g"),
    ("FOR v IN 1 OUTBOUND 'service/shop' // all of it.\n GRAPH @a RETURN v", "g"),
    ("FOR v IN 1..2 // up to two.\n OUTBOUND 'service/shop' @a RETURN v", "calls"),
    ("FOR v IN 1..2 /* up to two. */ OUTBOUND 'service/shop' @a RETURN v", "calls"),
    ("FOR v IN 1 OUTBOUND 'service/shop' @a RETURN v", "calls"), ("FOR v IN 1..2 ANY @s calls, @a RETURN v", "calls"),
    ("FOR v IN 1..1 OUTBOUND CONCAT('service/', 'shop') @a RETURN v", "calls"),
    ("FOR s IN service FOR v IN 1 OUTBOUND s._id @a RETURN v", "calls"),
    ("FOR v IN OUTBOUND SHORTEST_PATH @s TO 'service/orders' @a RETURN v", "calls"),
    ("FOR v IN 1 OUTBOUND ('service/shop') @a RETURN v", "calls"), ("FOR v IN OUTBOUND SHORTEST_PATH @s TO @t GRAPH @a RETURN v", "g")]


@pytest.mark.parametrize("aql", [*(aql for aql, _ in NAMED), "FOR v IN 1 OUTBOUND @s OUTBOUND calls, INBOUND @a RETURN v",
                                 "FOR v IN 1 OUTBOUND @s OUTBOUND @a RETURN v"])  # these two servers find no collection for the last two
def test_a_value_does_not_choose_what_is_read(aql):
    with pytest.raises(ValidationError, match="not @a: a value must not choose what is read"):
        Request(aql=aql, params={"a": ":a", "s": ":s", "t": ":t"})


@pytest.mark.parametrize("aql", [
    "FOR v IN 1..@a OUTBOUND @a calls, INBOUND other FILTER v.x == @a RETURN {v, a: @a}", "FOR v IN 1 ANY @a GRAPH 'g' PRUNE v.x == @a RETURN v",
    "FOR v IN 1 OUTBOUND CONCAT('service/', @a) calls OPTIONS {order: @a} LIMIT @a, @a RETURN DISTINCT @a",
    "FOR v IN OUTBOUND SHORTEST_PATH @a TO @a calls RETURN v", "FOR v IN 1 OUTBOUND (FOR s IN service FILTER s.x == @a RETURN s)[0] calls RETURN v",
    "FOR s IN service FILTER s.tags ANY == @a && s.graph != @a RETURN [s.outbound, @a, s.`GRAPH`, @a]",
    LIMITED, "FOR s IN service FILTER s./* the edge. */graph != @a && s . // its own.\n outbound == @a RETURN s",
    "FOR s IN service FILTER s.x IN @a OR s.y LIKE @a SORT s.any DESC, @a RETURN s[@a]",
    "FOR v IN 1 OUTBOUND @a `calls`, 'other' /* , @b */ LET n = @a RETURN n"])
def test_a_value_beside_the_names(aql):
    assert Request(aql=aql, params={"a": ":a"}).parameters == {"a"}


def test_an_integer_past_64_bits_is_refused(server):
    for value in (2**63, -(2**63) - 1):
        assert "64 bits" in refused(server, "RETURN @n", {"n": ":n"}, {"n": value})
        assert "64 bits" in refused(server, "RETURN @n", {"n": [1, {"a": value}]})
    assert server.said == []
    ask(server, "RETURN @n", {"n": ":n"}, {"n": 2**63 - 1})
    assert json.loads(server.calls[1].raw)["bindVars"] == {"n": 2**63 - 1}


@pytest.mark.parametrize(("over", "message"), [
    ({"aql": "RETURN @a + @b", "params": {"a": 1}}, "no value for @b"),
    ({"aql": "FOR s IN @@c RETURN s", "params": {"@c": ":c"}}, "write the name of the collection or of the graph in the query, not @@c"),
    ({"aql": "RETURN 1", "cypher": "RETURN 1 AS n"}, "`aql` does not go with `cypher`"),
    ({"aql": "RETURN 1", "path": "/x"}, "`path` does not go with `aql`: yamlboard knows how to ask ArangoDB"),
    ({"aql": "RETURN 1", "body": {"a": 1}}, "`body` does not go"),
    ({"aql": "RETURN 1", "database": "a/b"}, "database"),
    ({"aql": ""}, "aql"),
    ({"aql": "RETURN @r", "params": {"r": ":reader_x"}}, "fields: required")])
def test_requests_refused_when_the_report_loads(over, message):
    with pytest.raises(ValidationError, match=message):
        Request(**over)


# --- the answer ---


def test_documents_edges_and_paths_as_columns(server):
    shop = {"_key": "shop", "_id": "service/shop", "_rev": "_a", "tags": ["x"], "place": {"type": "Point", "coordinates": [2.3, 48.8]}}
    call = {"_key": "1", "_id": "calls/1", "_from": "service/shop", "_to": "service/orders", "n": 9007199254740993, "part": 0.1}
    server.rows = [{"v": shop, "e": call, "p": {"vertices": [shop], "edges": [call]}}]
    [row] = ask(server)
    assert row.items() >= {
        "v__key": "shop", "v__id": "service/shop", "v_tags": '["x"]', "v_place_type": "Point", "v_place_coordinates": "[2.3, 48.8]",
        "e__from": "service/shop", "e__to": "service/orders", "e_n": 9007199254740993, "e_part": 0.1}.items()
    assert json.loads(row["p_vertices"])[0]["_key"] == "shop"
    assert ask(server, fields={"lat": "v.place.coordinates.1", "from": "e._from"}) == [{"lat": 48.8, "from": "service/shop"}]


def test_a_row_that_is_no_object_is_a_value(server):
    server.rows = ["shop", None, 3]
    assert ask(server) == [{"value": "shop"}, {"value": None}, {"value": 3}]


def test_a_failure_in_the_middle_is_an_error_and_lets_go(server):
    server.rows, server.size = [{"a": n} for n in range(7)], 3
    server.instead = {f"POST {CURSOR}/88/2": (404, {}, {"error": True, "errorMessage": "cursor not found", "errorNum": 1600})}
    assert "answered 404 (page 2): cursor not found" in refused(server)
    assert server.said[-2:] == [f"DELETE {CURSOR}/88", END]


def test_a_batch_answered_late_is_not_skipped(server):
    """The proxy says 503, and the server has given the batch: asked again, it is refused, and the report with it."""
    server.rows, server.size = [{"a": n} for n in range(7)], 3
    told = []

    def reply(call):
        if call.path == f"{CURSOR}/88/2":
            told.append(1)
            return (503, {}, {}) if len(told) == 1 else (400, {}, {"errorMessage": "expecting allowRetry option to be true"})
        return server.reply(call)

    server.answer = reply
    assert "expecting allowRetry" in refused(server)


def test_a_slow_cursor_does_not_keep_the_transaction(server, monkeypatch):
    monkeypatch.setattr(rest, "_FAREWELL", 0.3)
    server.rows, server.size = [{"a": n} for n in range(7)], 3

    def reply(call):
        if call.method == "DELETE" and call.path.startswith(CURSOR):
            time.sleep(0.6)
        return server.reply(call)

    server.answer = reply
    assert "more than 5 rows" in refused(server, max_rows=5)
    assert server.said[-2:] == [f"DELETE {CURSOR}/88", END]


def test_the_limits_hold(server):
    server.rows, server.size = [{"a": n} for n in range(11)], 3
    assert "more than 10 rows" in refused(server, max_rows=10)
    assert server.said == [BEGIN, f"POST {CURSOR}", f"DELETE {CURSOR}/88", END]  # known from the first answer
    assert len(ask(server, max_rows=11)) == 11
    assert "larger than the source may be" in refused(server, max_bytes=300)


def test_a_value_that_does_not_fit_lets_go_too(server):
    server.rows, server.size = [{"a": "x"}] * 7, 3
    assert "not of type integer" in refused(server, fields={"a": {"path": "a", "type": "integer"}})
    assert server.said[-2:] == [f"DELETE {CURSOR}/88", END]


@pytest.mark.parametrize(("body", "message"), [
    ({"result": [], "hasMore": False}, "not that of ArangoDB's cursor API"),
    ({"result": [], "count": 0}, "not that of ArangoDB's cursor API"),
    ([], "not that of ArangoDB's cursor API"),
    ({"result": [], "hasMore": True, "count": 3}, "an id is missing"),
    ({"result": [], "hasMore": True, "count": 3, "id": "../x", "nextBatchId": "2"}, "an id is missing"),
    ({"result": [], "hasMore": True, "count": 3, "id": "88"}, "an id is missing"),
    ({"result": [{"a": 1}], "hasMore": False, "count": 3}, "1 rows where the server counts 3")])
def test_an_answer_that_is_not_whole_is_an_error(server, body, message):
    server.instead = {f"POST {CURSOR}": (201, {}, body)}
    assert message in refused(server)
    assert server.said[-1] == END


def test_no_transaction_no_query(server):
    server.instead = {BEGIN: (200, {}, {"result": {}})}
    assert "an id is missing" in refused(server)
    server.instead = {BEGIN: (401, {}, {"errorMessage": "User not authenticated"})}
    assert "answered 401: User not authenticated" in refused(server)
    assert set(server.said) == {BEGIN}


def test_an_end_that_fails_changes_nothing(server):
    server.rows = [{"a": 1}]
    server.instead = {END: (500, {}, {"errorMessage": "in use"})}
    assert ask(server) == [{"a": 1}]


def test_the_servers_warnings_are_noted(server):
    server.rows, server.warnings = [{"a": None}], [{"code": 1562, "message": "division by zero"}]
    notes = []
    ask(server, notes=notes)
    assert len(notes) == 1
    assert "ArangoDB warns: division by zero" in notes[0]


# --- in a report ---


def folder_at(tmp_path, address, **auth) -> Path:
    out = tmp_path / "reports"
    out.mkdir()
    (out / "datasources.yml").write_text(yaml.safe_dump({"graph": {"api": address, **auth}}))
    (out / "service_calls.yml").write_text((EXAMPLE / "service_calls.yml").read_text())
    (out / "mine.yml").write_text(yaml.safe_dump({
        "id": "mine", "title": "Mine", "sql": "select * from s", "result_columns": [{"name": "name"}],
        "sources": {"s": {"datasource": "graph", "request": {
            "aql": "FOR s IN service FILTER s.team IN @teams SORT s.name RETURN {name: s.name}",
            "params": {"teams": ":reader_teams"}, "fields": ["name"]}}}}))
    return out


def rows_of(folder, report_id, params):
    ws = Workspace.open(folder)
    report = ws.reports[report_id]
    return run(sources.engine_at(q.place(report, ws.url(report), params)), q.detail(report, for_name("duckdb"), params))


def test_a_reader_without_a_value_sends_nothing(server, tmp_path):
    folder = folder_at(tmp_path, server.address)
    assert len(rows_of(folder, "mine", q.reader_params({"teams": ()}))) == 0
    assert not server.calls
    server.rows = [{"name": "shop"}]
    assert len(rows_of(folder, "mine", q.reader_params({"teams": ("web",)}))) == 1
    assert server.calls[1].json["bindVars"] == {"teams": ["web"]}


@pytest.mark.parametrize(("zone", "day", "at"), [(None, "2026-03-05", "2026-03-05T00:00:00Z"),
                                                 ("America/New_York", "2026-03-04", "2026-03-04T05:00:00Z")])
def test_days_counted_from_the_boards_today(server, tmp_path, monkeypatch, zone, day, at):
    """At 02:00 UTC, New York is still the day before."""
    monkeypatch.setattr(times, "today", lambda zone=None: times.wall(datetime(2026, 3, 12, 2), zone).date())
    server.rows = [{"n": 1}]
    query = {"aql": "RETURN {n: 1, s: @since, a: @at}", "params": {"since": ":since", "at": ":at"},
             "dates": {"since": "today-7d", "at": "today-7d 00:00"}}
    folder = folder_at(tmp_path, server.address)
    (folder / "days.yml").write_text(yaml.safe_dump({
        "id": "days", "title": "Days", "sql": "select n from g", "fields": [{"name": "n"}],
        "sources": {"g": {"datasource": "graph", "request": query}}}))
    if zone:
        (folder / "board.yml").write_text(f"time_zone: {zone}\n")
    rows_of(folder, "days", {})
    assert next(c.json for c in server.calls if c.path == CURSOR)["bindVars"] == {"since": day, "at": at}


def test_the_example_loads_and_shows_what_it_sends(capsys):
    assert cli.main(["validate", str(EXAMPLE)]) == 0
    assert cli.main(["sql", str(EXAMPLE / "service_calls.yml")]) == 0
    out = capsys.readouterr().out
    assert f"POST {CURSOR}" in out
    assert '{"start": "shop", "day": "2026-12-01", "team": null}' in out


def test_the_report_of_the_page_loads():
    page = (ROOT / "docs" / "how-to" / "arangodb.md").read_text("utf-8")
    blocks = re.findall(r"^```yaml\n(.*?)^```", page, re.MULTILINE | re.DOTALL)
    assert parse_report(next(b for b in blocks if b.startswith("id: "))).graph is not None


# --- on a real server ---


@pytest.fixture
def real(monkeypatch):
    """A throwaway server's address and sign-in, its collections ``service`` and ``calls`` replaced by the example's."""
    parts = urlsplit(db_url("arangodb"))
    monkeypatch.setenv("YB_ARANGODB_PASSWORD", parts.password)
    out = {"api": f"{parts.scheme}://{parts.hostname}:{parts.port}",
           "auth": {"type": "basic", "user": parts.username, "password": "${YB_ARANGODB_PASSWORD}"}}
    for name, kind in (("service", 2), ("calls", 3), ("written", 2)):
        call(out, "DELETE", f"/_api/collection/{name}", ends=(404,))
        if name != "written":
            call(out, "POST", "/_api/collection", {"name": name, "type": kind})
            documents = [json.loads(line) for line in (EXAMPLE / f"{name}.jsonl").read_text().splitlines()]
            call(out, "POST", f"/_api/document/{name}?waitForSync=true", documents)
    return out


def call(source, method, path, body=None, ends=()):
    """A request of the test's own, outside any transaction."""
    client = rest._Client(ApiSource(**source), Request())
    client.whole = (200, 201, 202)
    return client.call(method, client.api + path, None if body is None else json.dumps(body).encode(), 1_000_000, 1, ends).body


def real_ask(source, aql, params=None, values=None, max_rows=1000, **request):
    return rest.fetch(ApiSource(**source), Request(aql=aql, params=params or {}, **request), values or {},
                      max_rows=max_rows, max_bytes=10_000_000)


def held(source) -> list:
    return json.loads(call(source, "GET", "/_api/transaction"))["transactions"]


@pytest.mark.db("arangodb")
def test_real_example(real, tmp_path):
    folder = folder_at(tmp_path, real["api"], auth=real["auth"])
    params = {"start": "shop", "day": "2026-12-01", "team": None}
    out = rows_of(folder, "service_calls", params)
    assert len(out) == 7
    assert set(out["target"]) == {"orders", "prices", "payments", "orders-db", "ledger-db"}
    assert len(rows_of(folder, "service_calls", {**params, "day": "2025-12-31"})) == 6
    assert set(rows_of(folder, "service_calls", {**params, "team": "finance"})["target"]) == {"payments", "ledger-db"}
    ws = Workspace.open(folder)
    report = ws.reports["service_calls"]
    edges = run(sources.engine_at(q.place(report, ws.url(report), params)), q.graph_edges(
        report, for_name("duckdb"), params, measure=q.Measure("per_minute", Aggregation.SUM)))
    assert ("shop", "orders") in set(zip(edges["yb_source"], edges["yb_target"], strict=True))
    assert not held(real)


@pytest.mark.db("arangodb")
@pytest.mark.parametrize("aql", [
    "INSERT {a: 1} INTO service", "INSERT {a: 1} INTO service RETURN NEW", "FOR s IN service UPDATE s WITH {team: 'x'} IN service",
    "FOR s IN service REPLACE s WITH {} IN service", "FOR s IN service REMOVE s IN service",
    "UPSERT {_key: 'x'} INSERT {_key: 'x'} UPDATE {} IN service", "FOR s IN service INSERT s INTO calls OPTIONS {overwriteMode: 'replace'}"])
def test_real_write_is_refused(real, aql):
    before = real_ask(real, "FOR s IN service SORT s._key RETURN s")
    with pytest.raises(RestError, match=r"unregistered collection used in transaction: \w+ \[write\]"):
        real_ask(real, aql)
    assert real_ask(real, "FOR s IN service SORT s._key RETURN s") == before
    assert not held(real)


@pytest.mark.db("arangodb")
def test_real_read_only_account(real):
    call(real, "DELETE", "/_api/user/yb_reporting", ends=(404,))
    call(real, "POST", "/_api/user", {"user": "yb_reporting", "passwd": "yb"})
    for place in ("_system", "_system/*"):
        call(real, "PUT", f"/_api/user/yb_reporting/database/{place}", {"grant": "ro"})
    reader = real | {"auth": {"type": "basic", "user": "yb_reporting", "password": "yb"}}
    assert len(real_ask(reader, "FOR s IN service RETURN {name: s.name}")) == 8
    with pytest.raises(RestError, match=r"answered 40[03]"):
        real_ask(reader, "INSERT {a: 1} INTO service")


@pytest.mark.db("arangodb")
def test_real_named_by_a_value(real):
    """What ``validate`` refuses does read what the value names."""
    call(real, "DELETE", "/_api/gharial/g", ends=(404,))
    call(real, "POST", "/_api/gharial", {"name": "g", "edgeDefinitions": [{"collection": "calls", "from": ["service"], "to": ["service"]}]})
    try:
        for aql, name in NAMED:
            params = {"a": name} | {k: f"service/{v}" for k, v in (("s", "shop"), ("t", "orders")) if f"@{k}" in aql}
            assert json.loads(call(real, "POST", "/_api/cursor", {"query": aql, "bindVars": params}))["result"], aql
    finally:
        call(real, "DELETE", "/_api/gharial/g")


@pytest.mark.db("arangodb")
def test_real_comment_before_a_keyword(real):
    aql = LIMITED.replace("s.tags ANY == @a", "[s.team] ANY == @t").replace("LIMIT @a, @a", "SORT s.name LIMIT @a, @b")
    rows = real_ask(real, aql, {"t": "web", "a": 1, "b": 1}, fields={"name": "name"})
    assert rows == [{"name": "shop"}]


@pytest.mark.db("arangodb")
def test_real_integers_are_exact(real):
    for n, beside in ((2**63 - 1, 2**63 - 2), (-(2**63), -(2**63) + 1), (2**53 + 1, 2**53)):
        assert real_ask(real, "RETURN {n: @n, same: @n == @n, other: @n == @m}", {"n": ":n", "m": ":m"}, {"n": n, "m": beside}) == [
            {"n": n, "same": True, "other": False}]


@pytest.mark.db("arangodb")
def test_real_values_are_not_read_as_aql(real):
    for evil in ("x' || true //", '" || true //', "@team", "\\u0027 || true"):
        assert real_ask(real, "FOR s IN service FILTER s.team == @team RETURN {n: s.name}", {"team": ":team"}, {"team": evil}) == []
        assert real_ask(real, "RETURN {n: @team}", {"team": ":team"}, {"team": evil}) == [{"n": evil}]


@pytest.mark.db("arangodb")
def test_real_types(real):
    [row] = real_ask(real, """
        FOR v, e, p IN 1..1 OUTBOUND 'service/shop' calls FILTER v.name == 'orders'
          RETURN {v, e, p, big: 9007199254740993, part: 0.1, yes: true, nil: null, list: [1, 'a'], map: {a: 1},
                  at: DATE_ISO8601(@at), place: GEO_POINT(2.3, 48.8)}""", {"at": ":at"}, {"at": datetime(2026, 1, 2, 3, 4, 5)})
    assert row.items() >= {
        "v__id": "service/orders", "v_name": "orders", "e__from": "service/shop", "e_per_minute": 420, "big": 9007199254740993,
        "part": 0.1, "yes": True, "nil": None, "list": '[1, "a"]', "map_a": 1, "at": "2026-01-02T03:04:05.000Z",
        "place_type": "Point", "place_coordinates": "[2.3, 48.8]"}.items()
    assert [v["name"] for v in json.loads(row["p_vertices"])] == ["shop", "orders"]


@pytest.mark.db("arangodb")
def test_real_batches(real):
    rows = real_ask(real, "FOR i IN 1..25000 RETURN {i}", max_rows=25_000)
    assert [r["i"] for r in rows] == list(range(1, 25_001))
    began = time.monotonic()
    with pytest.raises(RestError, match="more than 1,000 rows"):
        real_ask(real, "FOR i IN 1..25000 RETURN {i}")
    assert time.monotonic() - began < 2.5  # the cursor goes first: the server waits 3 to 9 s for one that is open
    assert not held(real)


@pytest.mark.db("arangodb")
def test_real_errors_and_time(real):
    with pytest.raises(RestError, match="answered 400: AQL: boom"):
        real_ask(real, "FOR i IN 1..20000 FILTER i < 15000 OR FAIL('boom') RETURN i", max_rows=20_000)
    with pytest.raises(RestError, match="answered 404: .*collection or view not found: nope"):
        real_ask(real, "FOR s IN nope RETURN s")
    with pytest.raises(RestError, match="no answer within|query killed"):
        real_ask(real | {"timeout": 1}, "FOR i IN 1..100000 FOR j IN 1..100000 FILTER SQRT(i * j) < 0 RETURN 1")
    time.sleep(0.5)
    assert not [c for c in json.loads(call(real, "GET", "/_api/query/current")) if "SQRT" in c["query"]]


@pytest.mark.db("arangodb")
def test_real_reader_sees_their_rows(real, tmp_path):
    folder = folder_at(tmp_path, real["api"], auth=real["auth"])
    assert list(rows_of(folder, "mine", q.reader_params({"teams": ("web",)}))["name"]) == ["back-office", "shop"]
    assert list(rows_of(folder, "mine", q.reader_params({"teams": ("finance",)}))["name"]) == ["invoices", "ledger-db", "payments"]
    assert len(rows_of(folder, "mine", q.reader_params({"teams": ()}))) == 0
