"""``rest.fetch`` against a real HTTP server on this machine: no real API is called."""

import base64
import gzip
import json
import logging
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
import tracemalloc
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import format_datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, parse_qsl, quote, quote_plus, urlsplit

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
    assert server.calls[0].json == {"n": 3, "price": 1.5, "tags": ["a", 'b"}'], "nested": [{"on": False}, "x-abc"],
                                    "null": None}
    assert b'"price": 1.50,' in server.calls[0].raw  # with its digits


@pytest.mark.parametrize("value", ["a/b", "..", ".", "\u2025", "a\uff0fb", "a\\b", "%2e%2e", "%2f", "x\n", "", None, ["a", "b"]])
def test_a_parameter_cannot_leave_its_path_segment(server, value):
    assert "parameter 'id'" in refused(server, {"path": "/users/:id/orders"}, {"id": value})
    assert server.calls == []


def test_a_path_parameter_is_encoded(server):
    get(server, {"path": "/users/:id/orders"}, {"id": "a?b#c;d é"})
    assert server.calls[0].target == "/users/a%3Fb%23c%3Bd%20%C3%A9/orders"
    get(server, {"path": "/items(:id)/x"}, {"id": 4})
    assert server.calls[1].target == "/items(4)/x"
    assert "not allowed inside" in refused(server, {"path": "/items(:id)/x"}, {"id": "4)"})


@pytest.mark.parametrize("value", ["a^ORactive=true", "a,b", "a' or 1 eq 1", "a b", "javascript:x", "a\n", "\u2474"])
def test_a_text_inside_a_longer_one_cannot_add_a_condition(server, value):
    assert "not allowed inside a longer text" in refused(server, {"query": {"q": "active=true^team=:team"}},
                                                         {"team": value})
    assert server.calls == []


def test_characters_the_author_allows_inside_a_text(server):
    request = {"query": {"q": "team=:team^emailIN:reader_email"}, "allow_in_text": " ]^"[:2], "fields": ["id"]}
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
    ({"query": {"q": ":reader_team"}}, "fields: required with :reader_team"),
    ({"body": {"q": ["a :reader_team"]}}, "fields: required with :reader_team"),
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


def test_numbers_keep_their_digits_where_the_type_says_so(server):
    long, whole = "12345678901234567.89", "123456789012345678901234567890"
    server.answer = lambda call: (200, {}, f'[{{"a": {long}, "b": {whole}, "c": 9007199254740993.0, "d": 1.50}}]'.encode())
    fields = {"text": {"path": "a", "type": "string"}, "exact": {"path": "a", "type": "decimal"},
              "about": {"path": "a", "type": "number"}, "plain": "a", "whole": {"path": "b", "type": "integer"},
              "as_text": {"path": "b", "type": "string"}, "odd": {"path": "c", "type": "integer"}, "zero": "d"}
    row, = get(server, {"fields": fields})
    assert row == {"text": long, "exact": Decimal(long), "about": float(long), "plain": float(long), "whole": int(whole),
                   "as_text": whole, "odd": 9007199254740993, "zero": 1.5}
    assert [type(row[n]) for n in ("exact", "about", "plain")] == [Decimal, float, float]


@pytest.mark.parametrize("number", ["1e999", "-1e999", "NaN", "Infinity"])
def test_a_number_that_is_not_finite_is_an_error(server, number):
    server.answer = lambda call: (200, {}, f'[{{"a": {number}}}]'.encode())
    for request in ({}, {"fields": ["a"]}, {"fields": {"a": {"path": "a", "type": "number"}}},
                    {"fields": {"a": {"path": "a", "type": "integer"}}}):
        refused(server, request)
    server.answer = lambda call: (200, {}, [{"a": number}])
    for kind in ("number", "decimal", "integer"):
        refused(server, {"fields": {"a": {"path": "a", "type": kind}}})


def test_half_a_character(server):
    for request in ({"query": {"q": ":v"}}, {"query": {"q": "a-:v"}}, {"method": "POST", "body": {"q": ":v"}},
                    {"path": "/a/:v"}):
        assert "parameter 'v'" in refused(server, request, {"v": "a\ud800"})
    assert not server.calls
    server.answer = lambda call: (200, {}, b'[{"name": "cut \\ud83d", "whole": "\\ud83d\\ude00"}]')
    assert get(server) == [{"name": "cut \ufffd", "whole": "\U0001f600"}]


@pytest.mark.parametrize("body", [b"[" * 100_000, b'{"a":' * 100_000, b'[{"a": 1e99999999999999999999}]', b"\xff\xfe[",
                                  b'[{"a": "' + b"9" * 9 + b'-99-99"}]'])
def test_no_other_error_leaves_fetch(server, body):
    server.answer = lambda call: (200, {}, body)
    for request in ({"fields": {"a": {"path": "a", "type": "date"}}}, {"fields": {"a": {"path": "a", "type": "integer"}}}):
        refused(server, request)


