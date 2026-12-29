"""``rest.fetch`` against a real HTTP server on this machine: no real API is called."""

import base64
import gzip
import json
import logging
import re
import ssl
import threading
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, parse_qsl, urlsplit

import pytest
import yaml
from pydantic import ValidationError

from yamlboard import rest
from yamlboard.rest import ApiSource, Request, RestError, fetch

SECRET = "s3cret/tok+en=="
ROWS = [{"id": n, "name": f"row {n}"} for n in range(1, 8)]


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.calls = []
        self.answer = lambda call: (200, {}, [])
        super().__init__(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address):
        pass  # a client that gave up, as the timeouts' tests do


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _serve(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        parts = urlsplit(self.path)
        call = SimpleNamespace(method=self.command, target=self.path, path=parts.path, headers=self.headers, raw=raw,
                               query=dict(parse_qsl(parts.query, keep_blank_values=True)), handler=self)
        if (self.headers.get("Content-Type") or "").startswith("application/json"):
            call.json = json.loads(raw)
        self.server.calls.append(call)
        answer = self.server.answer(call)
        if answer is None:  # it wrote its own
            return
        status, headers, body = answer
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        for k, v in {"Content-Type": "application/json", "Content-Length": str(len(body)), **headers}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _serve


@pytest.fixture
def make_server():
    started = []

    def make():
        server = Server()
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        started.append(server)
        return server

    yield make
    for server in started:
        server.shutdown()
        server.server_close()


@pytest.fixture
def server(make_server):
    return make_server()


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """The waits between tries, not waited; and no token kept from another test."""
    waited = []
    monkeypatch.setattr(rest, "_sleep", waited.append)
    rest._TOKENS.clear()
    return waited


def get(server, request=None, params=None, *, max_rows=1000, max_bytes=1_000_000, **source):
    return fetch(ApiSource(api=server.address, **source), Request(**(request or {})), params or {},
                 max_rows=max_rows, max_bytes=max_bytes)


def refused(server, *args, **kwargs) -> str:
    with pytest.raises(RestError) as e:
        get(server, *args, **kwargs)
    return str(e.value)


# --- the request ---


def test_get_sends_the_values_encoded(server):
    server.answer = lambda call: (200, {}, {"result": ROWS[:1]})
    params = {"team": "R&D=1#é /?", "ids": ["a", "b&c=d"], "day": date(2026, 12, 1), "on": True, "n": 3}
    rows = get(server, {"path": "/api/items", "records": "result", "query": {
        "team": ":team", "id": ":ids", "since": ":day", "on": ":on", "filter": "n>:n", "fixed": 5, "at": r"8\:30"}},
        params)
    assert rows == ROWS[:1]
    call = server.calls[0]
    assert (call.method, call.path) == ("GET", "/api/items")
    assert parse_qs(urlsplit(call.target).query) == {
        "team": ["R&D=1#é /?"], "id": ["a", "b&c=d"], "since": ["2026-12-01"], "on": ["true"], "filter": ["n>3"],
        "fixed": ["5"], "at": ["8:30"]}


@pytest.mark.parametrize(("style", "expected"), [
    ("iso", "2026-12-29T08:00:00Z"), ("space", "2026-12-29 08:00:00"), ("epoch", "1798531200"),
    ("epoch_ms", "1798531200000")])
def test_a_timestamp_is_written_in_utc_as_the_api_reads_it(server, style, expected):
    query = {"at": ":at", "q": "opened_at>=:at"}
    for at in (datetime(2026, 12, 29, 8), datetime(2026, 12, 29, 10, tzinfo=timezone(timedelta(hours=2)))):
        get(server, {"query": query, "timestamps": style}, {"at": at})
        assert server.calls[-1].query == {"at": expected, "q": f"opened_at>={expected}"}


def test_post_sends_a_json_body_with_typed_values(server):
    server.answer = lambda call: (200, {}, ROWS)
    body = {"n": ":n", "price": ":price", "tags": ":tags", "nested": [{"on": ":on"}, "x-:name"], "null": None}
    get(server, {"method": "POST", "body": body},
        {"n": 3, "price": Decimal("1.50"), "tags": ("a", 'b"}'), "on": False, "name": "abc"})
    assert server.calls[0].method == "POST"
    assert server.calls[0].json == {"n": 3, "price": "1.50", "tags": ["a", 'b"}'], "nested": [{"on": False}, "x-abc"],
                                    "null": None}


@pytest.mark.parametrize("value", ["a/b", "..", ".", "a\\b", "%2e%2e", "%2f", "x\n", "", None, ["a", "b"]])
def test_a_parameter_cannot_leave_its_path_segment(server, value):
    assert "parameter 'id'" in refused(server, {"path": "/users/:id/orders"}, {"id": value})
    assert server.calls == []


def test_a_path_parameter_is_encoded(server):
    get(server, {"path": "/users/:id/orders"}, {"id": "a?b#c;d é"})
    assert server.calls[0].target == "/users/a%3Fb%23c%3Bd%20%C3%A9/orders"
    get(server, {"path": "/items(:id)/x"}, {"id": 4})
    assert server.calls[1].target == "/items(4)/x"
    assert "not allowed inside" in refused(server, {"path": "/items(:id)/x"}, {"id": "4)"})


@pytest.mark.parametrize("value", ["a^ORactive=true", "a,b", "a' or 1 eq 1", "a b", "javascript:x", "a\n"])
def test_a_text_inside_a_longer_one_cannot_add_a_condition(server, value):
    assert "not allowed inside a longer text" in refused(server, {"query": {"q": "active=true^team=:team"}},
                                                         {"team": value})
    assert server.calls == []


def test_characters_the_author_allows_inside_a_text(server):
    request = {"query": {"q": "team=:team^emailIN:reader_email"}, "allow_in_text": " ]^"[:2]}
    get(server, request, {"team": "R and D", "reader_email": ("a.b@example.com", "c@example.com")})
    assert server.calls[0].query == {"q": "team=R and D^emailINa.b@example.com,c@example.com"}
    assert "not allowed" in refused(server, request, {"team": "a^b", "reader_email": ("x",)})


@pytest.mark.parametrize("empty", [None, "", [], (None, "")])
def test_a_parameter_without_a_value_stops_the_request_unless_optional(server, empty):
    for query in ({"owner": ":x"}, {"q": "owner=:x"}):
        assert "parameter 'x' has no value" in refused(server, {"query": query}, {"x": empty})
    assert server.calls == []
    get(server, {"query": {"owner": ":x", "a": 1}, "optional": ["x"]}, {"x": empty})
    assert server.calls[0].query == {"a": "1"}
    get(server, {"body": {"owner": ":x", "a": [":x", 1]}, "optional": ["x"]}, {"x": empty})
    assert server.calls[1].json == {"a": [1]}


def test_an_unknown_parameter_and_an_infinite_number_are_refused(server):
    assert "unknown parameter 'x'" in refused(server, {"query": {"a": ":x"}})
    assert "finite" in refused(server, {"query": {"a": ":x"}}, {"x": float("inf")})
    assert "finite" in refused(server, {"body": {"a": ":x"}}, {"x": float("nan")})


def test_the_parameters_a_request_uses():
    request = Request(path="/a/:p", query={"q": r"x=:q^at\:no", "l": [":l"]})
    assert request.parameters == {"p", "q", "l"}
    assert Request(graphql="{ a(first: 3, b:c) }", variables={"v": {"w": ":w"}}).parameters == {"w"}


@pytest.mark.parametrize(("entry", "message"), [
    ({"path": "items"}, "starts with"),
    ({"path": "/a?b=1"}, "goes in `query`"),
    ({"path": "/a/../b"}, "segment"),
    ({"path": "/a/%2E%2e/b"}, "segment"),
    ({"body": {}, "method": "GET"}, "POST"),
    ({"graphql": "{a}", "body": {}}, "not both"),
    ({"variables": {"a": 1}}, "graphql"),
    ({"query": {"a": {"b": 1}}}, "a value or a list"),
    ({"query": {"a": None}}, "without a value"),
    ({"fields": []}, "at least one"),
    ({"fields": ["a", "A"]}, "ignoring case"),
    ({"optional": ["x"], "query": {"q": "a=:x"}}, "whole value"),
    ({"optional": ["x"]}, "whole value"),
    ({"optional": ["reader_team"], "query": {"q": ":reader_team"}}, "everyone's rows"),
    ({"paging": {"type": "offset"}, "query": {"limit": 5}}, "take it out"),
    ({"paging": {"type": "offset", "offset": "a", "limit": "a"}}, "same name"),
    ({"paging": {"type": "offset", "total": "a", "total_header": "b"}}, "not both"),
    ({"paging": {"type": "page", "total": "a"}}, "`size` is needed"),
    ({"paging": {"type": "offset", "into": "body"}}, "needs a `body`"),
    ({"paging": {"type": "next_link", "path": "next"}, "body": {}}, "needs a GET"),
    ({"unknown": 1}, "not permitted"),
])
def test_a_request_that_cannot_work_is_refused_when_loaded(entry, message):
    with pytest.raises(ValidationError, match=message):
        Request(**entry)


# --- the rows ---


def test_values_are_flattened(server):
    server.answer = lambda call: (200, {}, [
        {"id": 1, "who": {"name": "Ann", "at": {"city": "Lyon"}}, "tags": ["a", {"b": 1}], "none": None, "o": {}},
        {"id": 2, "new": 1.5}])
    assert get(server) == [
        {"id": 1, "who_name": "Ann", "who_at_city": "Lyon", "tags": '["a", {"b": 1}]', "none": None, "o": None,
         "new": None},
        {"id": 2, "who_name": None, "who_at_city": None, "tags": None, "none": None, "o": None, "new": 1.5}]


@pytest.mark.parametrize("answer", [[{"a_b": 1, "a": {"b": 2}}], [{"id": 1}, {"ID": 2}]])
def test_two_columns_of_one_name_are_refused(server, answer):
    server.answer = lambda call: (200, {}, answer)
    assert "named" in refused(server)


def test_an_object_keyed_by_id_is_not_a_thousand_columns(server):
    server.answer = lambda call: (200, {}, {str(n): 1 for n in range(rest.MAX_COLUMNS + 1)})
    assert "choose them with `fields`" in refused(server)


def test_chosen_fields_and_their_types(server):
    server.answer = lambda call: (200, {}, {"data": {"items": [
        {"n": "12", "x": "1.5", "ok": "true", "day": "2026-12-29", "at": "2026-12-29 08:00:00", "who.name": "Ann",
         "l": [{"v": 7}], "obj": {"a": 1}, "s": 5},
        {"n": 3.0, "x": 2, "ok": False, "day": "2026-12-29T00:00:00Z", "at": "2026-12-29T10:00:00.123+0200",
         "who.name": None, "l": [], "obj": None, "s": ""},
        {"n": "", "x": "", "ok": "", "day": "", "at": ""}]}})
    fields = {"n": {"path": "n", "type": "integer"}, "x": {"path": "x", "type": "number"},
              "ok": {"path": "ok", "type": "boolean"}, "day": {"path": "day", "type": "date"},
              "at": {"path": "at", "type": "timestamp"}, "who": "who.name", "v": "l.0.v", "obj": "obj",
              "s": {"path": "s", "type": "string"}}
    request = {"records": "data.items", "fields": fields}
    assert get(server, request) == [
        {"n": 12, "x": 1.5, "ok": True, "day": date(2026, 12, 29), "at": datetime(2026, 12, 29, 8), "who": "Ann",
         "v": 7, "obj": '{"a": 1}', "s": "5"},
        {"n": 3, "x": 2.0, "ok": False, "day": date(2026, 12, 29), "at": datetime(2026, 12, 29, 8, 0, 0, 123000),
         "who": None, "v": None, "obj": None, "s": ""},
        dict.fromkeys(fields)]
    assert Request(**request).columns["at"] == "timestamp"
    assert Request().columns is None
    server.answer = lambda call: (200, {}, [{"a": 1, "b": 2, "c": 3}])
    assert get(server, {"fields": ["c", "a"]}) == [{"c": 3, "a": 1}]


@pytest.mark.parametrize(("kind", "value"), [
    ("integer", "1,234"), ("integer", 1.5), ("integer", True), ("number", "nan"), ("boolean", "maybe"),
    ("date", "2026-12-29T08:00:00Z"), ("date", "2026-12-29T00:00:00+02:00"), ("timestamp", 1798531200),
    ("timestamp", "2026-13-01"), ("timestamp", {"a": 1})])
def test_a_value_that_is_not_its_type_is_an_error_that_names_the_row(server, kind, value):
    server.answer = lambda call: (200, {}, [{"v": None}, {"v": value}])
    message = refused(server, {"fields": {"v": {"path": "v", "type": kind}}})
    assert f"column 'v', row 2: its value is not of type {kind}" in message


def test_where_the_rows_are(server):
    server.answer = lambda call: (200, {}, {"id": 1})
    assert get(server) == [{"id": 1}]  # an object is one row
    assert "`records: result`: nothing there" in refused(server, {"records": "result"})
    server.answer = lambda call: (200, {}, [1, "a"])
    assert get(server) == [{"value": 1}, {"value": "a"}]
    server.answer = lambda call: (200, {}, {"result": 5})
    assert "neither a list nor an object" in refused(server, {"records": "result"})
    server.answer = lambda call: (200, {}, [])
    assert get(server) == []
    server.answer = lambda call: (204, {}, b"")
    assert get(server, {"records": "result"}) == []


def test_an_answer_that_is_not_json(server):
    server.answer = lambda call: (200, {"Content-Type": "text/html"}, b"<html>sign in</html>")
    assert "not JSON (text/html)" in refused(server)
    server.answer = lambda call: (200, {}, b"[" * 100_000)
    assert "not JSON" in refused(server) or "nested" in refused(server)


def test_an_error_in_a_200_answer(server):
    server.answer = lambda call: (200, {}, {"result": ROWS, "error": {"message": "query was cut short"}})
    assert "query was cut short" in refused(server, {"records": "result", "error": "error"})
    server.answer = lambda call: (200, {}, {"result": ROWS, "error": None})
    assert len(get(server, {"records": "result", "error": "error"})) == 7


# --- paging ---


def by_offset(call):
    start, n = int(call.query["offset"]), int(call.query["limit"])
    return 200, {"X-Total-Count": "7"}, {"rows": ROWS[start:start + n], "total": 7}


@pytest.mark.parametrize(("size", "extra", "calls"), [
    (3, {}, 4),  # the last page is short: one more to be sure
    (7, {}, 2), (3, {"total": "total"}, 3), (7, {"total": "total"}, 1), (3, {"total_header": "X-Total-Count"}, 3)])
def test_offset_paging(server, size, extra, calls):
    server.answer = by_offset
    assert get(server, {"records": "rows", "paging": {"type": "offset", "size": size, **extra}}) == ROWS
    assert len(server.calls) == calls


def test_a_page_shortened_by_rights_is_not_the_end_when_the_total_is_known(server, caplog):
    hidden = {2, 3, 4, 5}  # ServiceNow counts the rows an ACL hides, and leaves them out of the page

    def answer(call):
        status, headers, body = by_offset(call)
        return status, headers, {"rows": [r for r in body["rows"] if r["id"] not in hidden]}

    server.answer = answer
    paging = {"type": "offset", "size": 2, "total_header": "X-Total-Count"}
    assert "3 rows where the API counts 7" in refused(server, {"records": "rows", "paging": paging})
    paging["hidden_rows"] = True
    assert [r["id"] for r in get(server, {"records": "rows", "paging": paging})] == [1, 6, 7]
    assert "3 rows where the API counts 7" in caplog.text


def test_an_api_that_caps_its_pages_is_noticed(server):
    def capped(call):
        start = int(call.query["offset"])
        return 200, {}, ROWS[start:start + 2]

    server.answer = capped
    assert "rows may be missing" in refused(server, {"paging": {"type": "offset", "size": 3}})
    server.answer = lambda call: (200, {}, {"rows": ROWS[:5], "total": 7})  # one page is enough by the total alone
    assert "5 rows where the API counts 7" in refused(
        server, {"records": "rows", "paging": {"type": "offset", "size": 100, "total": "total"}})


def test_a_total_that_is_not_there(server):
    server.answer = lambda call: (200, {}, ROWS[:1])
    assert "no number of rows at `X-Total-Count`" in refused(
        server, {"paging": {"type": "offset", "total_header": "X-Total-Count"}})


def test_page_paging(server):
    def answer(call):
        start = (int(call.query["p"]) - 1) * int(call.query["n"])
        return 200, {}, ROWS[start:start + int(call.query["n"])]

    server.answer = answer
    paging = {"type": "page", "page": "p", "size_param": "n", "size": 3}
    assert get(server, {"query": {"a": "b"}, "paging": paging}) == ROWS
    assert [c.query for c in server.calls] == [{"a": "b", "p": str(p), "n": "3"} for p in (1, 2, 3, 4)]


def test_paging_values_in_the_body(server):
    server.answer = lambda call: (200, {}, ROWS[call.json["offset"]:call.json["offset"] + call.json["limit"]])
    paging = {"type": "offset", "size": 4, "into": "body"}
    assert get(server, {"body": {"q": "x"}, "paging": paging}) == ROWS
    assert server.calls[1].json == {"q": "x", "offset": 4, "limit": 4}


@pytest.mark.parametrize("absolute", [True, False])
@pytest.mark.parametrize("where", ["next_link", "link_header"])
def test_next_links(server, where, absolute):
    def answer(call):
        page = int(call.query.get("page", 1))
        link = f"{server.address if absolute else ''}/items?page={page + 1}&q=a%26b c"
        rows = ROWS[(page - 1) * 3:page * 3]
        headers = {"Link": f'<{link}>;rel="next",</items?page=1>;rel="first"' if page < 3
                   else '</items?page=1>; rel="first"'}
        return 200, headers, {"rows": rows, "links": {"next": link if page < 3 else None}}

    server.answer = answer
    paging = {"type": where} | ({"path": "links.next"} if where == "next_link" else {})
    assert get(server, {"path": "/items", "records": "rows", "paging": paging},
               auth={"type": "bearer", "token": SECRET}) == ROWS
    assert server.calls[1].query == {"page": "2", "q": "a&b c"}
    assert {c.headers["Authorization"] for c in server.calls} == {f"Bearer {SECRET}"}


@pytest.mark.parametrize("header", [
    '<https://x/a,b?c=1;d>; title="rel=prev, x"; rel=next', '<https://x/1>; rel="prev", <https://x/a,b?c=1;d>; rel="Next last"'])
def test_link_header_forms(header):
    assert rest._next_in_header([header]) == "https://x/a,b?c=1;d"
    assert rest._next_in_header(['<https://x/1>; rel="nextish"']) is None


def test_cursor_paging(server):
    def answer(call):
        start = int(call.query.get("cursor", 0))
        return 200, {}, {"rows": ROWS[start:start + 3], "next": str(start + 3) if start + 3 < 7 else ""}

    server.answer = answer
    assert get(server, {"records": "rows", "paging": {"type": "cursor", "cursor": "next"}}) == ROWS
    assert [c.query for c in server.calls] == [{}, {"cursor": "3"}, {"cursor": "6"}]


@pytest.mark.parametrize(("paging", "message"), [
    ({"type": "cursor", "cursor": "next"}, "already read"),
    ({"type": "next_link", "path": "link"}, "already read"),
    ({"type": "link_header"}, "already read"),
    ({"type": "cursor", "cursor": "counter", "max_pages": 5}, "more than 5 pages"),
    ({"type": "offset", "size": 1, "max_pages": 5}, "ignore the paging values"),
    ({"type": "page", "max_pages": 5}, "ignore the paging values"),
    ({"type": "offset", "size": 1, "max_pages": 5, "total": "huge"}, "more than 5 pages"),
])
def test_paging_that_never_ends(server, paging, message):
    server.answer = lambda call: (200, {"Link": '</a?page=2>; rel="next"'}, {
        "rows": ROWS[:1], "next": "same", "link": "/a?page=2", "counter": len(server.calls), "huge": 10**9})
    assert message in refused(server, {"path": "/a", "records": "rows", "paging": paging})
    assert len(server.calls) <= 5


def test_pages_the_api_does_not_page(server):
    server.answer = lambda call: (200, {}, ROWS)
    assert "7 rows where 3 were asked for" in refused(server, {"paging": {"type": "offset", "size": 3}})


def test_a_failing_page_is_an_error_not_the_end(server):
    server.answer = lambda call: (500, {}, {"error": "boom"}) if call.query["offset"] == "3" else by_offset(call)
    assert "answered 500 (page 2): boom" in refused(server, {"records": "rows",
                                                             "paging": {"type": "offset", "size": 3}})


# --- GraphQL ---


def graph(call):
    after = int(call.json["variables"].get("after") or 0)
    return 200, {}, {"data": {"issues": {"nodes": ROWS[after:after + 3], "pageInfo": {
        "hasNextPage": after + 3 < 7, "endCursor": str(after + 3)}}}}


GRAPHQL = {"path": "/graphql", "graphql": "query($after: String, $team: String) { issues { nodes { id } } }",
           "variables": {"team": ":team"}, "records": "data.issues.nodes",
           "paging": {"type": "cursor", "param": "after", "cursor": "data.issues.pageInfo.endCursor",
                      "more": "data.issues.pageInfo.hasNextPage"}}


def test_graphql_with_variables_and_cursor_paging(server):
    server.answer = graph
    assert get(server, GRAPHQL, {"team": 'x") { secrets }'}) == ROWS
    assert [c.method for c in server.calls] == ["POST"] * 3
    assert {c.json["query"] for c in server.calls} == {GRAPHQL["graphql"]}
    assert [c.json["variables"] for c in server.calls] == [
        {"team": 'x") { secrets }'}, {"team": 'x") { secrets }', "after": "3"}, {"team": 'x") { secrets }', "after": "6"}]


def test_graphql_errors(server):
    server.answer = lambda call: (200, {}, {"data": {"issues": {"nodes": ROWS}},
                                            "errors": [{"message": "Not allowed on\nteam"}]})
    assert "reports an error: Not allowed on team" in refused(server, GRAPHQL, {"team": "a"})
    server.answer = lambda call: (400, {}, {"errors": [{"message": "Syntax error"}]})
    assert "answered 400: Syntax error" in refused(server, GRAPHQL, {"team": "a"})


def test_graphql_page_info_that_is_not_there(server):
    server.answer = lambda call: (200, {}, {"data": {"issues": {"nodes": ROWS}}})
    assert "is not true or false" in refused(server, GRAPHQL, {"team": "a"})
    server.answer = lambda call: (200, {}, {"data": {"issues": {"nodes": ROWS, "pageInfo": {"hasNextPage": True}}}})
    assert "no cursor" in refused(server, GRAPHQL, {"team": "a"})


# --- sign-in ---


def test_sign_ins_and_headers(server, monkeypatch):
    monkeypatch.setenv("TOKEN", SECRET + "\n")  # a secret read from a file
    get(server, auth={"type": "bearer", "token": "${TOKEN}"}, headers={"X-Version": "2", "accept": "application/x+json"})
    get(server, auth={"type": "api_key", "header": "X-Api-Key", "key": "${TOKEN}"})
    get(server, auth={"type": "basic", "user": "ann", "password": "pé:w"})
    get(server)
    sent = [c.headers for c in server.calls]
    assert sent[0]["Authorization"] == f"Bearer {SECRET}"
    assert (sent[0]["X-Version"], sent[0].get_all("Accept")) == ("2", ["application/x+json"])
    assert sent[1]["X-Api-Key"] == SECRET and sent[1]["Authorization"] is None
    assert base64.b64decode(sent[2]["Authorization"].removeprefix("Basic ")).decode() == "ann:pé:w"
    assert sent[3]["Authorization"] is None


@pytest.fixture
def oauth(server):
    """An API that takes the last token given, and its sign-in on the same server."""
    state = SimpleNamespace(tokens=[], forms=[], life=3600, status=200, valid=None)

    def answer(call):
        if call.path != "/token":
            ok = call.headers["Authorization"] == f"Bearer {state.valid}"
            return (200, {}, ROWS) if ok else (401, {}, {"error": {"message": "expired"}})
        state.forms.append((dict(parse_qsl(call.raw.decode())), call.headers["Authorization"]))
        if state.status != 200:
            return state.status, {"Location": "/elsewhere"}, {"error": "invalid_client",
                                                              "error_description": f"bad {SECRET}"}
        state.tokens.append(f"token-{len(state.tokens) + 1}")
        state.valid = state.tokens[-1]
        return 200, {}, {"access_token": state.valid, "token_type": "Bearer", "expires_in": state.life}

    server.answer = answer
    state.auth = {"type": "oauth2", "token_url": f"{server.address}/token", "client_id": "id",
                  "client_secret": SECRET, "scope": "read all"}
    return state


def test_oauth2_keeps_its_token_until_it_expires(server, oauth, monkeypatch):
    assert get(server, auth=oauth.auth) == get(server, auth=oauth.auth) == ROWS
    assert oauth.forms == [({"grant_type": "client_credentials", "scope": "read all", "client_id": "id",
                             "client_secret": SECRET}, None)]
    now = time.monotonic()
    monkeypatch.setattr(rest.time, "monotonic", lambda: now + 3590)
    get(server, auth=oauth.auth)
    assert len(oauth.tokens) == 2
    get(server, auth=oauth.auth | {"client_secret": "another"})  # not given the first one's token
    assert len(oauth.tokens) == 3
    assert SECRET not in repr(rest._TOKENS)


def test_oauth2_credentials_in_the_header(server, oauth):
    get(server, auth=oauth.auth | {"credentials": "header"})
    form, header = oauth.forms[0]
    assert "client_secret" not in form
    assert base64.b64decode(header.removeprefix("Basic ")) == b"id:s3cret%2Ftok%2Ben%3D%3D"


def test_oauth2_renews_once_on_401(server, oauth):
    get(server, auth=oauth.auth)
    oauth.valid = "revoked by the API"
    assert get(server, auth=oauth.auth) == ROWS
    assert len(oauth.tokens) == 2
    answer = server.answer
    server.answer = lambda call: answer(call) if call.path == "/token" else (401, {}, {})
    assert "answered 401" in refused(server, auth=oauth.auth)
    assert len(oauth.tokens) == 3


def test_oauth2_asks_for_one_token_for_requests_sent_together(server, oauth):
    threads = [threading.Thread(target=get, args=(server,), kwargs={"auth": oauth.auth}) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(oauth.tokens) == 1


@pytest.mark.parametrize("status", [400, 401, 307, 302])
def test_oauth2_refused(server, oauth, status):
    oauth.status = status
    message = refused(server, auth=oauth.auth)
    assert f"no token: the sign-in answered {status}" in message and SECRET not in message
    assert len(server.calls) == 1


@pytest.mark.parametrize("body", [b"<html>", [], {"access_token": None}, {"access_token": "a\r\nX: y"},
                                  {"access_token": "a", "token_type": "mac"}, {"access_token": "a", "expires_in": "x"}])
def test_oauth2_answer_without_a_usable_token(server, body):
    server.answer = lambda call: (200, {}, body)
    assert "no token" in refused(server, auth={"type": "oauth2", "token_url": f"{server.address}/token",
                                               "client_id": "id", "client_secret": "x"})


# --- safety ---


@pytest.mark.parametrize("url", ["http://api.example.com", "ftp://localhost", "https://", "api.example.com",
                                 "https://ann:pw12345@api.example.com", "https://a.example/?k=1", "https://a.example/#k",
                                 "http://localhost.example.com", "https://a.example\\@b.example", "https://a b",
                                 "https://a.example:port"])
def test_addresses_refused(url, monkeypatch):
    with pytest.raises(ValidationError) as e:
        ApiSource(api=url)
    assert "pw12345" not in str(e.value)
    with pytest.raises(ValidationError):
        ApiSource(api="https://a.example",
                  auth={"type": "oauth2", "token_url": url, "client_id": "a", "client_secret": "b"})
    monkeypatch.setenv("API", url)  # as written it cannot be checked: it is when a request is sent
    with pytest.raises(RestError) as e:
        fetch(ApiSource(api="${API}"), Request(), {}, max_rows=1, max_bytes=1)
    assert "pw12345" not in str(e.value)


def test_addresses_accepted():
    for url in ("https://api.example.com/v1", "http://localhost:8000", "http://127.0.0.1", "http://[::1]:80"):
        assert ApiSource(api=url).api == url
    assert ApiSource(api="http://api.example.com", allow_http=True)


@pytest.mark.parametrize("target", ["{other}/x", "//127.0.0.1:{port}/x", "https://127.0.0.1:{own}/x",
                                    "http://user@127.0.0.1:{own}/x", "http://127.0.0.1:{own}@127.0.0.1:{port}/x",
                                    "http://127.0.0.1:{own}\\@127.0.0.1:{port}/x", "http://[bad", "file:///etc/passwd"])
@pytest.mark.parametrize("how", ["redirect", "next_link", "link_header"])
def test_another_address_never_gets_the_credentials(server, make_server, target, how):
    other = make_server()
    link = target.format(other=other.address, port=other.server_port, own=server.server_port)
    server.answer = lambda call: ((302, {"Location": link}, b"") if how == "redirect" else
                                  (200, {"Link": f'<{link}>; rel="next"'}, {"rows": ROWS, "next": link}))
    paging = {"redirect": None, "next_link": {"type": "next_link", "path": "next"},
              "link_header": {"type": "link_header"}}[how]
    message = refused(server, {"records": "rows", "paging": paging}, auth={"type": "bearer", "token": SECRET})
    assert "refused" in message or "not a valid address" in message
    assert other.calls == [] and len(server.calls) == 1


def test_redirects_on_the_same_host(server):
    server.answer = lambda call: (200, {}, ROWS) if call.path == "/new" else (308, {"Location": "/new"}, b"")
    assert get(server) == ROWS
    assert get(server, {"body": {"a": 1}}) == ROWS
    assert server.calls[-1].json == {"a": 1}
    server.answer = lambda call: (302, {"Location": "/again"}, b"")
    assert "more than 5 redirects" in refused(server)
    assert "drop the request's body" in refused(server, {"body": {"a": 1}})


@pytest.mark.parametrize("header", ["Host", "content-length", "X Y", "X:Y", "X\r\nY"])
def test_headers_yamlboard_sets_are_refused(header):
    with pytest.raises(ValidationError):
        ApiSource(api="https://a.example", headers={header: "x"})
    with pytest.raises(ValidationError):
        ApiSource(api="https://a.example", auth={"type": "api_key", "header": header, "key": "x"})
    with pytest.raises(ValidationError, match="both"):
        ApiSource(api="https://a.example", headers={"authorization": "x"}, auth={"type": "bearer", "token": "x"})


def test_retries_wait_as_long_as_asked(server, waits):
    left = [(429, {"Retry-After": "7"}, {}), (503, {}, {}),
            (429, {"Retry-After": format_datetime(datetime.now(timezone.utc) - timedelta(minutes=1))}, {})]
    server.answer = lambda call: left.pop(0) if left else (200, {}, ROWS)
    assert get(server) == ROWS
    assert waits == [7, 2, 0]


def test_retries_stop(server, waits):
    server.answer = lambda call: (503, {}, {"error": {"message": "maintenance"}})
    assert "answered 503, 4 times: maintenance" in refused(server)
    assert waits == [1, 2, 4] and len(server.calls) == 4
    server.answer = lambda call: (429, {"Retry-After": "3600"}, {})
    assert "asks to wait 3600 s" in refused(server)
    assert len(server.calls) == 5 and len(waits) == 3
    server.answer = lambda call: (429, {"Retry-After": "20"}, {})
    assert "total_timeout" in refused(server, total_timeout=10)


def drip(call):
    """An answer that comes a byte at a time, each well within the timeout."""
    call.handler.send_response(200)
    call.handler.end_headers()
    try:
        for _ in range(100):
            call.handler.wfile.write(b" ")
            time.sleep(0.05)
    except OSError:
        pass


def test_timeouts(server):
    server.answer = lambda call: (time.sleep(1), (200, {}, []))[1]
    start = time.monotonic()
    assert "no answer within 0.2 s" in refused(server, timeout=0.2)
    server.answer = drip
    assert "no answer within 0.2 s" in refused(server, timeout=0.2)
    server.answer = lambda call: (time.sleep(0.1), (200, {}, {"rows": ROWS, "n": len(server.calls)}))[1]
    message = refused(server, {"records": "rows", "paging": {"type": "cursor", "cursor": "n"}}, total_timeout=0.4)
    assert "0.4 s" in message or "no answer within" in message
    assert time.monotonic() - start < 4


def test_row_and_byte_limits_are_errors(server):
    server.answer = by_offset
    request = {"records": "rows", "paging": {"type": "offset", "size": 3}}
    assert len(get(server, request, max_rows=7)) == 7
    assert "more than 6 rows" in refused(server, request, max_rows=6)
    size = sum(len(json.dumps(by_offset(SimpleNamespace(query={"offset": o, "limit": 3}))[2])) for o in (0, 3, 6, 9))
    assert len(get(server, request, max_bytes=size)) == 7
    assert "larger" in refused(server, request, max_bytes=size - 1)


def test_the_byte_limit_is_after_decompression(server):
    server.answer = lambda call: (200, {"Content-Encoding": "gzip"}, gzip.compress(json.dumps(ROWS).encode()))
    assert get(server) == ROWS
    server.answer = lambda call: (200, {"Content-Encoding": "gzip"},
                                  gzip.compress(b"[1,") + gzip.compress(b"2]"))  # two members, one file
    assert [r["value"] for r in get(server)] == [1, 2]
    bomb = gzip.compress(b" " * 50_000_000)
    assert len(bomb) < 100_000
    server.answer = lambda call: (200, {"Content-Encoding": "gzip"}, bomb)
    assert "larger" in refused(server, max_bytes=100_000)
    server.answer = lambda call: (200, {"Content-Encoding": "br"}, b"x")
    assert "not asked for" in refused(server)


def test_an_answer_that_breaks_off(server):
    server.answer = lambda call: (200, {"Content-Length": "100"}, ROWS[:1])
    assert "broke off" in refused(server)
    server.answer = lambda call: (200, {"Content-Encoding": "gzip"}, gzip.compress(b"[]")[:-4])
    assert "broke off" in refused(server)
    server.answer = lambda call: (200, {"Content-Encoding": "gzip"}, b"not gzip")
    assert "broke off" in refused(server)


def test_a_server_that_is_not_there(server):
    server.shutdown()
    server.server_close()
    assert "cannot be reached" in refused(server)


def test_a_certificate_that_is_not_trusted(server, monkeypatch):
    assert rest._tls().verify_mode is ssl.CERT_REQUIRED and rest._tls().check_hostname
    with pytest.raises(RestError, match="cannot be reached"):  # plain HTTP where TLS is expected
        fetch(ApiSource(api=server.address.replace("http:", "https:")), Request(), {}, max_rows=1, max_bytes=1)


@pytest.mark.parametrize("auth", [
    {"type": "bearer", "token": "${KEY}"}, {"type": "bearer", "token": SECRET},
    {"type": "api_key", "header": "X-Key", "key": "${KEY}"}, {"type": "basic", "user": "ann", "password": "${KEY}"}])
def test_no_secret_in_an_error_a_log_or_a_repr(server, monkeypatch, caplog, auth):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("KEY", SECRET)
    encoded = f"ann:{SECRET}" if auth["type"] == "basic" else SECRET
    forms = (SECRET, "s3cret%2Ftok%2Ben%3D%3D", base64.b64encode(encoded.encode()).decode())
    long = "x" * 190  # a cut in the middle of a secret would leave half of it
    monkeypatch.setenv("SHORT", "zq9")
    monkeypatch.setenv("SPACE", "space-token")
    forms += ("zq9", "space-token")
    source = {"auth": auth, "headers": {"X-Other": "Token other-secret", "X-Short": "${SHORT}"}}
    for status, body in ((401, {"error": {"message": f"bad {' '.join(forms)} other-secret"}}),
                         (400, {"message": long + SECRET}), (200, {"errors": [{"message": SECRET}]})):
        server.answer = lambda call, status=status, body=body: (status, {}, body)
        with pytest.raises(RestError) as e:
            fetch(ApiSource(api=server.address + "/${SPACE}/v1", **source), Request(graphql="{a}"), {}, max_rows=9,
                  max_bytes=9999)
        message = str(e.value)
        assert not [f for f in (*forms, "other-secret", SECRET[:6]) if f in message]
    server.answer = lambda call: (200, {}, ROWS)
    get(server, {"path": "/a/:who"}, {"who": "ann@example.com"}, **source)
    assert "GET /a/:who on 127.0.0.1" in caplog.text and "7 rows, 1 pages" in caplog.text
    assert not [f for f in (*forms, "other-secret", "ann@example.com") if f in caplog.text]
    made = ApiSource(api=server.address, **source)
    assert SECRET not in repr(made) + str(made) + made.model_dump_json() and "other-secret" not in repr(made)


def test_a_setting_that_is_wrong_is_named_without_its_value(server, monkeypatch):
    with pytest.raises(RestError) as e:
        ApiSource.parse("crm", {"api": "https://a.example", "auth": {"type": "bearer", "token": [SECRET]}, "tok": SECRET})
    assert "datasource 'crm': auth.bearer.token" in str(e.value) and SECRET not in str(e.value)
    monkeypatch.delenv("NOT_SET", raising=False)
    assert "NOT_SET is not set" in refused(server, auth={"type": "bearer", "token": "${NOT_SET}"})
    monkeypatch.setenv("BAD", f"{SECRET}\r\nX: y")
    message = refused(server, auth={"type": "bearer", "token": "${BAD}"})
    assert "control character" in message and SECRET not in message
    monkeypatch.setenv("BAD", " ")
    assert "is empty" in refused(server, auth={"type": "bearer", "token": "${BAD}"})


# --- the documentation's examples ---


def documented(page: str) -> tuple[dict[str, ApiSource], list[Request]]:
    """The API datasources and the requests of a page's YAML blocks, loaded as the board would."""
    text = (Path(__file__).parents[1] / "docs" / "how-to" / page).read_text(encoding="utf-8")
    blocks = [yaml.safe_load(b) for b in re.findall(r"```yaml\n(.*?)```", text, re.DOTALL)]
    apis = {name: ApiSource.parse(name, entry) for b in blocks for name, entry in b.items()
            if isinstance(entry, dict) and "api" in entry}
    requests = [Request(**s["request"]) for b in blocks for s in b.get("sources", {}).values() if "request" in s]
    return apis, requests + [Request(**b["request"]) for b in blocks if "request" in b]


@pytest.mark.parametrize("page", ["rest-api.md", "graphql.md", "servicenow.md"])
def test_the_documented_examples_load(page):
    apis, requests = documented(page)
    assert apis and requests


def test_servicenow_as_documented(server):
    """docs/how-to/servicenow.md's request, on a stand-in that answers as the Table API is documented to."""
    records = [{"number": f"INC{n}", "priority": str(n), "opened_at": f"2026-12-0{n} 08:00:00", "resolved_at": "",
                "assignment_group.name": "Network"} for n in range(1, 6)]

    def answer(call):
        q = call.query
        assert call.path == "/api/now/table/incident"
        assert q["sysparm_query"] == "opened_at>=2026-12-01 00:00:00^ORDERBYsys_id"
        start = int(q["sysparm_offset"])
        return 200, {"X-Total-Count": "5"}, {"result": records[start:start + int(q["sysparm_limit"])]}

    server.answer = answer
    request = documented("servicenow.md")[1][0]
    rows = fetch(ApiSource(api=server.address), request, {"start": datetime(2026, 12, 1)}, max_rows=9, max_bytes=9999)
    assert len(rows) == 5
    assert rows[0] == {"number": "INC1", "priority": 1, "team": "Network", "opened_at": datetime(2026, 12, 1, 8),
                       "resolved_at": None}
    assert set(server.calls[0].query["sysparm_fields"].split(",")) == {c.path for c in request.fields.values()}