def test_a_millisecond_is_not_lost(server):
    at = datetime(2026, 12, 29, 8)
    for ms in range(0, 1000, 37):
        get(server, {"query": {"at": ":at"}, "timestamps": "epoch_ms"}, {"at": at + timedelta(milliseconds=ms)})
        assert server.calls[-1].query["at"] == str(1798531200000 + ms)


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
    (7, {}, 2), (3, {"total": "total"}, 3), (7, {"total": "total"}, 2), (3, {"total_header": "X-Total-Count"}, 3)])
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

    server.answer = capped  # two rows whatever is asked for
    assert get(server, {"paging": {"type": "offset", "size": 3}}) == ROWS
    assert [c.query["offset"] for c in server.calls] == ["0", "2", "4", "6", "7"]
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
    ({"type": "offset", "size": 1, "max_pages": 5}, "more than 5 pages"),
    ({"type": "page", "max_pages": 5}, "more than 5 pages"),
    ({"type": "offset", "size": 1, "max_pages": 5, "total": "huge"}, "more than 5 pages"),
])
def test_paging_that_never_ends(server, paging, message):
    server.answer = lambda call: (200, {"Link": '</a?page=2>; rel="next"'}, {
        "rows": [{"id": len(server.calls)}], "next": "same", "link": "/a?page=2", "counter": len(server.calls),
        "huge": 10**9})
    assert message in refused(server, {"path": "/a", "records": "rows", "paging": paging})
    assert len(server.calls) <= 5


@pytest.mark.parametrize("paging", [
    {"type": "offset", "size": 7}, {"type": "offset", "size": 7, "total": "total"}, {"type": "page"},
    {"type": "page", "size": 7, "total": "total"}, {"type": "cursor", "cursor": "counter"}])
def test_an_api_that_ignores_the_paging_values(server, paging):
    # Rows that are the same in the chosen columns only are different rows.
    server.answer = lambda call: (200, {}, {"rows": ROWS, "total": 21, "counter": len(server.calls)})
    assert "pages 1 and 2 hold the same rows" in refused(server, {"records": "rows", "paging": paging})
    server.answer = lambda call: (200, {}, {"rows": [{"id": len(server.calls), "a": 1}], "counter": len(server.calls)}
                                  if len(server.calls) < 4 else {"rows": []})
    server.calls.clear()
    if "total" not in paging and paging.get("size") is None:
        assert get(server, {"records": "rows", "fields": ["a"], "paging": paging}) == [{"a": 1}] * 3


@pytest.mark.parametrize("paging", [{"type": "offset", "size": 3}, {"type": "page", "size": 3}])
def test_a_total_that_is_not_the_number_of_rows(server, paging):
    paging = {**paging, "total": "total"}

    def answer(total):
        def paged(call):
            start = int(call.query["offset"]) if "offset" in call.query else 3 * int(call.query["page"]) - 3
            rows = ROWS[start:start + 3]
            return 200, {}, {"rows": rows, "total": len(rows) if total is None else total}
        return paged

    server.answer = answer(None)  # the page's own count
    message = refused(server, {"records": "rows", "paging": paging})
    assert "there are more after them" in message or "rows where the API counts" in message
    server.answer = answer(2)
    assert "3 rows where the API counts 2" in refused(server, {"records": "rows", "paging": paging})
    server.answer = answer(5)
    assert "6 rows where the API counts 5" in refused(server, {"records": "rows", "paging": paging})


def test_a_total_that_changes_while_the_pages_are_read(server):
    totals = iter([7, 6])
    server.answer = lambda call: (200, {}, {"rows": by_offset(call)[2]["rows"], "total": next(totals)})
    assert "went from 7 to 6" in refused(server, {"records": "rows", "paging": {
        "type": "offset", "size": 3, "total": "total"}})


def test_a_page_past_the_end_that_is_not_found(server):
    server.answer = lambda call: by_offset(call) if call.query["offset"] == "0" else (404, {}, {})
    assert get(server, {"records": "rows", "paging": {"type": "offset", "size": 7, "total": "total"}}) == ROWS


def numbered(n, past, *, clamps=False, total=None):
    """An API of ``n`` rows by pages of 3 that answers ``past`` after the last one, or gives the last one again."""
    def answer(call):
        page = int(call.query["page"]) if "page" in call.query else int(call.query["offset"]) // 3 + 1
        last = max(1, -(-n // 3))
        if page > last and not clamps:
            return past
        page = min(page, last)
        return 200, {}, {"rows": ROWS[page * 3 - 3:min(n, page * 3)], "total": n if total is None else total}
    return answer


BY_PAGE = {"type": "page", "size": 3, "size_param": "n", "total": "total"}


@pytest.mark.parametrize("n", [0, 1, 3, 4, 6])
@pytest.mark.parametrize("past", [(s, {}, {"message": "no such page"}) for s in (200, 400, 404, 416, 422)])
def test_a_list_that_shrinks_to_a_page_is_still_whole(server, n, past):
    server.answer = numbered(n, past)
    paging = {**BY_PAGE, "max_pages": max(1, -(-n // 3))}  # the check after the last page is not a page
    assert get(server, {"records": "rows", "paging": paging}) == ROWS[:n]


@pytest.mark.parametrize("status", [401, 403, 408, 429, 500, 503])
def test_an_error_after_the_last_page_that_is_not_the_end(server, status):
    server.answer = numbered(2, (status, {"Retry-After": "0"}, {}))
    assert f"answered {status}" in refused(server, {"records": "rows", "paging": BY_PAGE})


@pytest.mark.parametrize("paging", [BY_PAGE, {"type": "offset", "size": 3, "total": "total"}])
def test_an_api_that_gives_its_last_page_again(server, paging):
    server.answer = numbered(2, None, clamps=True)
    notes = []
    assert fetch(ApiSource(api=server.address), Request(records="rows", paging=paging), {}, max_rows=99, max_bytes=9999,
                 notes=notes) == ROWS[:2]
    assert len(notes) == 1 and "the same 2 rows again" in notes[0]
    for n in (3, 6):  # the last page is full: the rows read are those the total counts
        server.answer = numbered(n, None, clamps=True)
        notes.clear()
        assert fetch(ApiSource(api=server.address), Request(records="rows", paging=paging), {}, max_rows=99,
                     max_bytes=9999, notes=notes) == ROWS[:n]
        assert len(notes) == 1 and "the same 3 rows again" in notes[0] and "ignores the paging values" in notes[0]


def test_a_last_page_given_again_with_rows_missing_is_an_error(server):
    paging = {"type": "offset", "size": 3, "total": "total", "hidden_rows": True}

    def answer(call):  # the first page lacks a row the account may not read, the last one comes again
        start = min(int(call.query["offset"]), 3)
        return 200, {}, {"rows": ROWS[:2] if start == 0 else ROWS[3:6], "total": 6}

    server.answer = answer
    message = refused(server, {"records": "rows", "paging": paging})
    assert "hold the same 3 rows" in message and "another `size`" in message


def test_a_list_of_one_page_ended_by_an_error_is_told(server):
    server.answer = numbered(3, (400, {}, {"message": "too deep"}))
    notes = []
    assert fetch(ApiSource(api=server.address), Request(records="rows", paging=BY_PAGE), {}, max_rows=99,
                 max_bytes=9999, notes=notes) == ROWS[:3]
    assert len(notes) == 1 and "answered 400" in notes[0] and "3 rows" in notes[0]


@pytest.mark.parametrize("paging", [BY_PAGE, {"type": "offset", "size": 3, "total": "total"}])
def test_a_total_that_stops_at_a_ceiling(server, paging):
    server.answer = numbered(7, None, total=6)
    message = refused(server, {"records": "rows", "paging": paging})
    assert "the API counts 6 rows, yet there are more after them" in message
    # one that also refuses to go further cannot be told from a list that ends there: the author is told
    server.answer = lambda call: numbered(7, None, total=6)(call) if int(
        call.query.get("page", 0)) < 3 and int(call.query.get("offset", 0)) < 6 else (400, {}, {"message": "too deep"})
    notes = []
    fetch(ApiSource(api=server.address), Request(records="rows", paging=paging), {}, max_rows=99, max_bytes=9999,
          notes=notes)
    assert len(notes) == 1 and "answered 400" in notes[0] and "6 rows" in notes[0]


@pytest.mark.parametrize("n", [2, 3, 4, 6])
def test_without_a_total_a_page_not_found_is_the_end(server, n):
    paging = {k: v for k, v in BY_PAGE.items() if k != "total"}
    server.answer = numbered(n, (404, {}, {"detail": "Invalid page."}))
    notes = []
    assert fetch(ApiSource(api=server.address), Request(records="rows", paging=paging), {}, max_rows=99, max_bytes=9999,
                 notes=notes) == ROWS[:n]
    assert bool(notes) == (n < 3)  # no full page came before: the paging may be what is wrong
    server.answer = numbered(n, (400, {}, {}))
    assert "answered 400" in refused(server, {"records": "rows", "paging": paging})
    server.answer = lambda call: (404, {}, {})
    assert "answered 404" in refused(server, {"records": "rows", "paging": paging})


def test_a_cap_is_found_after_a_first_probe_that_found_nothing(server):
    """Every row from the first probe on is hidden: the next short page is probed too."""
    many = [{"id": i} for i in range(40)]
    hidden = set(range(5, 20))

    def capped(call):
        start = int(call.query["offset"])
        return 200, {}, {"rows": [r for r in many[start:start + 5] if r["id"] not in hidden], "total": 40}

    server.answer = capped
    assert "at most 5 rows a page" in refused(server, {"records": "rows", "paging": {
        "type": "offset", "size": 10, "total": "total", "hidden_rows": True}})


def test_a_row_edited_behind_hidden_rows_is_a_cause_the_error_names(server):
    many = [{"id": i, "at": 0} for i in range(25)]

    def edited(call):
        start = int(call.query["offset"])
        rows = [{**r, "at": len(server.calls) if r["id"] == 15 else 0} for r in many[start:start + 10] if r["id"] % 10]
        return 200, {}, {"rows": rows, "total": 25}

    server.answer = edited
    assert "a row changed while the pages were read: try again" in refused(server, {"records": "rows", "paging": {
        "type": "offset", "size": 10, "total": "total", "hidden_rows": True}})


def test_a_cap_is_found_behind_hidden_rows(server):
    def capped(call):
        start = int(call.query["offset"])
        return 200, {}, {"rows": ROWS[start:start + 2], "total": 7}

    server.answer = capped
    assert "at most 2 rows a page" in refused(server, {"records": "rows", "paging": {
        "type": "offset", "size": 4, "total": "total", "hidden_rows": True}})


def test_a_page_number_with_pages_shorter_than_asked_for(server):
    def capped(call):
        start = 2 * int(call.query["page"]) - 2
        return 200, {}, ROWS[start:start + 2]

    server.answer = capped
    assert "rows may be missing" in refused(server, {"paging": {"type": "page", "size_param": "n", "size": 3}})


@pytest.mark.parametrize(("paging", "trace", "headers"), [
    ({"type": "next_link", "path": "links.next"}, {"links": {"next": None}}, {}),
    ({"type": "cursor", "cursor": "meta.next"}, {"meta": {"next": None}}, {}),
    ({"type": "link_header"}, {}, {"Link": '</a?page=1>; rel="last"'})])
def test_a_first_page_that_says_nothing_of_a_next_one(server, caplog, paging, trace, headers):
    source = ApiSource(api=server.address)

    def ask(**extra):
        notes = []
        rows = fetch(source, Request(records="rows", paging={**paging, **extra}), {}, max_rows=99, max_bytes=9999,
                     notes=notes)
        assert rows == ROWS
        return notes

    server.answer = lambda call: (200, {}, {"rows": ROWS})
    for extra in ({}, {"size": 8}):
        notes = ask(**extra)
        assert len(notes) == 1 and "Check `paging`" in notes[0] and notes[0] in caplog.text
        assert (paging.get("path") or paging.get("cursor") or "Link header") in notes[0]
    with pytest.raises(RestError, match="the first page is full"):
        ask(size=7)
    server.answer = lambda call: (200, headers, {"rows": ROWS, **trace})  # it says there is none
    assert ask() == ask(size=7) == []


def test_a_next_page_without_paging_is_told(server):
    server.answer = lambda call: (200, {"Link": '</a?page=2>; rel="next"'}, ROWS)
    notes = []
    fetch(ApiSource(api=server.address), Request(), {}, max_rows=99, max_bytes=9999, notes=notes)
    assert "only the first page is read" in notes[0]


def test_a_column_no_row_has_is_told(server):
    server.answer = lambda call: (200, {}, ROWS)
    notes = []
    fetch(ApiSource(api=server.address), Request(fields=["id", "nmae"]), {}, max_rows=99, max_bytes=9999, notes=notes)
    assert len(notes) == 1 and "'nmae'" in notes[0]


@pytest.mark.parametrize("value", ["<" * 60_000, "<a>" + ";x" * 30_000, "<a>;x" + " " * 60_000 + "=", "<a>;" * 15_000])
def test_a_long_link_header_takes_no_time(server, value):
    server.answer = lambda call: (200, {"Link": value}, ROWS)
    start = time.monotonic()
    assert "Link header is over" in refused(server, {"paging": {"type": "link_header"}})
    with pytest.raises(RestError):
        rest._next_in_header([value])
    rest._next_in_header([value[:16_000]])
    assert time.monotonic() - start < 1


def test_pages_the_api_does_not_page(server):
    server.answer = lambda call: (200, {}, ROWS)
    assert "7 rows where 3 were asked for" in refused(server, {"paging": {"type": "offset", "size": 3}})


def test_a_failing_page_is_an_error_not_the_end(server):
    server.answer = lambda call: (500, {}, {"error": "boom"}) if call.query["offset"] == "3" else by_offset(call)
    assert "answered 500 (page 2): boom" in refused(server, {"records": "rows",
                                                             "paging": {"type": "offset", "size": 3}})


def test_a_column_name_has_a_length(server):
    server.answer = lambda call: (200, {}, {"k" * 200_000: {f"c{i}": 1 for i in range(1000)}})
    tracemalloc.start()
    try:
        assert "a column's name is over 1,000 characters" in refused(server)
        assert tracemalloc.get_traced_memory()[1] < 20_000_000
    finally:
        tracemalloc.stop()
    # each row makes the same long names: they are kept once
    server.answer = lambda call: (200, {}, [{"k" * 900: {f"c{i}": 1 for i in range(100)}}] * 300)
    tracemalloc.start()
    try:
        assert len(get(server)) == 300
        assert tracemalloc.get_traced_memory()[1] < 20_000_000
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("body", [
    b'[{"a": "x\xed\xa0\x80"}]', '[{"a": "x\\ud800"}]'.encode("utf-16"), '[{"a": "x\\ud800"}]'.encode("utf-32"),
    b'[{"a": "x\\uD800"}]'])
def test_half_a_character_however_it_is_sent(server, body):
    server.answer = lambda call: (200, {}, body)
    text = get(server)[0]["a"]
    assert text.startswith("x\ufffd") and text.encode()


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
    server.answer = lambda call: (time.sleep(0.1), (200, {}, {"rows": [len(server.calls)], "n": len(server.calls)}))[1]
    message = refused(server, {"records": "rows", "paging": {"type": "cursor", "cursor": "n"}}, total_timeout=0.4)
    assert "0.4 s" in message or "no answer within" in message
    assert time.monotonic() - start < 4


HEAD = b"HTTP/1.1 200 OK\r\n"
CHUNKED = HEAD + b"Content-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"


@pytest.fixture
def slow():
    """The address of a server that sends ``first``, then ``again`` until the client goes, a piece each 0.05 s."""
    listening = []

    def start(first: bytes, again: bytes) -> str:
        listener = socket.create_server(("127.0.0.1", 0))
        listening.append(listener)

        def serve(connection):
            with connection:
                try:
                    connection.recv(65_536)
                    connection.sendall(first)
                    while True:
                        connection.sendall(again)
                        time.sleep(0.05)
                except OSError:
                    pass

        def accept():
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                threading.Thread(target=serve, args=(connection,), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        return f"127.0.0.1:{listener.getsockname()[1]}"

    yield start
    for listener in listening:
        listener.shutdown(socket.SHUT_RDWR)
        listener.close()


SLOW = {"status": (b"", b"H"), "header": (HEAD, b"X"), "headers": (HEAD, b"X: y\r\n"),
        "continue": (b"", b"HTTP/1.1 100 Continue\r\n\r\n"), "chunk": (CHUNKED, b"0"),
        "extension": (CHUNKED + b"1;", b"x"), "trailers": (CHUNKED + b"2\r\n[]\r\n0\r\n", b"X: y\r\n"),
        "body": (HEAD + b"Content-Length: 9999\r\n\r\n", b" "),
        "handshake": (b"\x16\x03\x03\x40\x00", b"\x02")}  # a TLS record that is never whole


@pytest.mark.parametrize("part", SLOW)
def test_a_slow_server_does_not_outlast_the_timeout(slow, part):
    scheme = "https" if part == "handshake" else "http"
    source = ApiSource(api=f"{scheme}://{slow(*SLOW[part])}", timeout=0.3)
    start = time.monotonic()
    with pytest.raises(RestError, match=r"no answer within 0\.3 s"):
        fetch(source, Request(), {}, max_rows=9, max_bytes=99_999)
    assert time.monotonic() - start < 1


def test_a_slow_proxy_does_not_outlast_the_timeout(slow, monkeypatch):
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    for name in ("https_proxy", "HTTPS_PROXY"):
        monkeypatch.setenv(name, "http://" + slow(HEAD, b"X: y\r\n"))
    start = time.monotonic()
    with pytest.raises(RestError, match="no answer within"):
        fetch(ApiSource(api="https://api.example.com", timeout=0.3), Request(), {}, max_rows=9, max_bytes=999)
    assert time.monotonic() - start < 1


def test_a_silent_handshake_behind_a_slow_proxy_does_not_double_the_timeout(monkeypatch):
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        for name in ("https_proxy", "HTTPS_PROXY"):
            monkeypatch.setenv(name, f"http://127.0.0.1:{listener.getsockname()[1]}")

        def proxy():
            connection, _ = listener.accept()
            with connection:
                connection.recv(65_536)
                time.sleep(0.8)
                connection.sendall(b"HTTP/1.1 200 ok\r\n\r\n")
                time.sleep(2)

        threading.Thread(target=proxy, daemon=True).start()
        start = time.monotonic()
        with pytest.raises(RestError, match="no answer within"):
            fetch(ApiSource(api="https://api.example.com", timeout=1), Request(), {}, max_rows=9, max_bytes=999)
        assert time.monotonic() - start < 1.4


def test_a_slow_sign_in_holds_no_request_over_its_time(slow):
    auth = {"type": "oauth2", "token_url": f"http://{slow(HEAD, b'X')}/token", "client_id": "a", "client_secret": SECRET}
    source = ApiSource(api="http://127.0.0.1:1", auth=auth, total_timeout=0.4)
    took = []

    def ask():
        start = time.monotonic()
        with pytest.raises(RestError):
            fetch(source, Request(), {}, max_rows=9, max_bytes=99)
        took.append(time.monotonic() - start)

    threads = [threading.Thread(target=ask) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(took) == 5 and max(took) < 1.2


def test_too_many_values_are_an_error_before_they_fill_the_memory(server, monkeypatch):
    monkeypatch.setattr(rest, "MAX_CELLS", 40)
    server.answer = lambda call: (200, {}, [{f"k{n}": 1} for n in range(7)])
    assert "more than 40 values" in refused(server)
    assert "more than 40 values" in refused(server, {"fields": [f"k{n}" for n in range(6)]})
    assert len(get(server, {"fields": ["k1", "k2"]})) == 7


@pytest.mark.parametrize("body", [b"[" + b"{}," * 60 + b"{}]", b"[" + b"[]," * 60 + b"[]]", b'{"r":[' + b"1," * 120 + b"1]}"])
def test_an_answer_of_too_many_values_is_refused_before_it_is_parsed(server, monkeypatch, body):
    monkeypatch.setattr(rest, "MAX_MARKS", 100)
    parse = json.loads
    monkeypatch.setattr(json, "loads", lambda *a, **k: pytest.fail("parsed") if "parse_float" in k else parse(*a, **k))
    server.answer = lambda call: (200, {}, body)
    assert "more than 100 values" in refused(server)


@pytest.mark.parametrize("name", ['"k%d":1', '"k%d" : 1', '"k%d\\"":1', '"\\\\k%d\\\\"\\n:1'.replace("\\n", "\n")])
def test_an_object_of_too_many_names_is_refused_before_it_is_parsed(server, monkeypatch, name):
    monkeypatch.setattr(rest, "MAX_KEYS", 100)
    body = ",".join(name % n for n in range(101))
    server.answer = lambda call: (200, {}, f'{{"r":[],"m":{{{body}}}}}'.encode())
    assert "more than 100 different names" in refused(server, {"records": "r"})
    server.answer = lambda call: (200, {}, [{"a": n, "b": "2026-12-01T00:00:00Z"} for n in range(200)])
    assert len(get(server)) == 200  # the same names in each row


def test_a_part_of_the_answer_is_refused(server):
    server.answer = lambda call: (206, {"Content-Range": "bytes 0-9/99"}, ROWS)
    assert "answered 206" in refused(server)
    server.answer = lambda call: (202, {}, {"status": "queued"})
    assert "answered 202" in refused(server)


def test_a_host_name_that_is_not_ascii_goes_through_a_proxy(server, monkeypatch):
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("http_proxy", server.address)
    server.answer = lambda call: (200, {}, ROWS)
    source = ApiSource(api="http://bücher.example", allow_http=True)
    fetch(source, Request(path="/a"), {}, max_rows=99, max_bytes=9999)
    assert server.calls[0].target == "http://xn--bcher-kva.example/a"
    assert server.calls[0].headers["Host"] == "xn--bcher-kva.example"
    with pytest.raises(ValidationError, match="xn--"):
        ApiSource(api="https://straße.example")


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
    assert "GET /a/:who on 127.0.0.1" in caplog.text and "7 rows, 1 requests" in caplog.text
    assert not [f for f in (*forms, "other-secret", "ann@example.com") if f in caplog.text]
    made = ApiSource(api=server.address, **source)
    assert SECRET not in repr(made) + str(made) + made.model_dump_json() and "other-secret" not in repr(made)


@pytest.mark.parametrize("api, value", [
    ("${U}", "{full}/hook/Sup3r%20S3cret%2BTok"), ("http://${U}", "{host}/hook/Sup3r%20S3cret%2BTok/"),
    ("${U}/v1", "{full}/hook/Sup3r%20S3cret%2BTok"), ("${U}/hook/${T}/v1", "{full}")])
@pytest.mark.parametrize("where", ["api", "token_url"])
def test_a_variable_that_holds_more_than_the_host_keeps_its_path_secret(server, monkeypatch, api, value, where):
    monkeypatch.setenv("U", value.format(full=server.address, host=server.address.partition("://")[2]))
    monkeypatch.setenv("T", "Sup3r%20S3cret%2BTok")
    hidden = ("Sup3r%20S3cret%2BTok", "Sup3r%20S3cret%2bTok", "Sup3r S3cret+Tok", "Sup3r+S3cret%2BTok")
    server.answer = lambda call: (404, {}, {"message": " ".join(["no", call.path, *hidden, *("/hook/" + h for h in hidden)])})
    source = {"api": api} if where == "api" else {"api": server.address, "auth": {
        "type": "oauth2", "token_url": api, "client_id": "ann", "client_secret": "abcdefgh"}}
    with pytest.raises(RestError) as e:
        fetch(ApiSource(**source), Request(path="/x"), {}, max_rows=9, max_bytes=9999)
    assert "answered 404: no " in str(e.value) and "S3cret" not in str(e.value)


def test_a_variable_that_is_only_a_host_hides_nothing(server, monkeypatch):
    monkeypatch.setenv("U", server.address + "/")
    assert ApiSource(api="${U}").secrets == {}


@pytest.mark.parametrize("said", [
    SECRET.upper(), "S3CRET%2FTOK%2BEN%3D%3D", "s3cret%252Ftok%252Ben%253D%253D", "s3cret&#x2F;tok&#43;en&#61;&#61;",
    "s3cret\\/tok+en==", "s3cret\\u002ftok\\u002Ben==", base64.b64encode(b"Bearer " + SECRET.encode()).decode(),
    base64.urlsafe_b64encode(b"x:" + SECRET.encode()).decode()])
def test_a_secret_is_hidden_however_it_is_written(server, said):
    server.answer = lambda call: (400, {}, {"message": f"no {said} here"})
    message = refused(server, auth={"type": "bearer", "token": SECRET})
    assert re.search(r"answered 400: no \S{0,14}\*\*\*\S{0,2} here$", message) and "tok" not in message.lower()


def test_a_secret_in_a_content_type(server):
    server.answer = lambda call: (200, {"Content-Type": "text/Sup3rS3cretTok"}, b"<x")
    assert "is not JSON (text/***)" in refused(server, auth={"type": "bearer", "token": "Sup3rS3cretTok"})


def test_a_short_secret_leaves_the_apis_words_out(server):
    server.answer = lambda call: (400, {}, {"message": "bad key k7"})
    assert refused(server, {"path": "/k7s"}, auth={"type": "bearer", "token": "k7"}).endswith(
        "answered 400 (its reason holds a short setting: left out)")


@pytest.mark.parametrize("given, said", [
    ({"path": "/${V}"}, "no route v2/x"), ({"headers": {"X-Tenant": "${V}"}}, "no tenant V2")])
def test_a_short_setting_that_hides_the_reason_is_told(server, monkeypatch, given, said):
    monkeypatch.setenv("V", "v2")
    server.answer = lambda call: (400, {}, {"message": said})
    with pytest.raises(RestError) as e:
        fetch(ApiSource(api=server.address + given.get("path", ""), headers=given.get("headers", {})), Request(), {},
              max_rows=10, max_bytes=10_000)
    message = str(e.value)
    assert message.endswith("answered 400 (its reason holds a short setting: left out)") and "v2" not in message.lower()


@pytest.mark.parametrize("value, text", [
    ("\\" * 10, "\\" * 60), ("\\" * 8, "\\" * 20_000), ("'" * 12, "'" * 60), ("'" * 12, "'" * 20_000),
    ("a" + "'" * 12 + "b", "a" + "'" * 5000), ("x" + "'\"" * 10, "x" + "'\"" * 9 + "z"), ("'\"" * 10 + "z", "'\"" * 9999),
    ("\\'" * 10 + "z", "\\'" * 9999), ("a" + " + " * 12 + "b", "a" + "+ " * 9999), ("+ " * 12 + "b", "+" * 20_000),
    ("' " * 12 + "z", "' " * 9999), (" \n\t" * 12 + "z", " " * 20_000), ("/\\" * 12 + "z", "/\\\\\\" * 4000),
    ("/" * 20 + "z", "\\/" * 9999), ("/" * 20 + "z", r"\\\u002f" * 2000), ("'a" * 20 + "z", r"\\\u0027a" * 2000),
    ("\u00e9'" * 20 + "z", r"\\\u00e9\\\'" * 1500), ("\\\u00e9" * 20 + "z", r"\\\\\u00e9" * 2000),
    ("%" * 20 + "z", "%2525" * 4000), ("&" * 20 + "z", "&amp;amp;" * 2000), ("%25" * 20 + "z", "%252525" * 2500),
    ("a" * 40 + "z", "a" * 20_000)])
def test_no_value_makes_hiding_it_slow(value, text):
    # in a process of its own: a search that does not end cannot be stopped
    code = ("import json, sys, time; from yamlboard import rest; value, text = json.load(sys.stdin); "
            "start = time.process_time(); rest.hide(text, {value: '*'}); print(time.process_time() - start)")
    done = subprocess.run([sys.executable, "-c", code], input=json.dumps([value, text]), capture_output=True, text=True,
                          timeout=30, check=True)
    assert float(done.stdout) < 2


@pytest.mark.parametrize("value", [
    "a'\"b\\c", r"x\\y''z", "p`' q", "a/'/b", "\\" * 6, "''''", "\u00e9'\u00e9/\\\u00e9", "a+ b", "it's k'", "'k + '\""])
def test_a_value_of_quotes_and_backslashes_is_hidden_however_it_is_written(value):
    def in_json(text):
        return json.dumps(text)[1:-1]

    doubled = value.replace("'", "''")
    for said in (value, quote(value, safe=""), quote(quote(value, safe=""), safe=""), quote_plus(value), escape(value),
                 in_json(value), in_json(in_json(value)), in_json(value).replace("/", "\\/"), doubled, in_json(doubled),
                 quote(doubled), "".join(c if c.isalnum() and c.isascii() else f"\\u{ord(c):04x}" for c in value)):
        assert rest.hide(f"<{said}>", {value: "***"}) == "<***>", said


def test_only_what_looks_like_a_secret_is_hidden_everywhere(monkeypatch):
    def everywhere(**source):
        return {v for v, (_, always) in ApiSource(**source).secrets.items() if always}

    monkeypatch.setenv("T", "abc")
    for address in ("https://h.example.com/customers", "https://h.example.com/v2", "https://a@h.example.com",
                    "https://h.example.com/api/now/incident_table"):
        monkeypatch.setenv("U", address)
        assert everywhere(api="${U}", headers={"Accept-Language": "${T}", "Accept": "application/json"}) == set()
    monkeypatch.setenv("U", "https://h.example.com/services/T00000001/x9Kd82hsQq")
    assert {"/services/T00000001/x9Kd82hsQq", "x9Kd82hsQq"} <= everywhere(api="${U}")
    monkeypatch.setenv("T", "correct-horse")
    assert everywhere(api="https://h.example.com/${T}") == {"correct-horse"}
    monkeypatch.setenv("T", "customers")
    assert everywhere(api="https://h.example.com", headers={"X-Api-Key": "${T}"}) == {"customers"}
    assert everywhere(api="https://h.example.com", auth={"type": "bearer", "token": "${T}"}) == {"customers"}


LEFT_OUT = " (its reason holds a short value of the reader's: left out)"


@pytest.mark.parametrize("value, said, expected", [
    ("alice@corp", "no ALICE@corp or alice%40corp", ": no <reader value> or <reader value>"),
    ("O'Neil & co", "no O%27Neil+%26+co", ": no <reader value>"),
    ("O'Brien", "no O&#x27;Brien, O&#039;Brien, O&amp;#39;Brien, O&apos;Brien, 'O''Brien'", ": no " + ", ".join(
        ["<reader value>"] * 4) + ", '<reader value>'"),
    ("O'Brien", "$filter=n eq 'O%27%27Brien' or O\\'Brien", ": $filter=n eq '<reader value>' or <reader value>"),
    ("a b@corp", "p=a%2520b%2540corp or a%252520b%252540corp", ": p=<reader value> or <reader value>"),
    ("Zo\u00e9 M", "no Zoe\u0301 M, zo&eacute; m, Zo&#233;&nbsp;M, Zo\\u00E9+M", ": no " + ", ".join(["<reader value>"] * 4)),
    ("a + b + c", "a" + "+" * 5000, ": a" + "+" * 199),
    ("north", "x" * 196 + "north", ": " + "x" * 196 + "<rea"),
    ("N", "unknown region N", LEFT_OUT), ("7", "no team 7", LEFT_OUT), ("N", "bad fields", ": bad fields")])
def test_a_reader_value_the_api_quotes_is_not_shown(server, value, said, expected):
    request = {"query": {"r": ":reader_r"}, "fields": ["id"]}
    server.answer = lambda call: (400, {}, {"message": said})
    message = refused(server, request, {"reader_r": (value,)})
    assert message == f"GET / on 127.0.0.1:{server.server_port}: answered 400{expected}"


@pytest.mark.parametrize("shown", ["two  spaces-key", "two spaces-key", "two \n spaces-key"])
def test_a_secret_with_spaces_is_hidden_whatever_its_spaces(server, shown):
    auth = {"type": "basic", "user": "ann", "password": "two  spaces-key"}
    for status, body in ((403, {"message": f"no: {shown}"}), (200, {"errors": [{"message": shown}]})):
        server.answer = lambda call, status=status, body=body: (status, {}, body)
        assert "spaces-key" not in refused(server, {"graphql": "{a}"}, auth=auth)


def test_the_module_loads_without_ssl():
    """lite's Python has none, and reads the schema."""
    code = "import sys; sys.modules['ssl'] = sys.modules['_ssl'] = None; import yamlboard.rest"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)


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
