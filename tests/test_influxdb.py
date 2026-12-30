"""InfluxDB: the requests on a stand-in that answers as the real servers did (2026-12-29, InfluxDB 3 Core
3.12.4 and InfluxDB OSS 2.10.3), and the same reports on real ones when ``YAMLBOARD_TEST_INFLUXDB3_URL`` and ``_TOKEN``,
or ``YAMLBOARD_TEST_INFLUXDB2_URL`` and ``_TOKEN`` (organization ``acme``, bucket ``yamlboard_test``) are set."""

import json
import os
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from tests.test_rest import make_server, server, waits  # noqa: F401 — fixtures
from yamlboard import cli, flux, rest, sources
from yamlboard import engine as eng
from yamlboard import query as q
from yamlboard.rest import ApiSource, Request, RestError, fetch
from yamlboard.schema import Report

PAGE = (Path(__file__).parents[1] / "docs" / "how-to" / "influxdb.md").read_text("utf-8")
TOKEN = "apiv3_s3cretTokenOfTheTests"
SQL = {"database": "plant", "influx_sql": "select * from sensor where site = $site", "params": {"site": ":site"}}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    sources.forget()
    monkeypatch.setattr(eng, "_SECRETS", {})
    monkeypatch.setattr(rest, "_HELD", {})


def ask(server, request, params=None, **limits):  # noqa: F811
    source = ApiSource(api=server.address, auth={"type": "bearer", "token": TOKEN})
    return fetch(source, Request(**request), params or {}, **{"max_rows": 1000, "max_bytes": 1_000_000, **limits})


def refused(*args, **kwargs) -> str:
    with pytest.raises(RestError) as e:
        ask(*args, **kwargs)
    return str(e.value)


# --- InfluxDB 3 ---


def test_a_query_and_its_values_are_sent_apart(server):  # noqa: F811
    hostile = "x' or 1=1 --"
    server.answer = lambda call: (200, {}, [])
    assert ask(server, SQL, {"site": hostile}) == []
    call = server.calls[0]
    assert (call.method, call.target) == ("POST", "/api/v3/query_sql")
    assert call.headers["Authorization"] == f"Bearer {TOKEN}"
    assert call.json == {"db": "plant", "q": SQL["influx_sql"], "params": {"site": hostile}, "format": "json"}


def test_the_rows_as_influxdb_3_gives_them(server):  # noqa: F811
    server.answer = lambda call: (200, {}, (
        b'[{"big":18446744073709551615,"machine":"m1","ok":true,"temp":20.5,"time":"2026-01-01T00:00:00.123456789"},'
        b'{"machine":"m2","temp":21.0,"time":"2026-01-01T00:00:00.123456001"},'
        b'{"note":"2026-01-01T00:00:00","temp":null,"time":"2026-01-01T02:00:00+01:00"}]'))
    at = datetime(2026, 1, 1, 0, 0, 0, 123456)
    assert ask(server, SQL, {"site": "a"}) == [
        {"big": 18446744073709551615, "machine": "m1", "ok": True, "temp": 20.5, "time": at, "note": None},
        {"big": None, "machine": "m2", "ok": None, "temp": 21.0, "time": at, "note": None},
        {"big": None, "machine": None, "ok": None, "temp": None, "time": datetime(2026, 1, 1, 1),
         "note": "2026-01-01T00:00:00"}]
    [first, *_] = ask(server, {**SQL, "fields": {"t": {"path": "time", "type": "string"}, "time": "time"}}, {"site": "a"})
    assert first == {"t": "2026-01-01T00:00:00.123456789", "time": at} and type(first["t"]) is str


def sent(sql, params, values, **more):
    request = Request(influx_sql=sql, database="d", params=params, **more)
    body = rest._Values(request, values).body()
    return body["q"], body["params"]


def test_several_values_become_as_many_parameters():
    sql = ("select '$s', \"$s\", E'it\\'s $s' from t -- in ($s)\n/* $s */ where a in ($s) and b IN ( $s ) and $n > 1 "
           "and ($s is null or $s IS NOT NULL)")
    params = {"s": ":s", "n": ":n"}
    text, values = sent(sql, params, {"s": ("x", "y'"), "n": Decimal("1.5")})
    assert text == ("select '$s', \"$s\", E'it\\'s $s' from t -- in ($s)\n/* $s */ where a in ($s__1, $s__2) and "
                    "b IN ( $s__1, $s__2 ) and $n > 1 and ($s__1 is null or $s__1 IS NOT NULL)")
    assert values == {"s__1": "x", "s__2": "y'", "n": Decimal("1.5")}
    assert sent(sql, params, {"s": None, "n": 1}, optional=["s"]) == (sql, {"s": None, "n": 1})
    with pytest.raises(RestError, match="'s' has no value"):
        sent(sql, params, {"s": [], "n": 1})
    with pytest.raises(RestError, match=r"\$s has several values: write `in \(\$s\)`"):
        sent("select 1 where a = $s", {"s": ":s"}, {"s": ["x", "y"]})


def test_the_values_types():
    values = {"t": datetime(2026, 1, 1, 8, 0, 0, 5), "d": datetime(2026, 1, 2).date(), "b": True, "i": 3}
    assert sent("$t $d $b $i $c", {**{k: f":{k}" for k in values}, "c": 1.5}, values)[1] == {
        "t": "2026-01-01T08:00:00.000005Z", "d": "2026-01-02", "b": True, "i": 3, "c": 1.5}


@pytest.mark.parametrize("request_, message", [
    ({"influx_sql": "select 1"}, "needs a `database`"),
    ({"database": "d"}, "`database` goes with `influx_sql`"),
    ({"params": {"a": 1}}, "`params` goes with `influx_sql` or `flux`"),
    ({"influx_sql": " ", "database": "d"}, "a query"),
    ({**SQL, "path": "/x"}, "`path` does not go with `influx_sql`"),
    ({**SQL, "body": {"a": 1}}, "`body` does not go with"),
    ({**SQL, "graphql": "{a}"}, "`graphql` does not go with"),
    ({**SQL, "paging": {"type": "link_header"}}, "`paging` does not go with|needs a GET"),
    ({**SQL, "method": "GET"}, "sent by POST"),
    ({**SQL, "params": {}}, r"\$site is not in `params`"),
    ({**SQL, "params": {"site": ":site", "other": 1}}, r"\$other is not in the query"),
    ({**SQL, "influx_sql": "select 1 -- $site"}, r"\$site is not in the query"),
    ({**SQL, "params": {"site": [1]}}, "one value"),
    ({**SQL, "influx_sql": "$a__1", "params": {"a__1": 1}}, "not a name"),
    ({**SQL, "params": {"site": ":reader_site"}, "fields": ["a"]}, r"write `in \(\$site\)`"),
    ({**SQL, "influx_sql": "a in ($site) or a > $site", "params": {"site": ":reader_site"}, "fields": ["a"]}, "write `in"),
    ({**SQL, "params": {"site": "x:reader_site"}, "fields": ["a"]}, "mixes"),
    ({**SQL, "influx_sql": "a in ($site)", "params": {"site": ":reader_site"}}, "fields: required"),
])
def test_what_an_influxdb_3_request_refuses(request_, message):
    with pytest.raises(ValidationError, match=message):
        Request(**request_)


@pytest.mark.parametrize("status, body, reason", [
    (400, b"Error during planning: table 'public.iox.nothere' not found", ": Error during planning: table 'public.iox."),
    (404, b'{"error":"query error: database not found: nodb"}', ": query error: database not found: nodb"),
    (500, b"Arrow error: Cast error: Cannot cast string 'alice@corp' to value of Float64 type", "'<reader value>'"),
    (401, b'{"error": "the request was not authenticated"}', ": the request was not authenticated"),
    (400, f"no {TOKEN}\n here".encode(), ": no *** here"),
    (502, b"<html>Bad gateway</html>", "answered 502"),
    (200, b"Arrow error: too late", "the answer is not JSON")])
def test_an_error_says_influxdbs_reason(server, status, body, reason):  # noqa: F811
    server.answer = lambda call: (status, {"Content-Type": "text/plain"}, body)
    request = {**SQL, "influx_sql": "select a where s in ($site)", "params": {"site": ":reader_site"}, "fields": ["a"]}
    message = refused(server, request, {"reader_site": ("alice@corp",)})
    assert reason in message and message.startswith("POST /api/v3/query_sql on 127.0.0.1")
    assert TOKEN not in message and "alice" not in message and "html" not in message


def test_a_broken_or_a_long_answer_is_an_error(server):  # noqa: F811
    server.answer = lambda call: (200, {}, b'[{"a":1},{"a"')
    assert "not JSON" in refused(server, SQL, {"site": "a"})
    server.answer = lambda call: (200, {}, [{"a": n} for n in range(11)])
    assert "more than 10 rows" in refused(server, SQL, {"site": "a"}, max_rows=10)


def test_an_answer_that_is_no_list_of_rows_is_an_error(server):  # noqa: F811
    server.answer = lambda call: (200, {}, {"message": "try again"})
    assert "the answer is an object, not a list of rows" in refused(server, SQL, {"site": "a"})


def test_a_time_out_of_the_calendar_is_an_error(server):  # noqa: F811
    server.answer = lambda call: (200, {}, [{"time": "9999-12-31T23:59:59-05:00"}])
    assert "no date of the years 1 to 9999" in refused(server, SQL, {"site": "a"})


def test_a_long_text_of_a_flux_answer_is_read(server):  # noqa: F811
    long = "x" * 200_000
    server.answer = lambda call: (200, {"Content-Type": "text/csv"}, csv_of(
        "#datatype,string", "#group,false", "#default,", ",note", f",{long}"))
    assert ask(server, FLUX, {"site": "a"}, max_bytes=1_000_000) == [{"note": long}]


def test_the_log_has_the_query_and_no_value():
    request = Request(**SQL)
    assert rest.written(request) == ('POST /api/v3/query_sql\ndatabase = plant\nselect * from sensor where site = $site\n'
                                     '{"site": ":site"}')
    assert rest.preview(request, {"site": "é"}).endswith('$site\n{"site": "é"}')


# --- InfluxDB 2 ---

FLUX = {"org": "acme", "flux": 'from(bucket: "plant") |> filter(fn: (r) => r.site == params.site)',
        "params": {"site": ":site"}}


def csv_of(*lines) -> bytes:
    """An answer as InfluxDB writes it: CRLF, and an empty line at the end."""
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


TWO = csv_of(  # two tables of the same columns, then one of others
    "#datatype,string,long,dateTime:RFC3339,string,double,string",
    "#group,false,false,false,true,false,false",
    "#default,_result,,,,,none",
    ",result,table,_time,site,temp,note",
    ',,0,2026-01-01T00:00:00.123456789Z,lyon,20.5,"a, ""b""\r\nc"',
    ",,0,2026-01-01T00:00:00.123456001Z,lyon,,",
    ",,1,2026-01-01T01:00:00Z,paris,-1e-05,x",
    "",
    "#datatype,string,long,dateTime:RFC3339Nano,unsignedLong,boolean,duration,base64Binary",
    "#group,false,false,false,true,false,false,false",
    "#default,other,,,,,,",
    ",result,table,_time,n,ok,d,b",
    ",,2,2026-01-01T02:00:00Z,18446744073709551615,true,1h,YQ==",
    ",,2,,,false,,")


def test_a_flux_query_and_its_values_are_sent_apart(server):  # noqa: F811
    hostile = 'x" or true) //${1+1}\\'
    server.answer = lambda call: (200, {"Content-Type": "text/csv; charset=utf-8"}, b"\r\n")
    assert ask(server, FLUX, {"site": hostile}) == []
    call = server.calls[0]
    assert (call.method, call.target) == ("POST", "/api/v2/query?org=acme")
    assert call.headers["Authorization"] == f"Bearer {TOKEN}" and call.headers["Accept"] == "application/csv"
    assert call.json["query"] == FLUX["flux"] and hostile not in call.json["query"]
    assert call.json["dialect"] == {"header": True, "annotations": ["datatype", "group", "default"]}
    [option] = call.json["extern"]["body"]
    assert option["assignment"]["id"]["name"] == "params"
    assert option["assignment"]["init"]["properties"] == [{
        "type": "Property", "key": {"type": "Identifier", "name": "site"},
        "value": {"type": "StringLiteral", "value": hostile}}]
    ask(server, {"org": "acme", "flux": "buckets()"})
    assert "extern" not in server.calls[1].json


@pytest.mark.parametrize("value, node", [
    (True, {"type": "BooleanLiteral", "value": True}),
    (-2**63, {"type": "IntegerLiteral", "value": "-9223372036854775808"}),
    (Decimal("1.5"), {"type": "FloatLiteral", "value": 1.5}),
    ("${1}", {"type": "StringLiteral", "value": "${1}"}),
    (date(2026, 1, 2), {"type": "DateTimeLiteral", "value": "2026-01-02T00:00:00Z"}),
    (datetime(2026, 1, 2, 3, 0, 0, 5), {"type": "DateTimeLiteral", "value": "2026-01-02T03:00:00.000005Z"}),
    (datetime(2026, 1, 2, 3, tzinfo=timezone(timedelta(hours=1))),
     {"type": "DateTimeLiteral", "value": "2026-01-02T02:00:00Z"}),
    ([1, "a"], {"type": "ArrayExpression", "elements": [{"type": "IntegerLiteral", "value": "1"},
                                                         {"type": "StringLiteral", "value": "a"}]})])
def test_a_value_as_a_flux_literal(value, node):
    assert flux.literal(value) == node


def test_a_day_sent_to_flux_starts_where_the_board_counts():
    """Flux has no day, only its first instant."""
    report = Report.model_validate({
        "id": "r", "title": "R", "sql": "select * from t", "time_zone": "Europe/Paris", "parameters": [{"name": "start", "type": "date"}],
        "sources": {"t": {"datasource": "i", "request": {"org": "o", "flux": "f(a: params.a, b: params.b)", "params": {"a": ":start", "b": ":week"},
                                                         "dates": {"week": "today-7d"}}}}, "fields": [{"name": "n"}]})
    values = dict(q.place(report, {"t": "x"}, {"start": "2026-07-01"}).sources[0].binds)
    assert values["start"] == datetime(2026, 6, 30, 22) and isinstance(values["week"], datetime) and values["week"].hour in (22, 23)
    assert dict(q.place(report.model_copy(update={"time_zone": None}), {"t": "x"}, {"start": "2026-07-01"}).sources[0].binds)["start"] == date(2026, 7, 1)


@pytest.mark.parametrize("value", [2**63, float("nan"), Decimal("Infinity"), None, b"x",
                                   {"type": "Identifier"}, (1,), object(), date(1677, 9, 20), date(2262, 4, 12),
                                   date(9999, 12, 31), datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1)))])
def test_what_is_no_flux_literal(value):
    with pytest.raises(flux.FluxError) as e:
        flux.extern({"secretive": value})
    assert "'secretive'" in str(e.value) and str(value) not in str(e.value).replace("NoneType", "")


@pytest.mark.parametrize("query, names", [
    ('params.a params . b params["c"] r.params.d myparams.e', {"a", "b", "c"}),
    ('"params.a ${params.b} \\${params.c} \\" params.d" // params.e\nparams.f', {"b", "f"}),
    ('r.x =~ /a"params.b\\/\\// and params.c == "x"', {"c"}),
    ('"${params["a"]} \\\\${params["b"]}" params.c "$" "$${params.d}"', {"a", "b", "c", "d"}),
    ('"\\${params.x} ${params["a"]}"', {"a"}),
    ('params == 1', set())])
def test_the_names_a_flux_query_uses(query, names):
    assert flux.parameters(query) == names


@pytest.mark.parametrize("request_, message", [
    ({"flux": "buckets()"}, "needs an `org`"),
    ({"org": "acme"}, "`org` goes with `flux`"),
    ({**FLUX, "influx_sql": "select 1", "database": "d"}, "`flux` does not go with `influx_sql`"),
    ({**FLUX, "database": "d"}, "`database` goes with `influx_sql`"),
    ({**FLUX, "flux": " "}, "a query"),
    ({**FLUX, "query": {"org": "other"}}, "`query` does not go with `flux`"),
    ({**FLUX, "method": "GET"}, "sent by POST"),
    ({**FLUX, "timestamps": "epoch"}, "`timestamps` does not go"),
    ({**FLUX, "optional": ["site"]}, "`optional` does not go"),
    ({**FLUX, "params": {}}, r"params\.site is not in `params`"),
    ({**FLUX, "flux": "buckets() // params.site"}, r"params\.site is not in the query"),
    ({**FLUX, "flux": "option params = {site: 1}\nparams.site"}, "call yours another"),
    ({**FLUX, "params": {"site": None}}, "no empty value"),
    ({**FLUX, "params": {"site": "x:reader_site"}, "fields": ["a"]}, "mixes"),
])
def test_what_a_flux_request_refuses(request_, message):
    with pytest.raises(ValidationError, match=message):
        Request(**request_)


def test_a_flux_value_that_is_missing_or_wrong_stops_the_request(server):  # noqa: F811
    assert "'site' has no value" in refused(server, FLUX, {"site": ""})
    assert "over 64 bits" in refused(server, FLUX, {"site": 2**63})
    assert not server.calls


def test_the_tables_of_a_flux_answer(server):  # noqa: F811
    server.answer = lambda call: (200, {"Content-Type": "text/csv"}, TWO)
    rows = ask(server, FLUX, {"site": "a"})
    at = datetime(2026, 1, 1, 0, 0, 0, 123456)
    empty = {"n": None, "ok": None, "d": None, "b": None}
    assert rows == [
        {"result": "_result", "table": 0, "_time": at, "site": "lyon", "temp": 20.5, "note": 'a, "b"\nc', **empty},
        {"result": "_result", "table": 0, "_time": at, "site": "lyon", "temp": None, "note": "none", **empty},
        {"result": "_result", "table": 1, "_time": datetime(2026, 1, 1, 1), "site": "paris", "temp": -1e-05,
         "note": "x", **empty},
        {"result": "other", "table": 2, "_time": datetime(2026, 1, 1, 2), "site": None, "temp": None, "note": None,
         "n": 18446744073709551615, "ok": True, "d": "1h", "b": "YQ=="},
        {"result": "other", "table": 2, "_time": None, "site": None, "temp": None, "note": None, **empty, "ok": False}]
    fields = {"t": {"path": "_time", "type": "string"}, "temp": {"path": "temp", "type": "decimal"}, "n": "n"}
    assert ask(server, {**FLUX, "fields": fields}, {"site": "a"})[0] == {
        "t": "2026-01-01T00:00:00.123456789Z", "temp": Decimal("20.5"), "n": None}
    assert len(ask(server, FLUX, {"site": "a"}, max_rows=5)) == 5
    assert "more than 4 rows" in refused(server, FLUX, {"site": "a"}, max_rows=4)


ERROR = ("#datatype,string,string", "#group,true,true", "#default,,", ",error,reference",
         ",cannot divide the reading of alice@corp by zero,")


@pytest.mark.parametrize("answer, reason", [
    (csv_of(*ERROR), "InfluxDB reports an error: cannot divide the reading of <reader value> by zero"),
    (TWO + csv_of(*ERROR), "InfluxDB reports an error: cannot divide"),
    (csv_of("error,reference", f"no {TOKEN} here,897"), "InfluxDB reports an error: no *** here"),
    (csv_of(*ERROR[:4]), "InfluxDB reports an error"),
    (TWO.rstrip()[:-1], "cut before the end"),
    (TWO.replace(b",other,", b","), "not annotated CSV"),
    (TWO.replace(b",1h,YQ==", b",1h"), "number of columns"),
    (TWO.replace(b",d,b", b",d,d"), "two columns of the same name"),
    (TWO.replace(b"20.5", b"NaN"), "NaN or an infinite"),
    (TWO.replace(b"20.5", b"+Inf"), "NaN or an infinite"),
    (TWO.replace(b"20.5", b"twenty"), "not of its column's type"),
    (TWO.replace(b",true,", b",yes,"), "not of its column's type"),
    (TWO.replace(b'\r\nc"', b"\r\n"), "not valid CSV"),
    (b"\xff\xfe\r\n", "not UTF-8"),
    (b"<html>Sign in</html>\n", "not annotated CSV (text/plain)")])
def test_an_error_in_an_answer_that_looks_fine(server, answer, reason):  # noqa: F811
    server.answer = lambda call: (200, {"Content-Type": "text/plain" if b"html" in answer else "text/csv"}, answer)
    request = {**FLUX, "params": {"site": ":reader_site"}, "fields": ["temp"]}
    message = refused(server, request, {"reader_site": ("alice@corp",)})
    assert reason in message and message.startswith("POST /api/v2/query on 127.0.0.1")
    assert TOKEN not in message and "alice" not in message and "twenty" not in message


def test_an_error_of_influxdb_2_and_the_log(server):  # noqa: F811
    server.answer = lambda call: (400, {}, {"code": "invalid", "message": f"undefined identifier zz {TOKEN}"})
    assert refused(server, FLUX, {"site": "a"}).endswith("answered 400: undefined identifier zz ***")
    assert rest.written(Request(**FLUX)) == f'POST /api/v2/query\norg = acme\n{FLUX["flux"]}\nparams = {{"site": ":site"}}'
    assert rest.preview(Request(**FLUX), {"site": "é"}) == (
        f'POST /api/v2/query?org=acme\n{FLUX["flux"]}\nparams = {{"site": "é"}}')


# --- the page's reports ---


def blocks():
    return [b for b in re.findall(r"^```yaml\n(.*?)^```", PAGE, re.MULTILINE | re.DOTALL)]


def folder_of(path, page, address, database="plant"):
    token = "INFLUXDB3_TOKEN" if page == "temperatures" else "INFLUXDB2_TOKEN"
    """The page's report ``page`` and its datasource, on ``address``."""
    api = next(yaml.safe_load(b) for b in blocks() if "\n  api: " in b and token in b)
    for entry in api.values():
        entry["api"] = address
    (path / "datasources.yml").write_text(yaml.safe_dump(api))
    (path / f"{page}.yml").write_text(next(b for b in blocks() if b.startswith(f"id: {page}\n")).replace(
        "database: plant", f"database: {database}").replace('"plant"', f'"{database}"'))


def exported(path, page, *args):
    out = path / "out.csv"
    assert cli.main(["export", "--reports", str(path), "--view", "detail", "--format", "csv", "-o", str(out),
                     "--log-dir", str(path / "logs"), *args, page]) == 0
    return sorted(out.read_text("utf-8-sig").splitlines()[1:])


def test_the_pages_influxdb_3_report(server, tmp_path, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("INFLUXDB3_TOKEN", TOKEN)
    folder_of(tmp_path, "temperatures", server.address)
    server.answer = lambda call: (200, {}, [{"time": "2026-12-01T08:00:00", "site": "lyon", "temp": 20.5}])
    assert cli.main(["check", str(tmp_path)]) == 0, capsys.readouterr().err
    assert server.calls[-1].json["params"] == {"start": "2026-12-01", "site": None}
    assert len(exported(tmp_path, "temperatures", "-p", "site=lyon")) == 1
    assert server.calls[-1].json["params"] == {"start": "2026-12-01", "site": "lyon"}


def test_the_pages_influxdb_2_report(server, tmp_path, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("INFLUXDB2_TOKEN", TOKEN)
    folder_of(tmp_path, "machines", server.address)
    server.answer = lambda call: (200, {}, csv_of(
        "#datatype,string,long,dateTime:RFC3339,string,double", "#group,false,false,false,true,false",
        "#default,_result,,,,", ",result,table,_time,machine,temp", ",,0,2026-12-01T08:00:00Z,m1,20.5"))
    assert cli.main(["check", str(tmp_path)]) == 0, capsys.readouterr().err
    values = server.calls[-1].json["extern"]["body"][0]["assignment"]["init"]["properties"]
    assert [v["value"]["value"] for v in values] == ["2026-12-01T00:00:00Z", "lyon"]
    [row] = exported(tmp_path, "machines")
    assert row.endswith("m1,20.5,")


def test_the_pages_requests_load():
    requests = [s["request"] for b in map(yaml.safe_load, blocks()) for s in b.get("sources", {}).values()]
    requests += [b["request"] for b in map(yaml.safe_load, blocks()) if "request" in b]
    assert len(requests) == 3 and all(Request(**r) for r in requests)


# --- on real servers ---

LINES = """sensor,site=lyon,machine=m1 temp=20.5,n=1i,big=18446744073709551615u,ok=true 1764576000123456789
sensor,site=lyon,machine=m1 temp=21.5 1764576000123456001
sensor,site=paris temp=30.25,n=9223372036854775807i 1764579600000000000
sensor,site=l'isle\\ "x" temp=1 1764579600000000000
"""  # 2025-12-01, 08:00 and 09:00
REAL = "yamlboard_test"  # the database or bucket the tests write to


def post(url, token, path, data):
    request = urllib.request.Request(url + path, data=data, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json" if data[:1] == b"{" else "text/plain"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=30) as answer:
        return answer.read()


@pytest.fixture(scope="module")
def influxdb3():
    url, token = os.environ["YAMLBOARD_TEST_INFLUXDB3_URL"], os.environ.get("YAMLBOARD_TEST_INFLUXDB3_TOKEN", "none")
    post(url, token, f"/api/v3/write_lp?db={REAL}&precision=nanosecond", LINES.encode())
    return url, token


@pytest.mark.db("influxdb3")
def test_on_a_real_influxdb_3(influxdb3, tmp_path, monkeypatch, capsys):
    url, token = influxdb3
    monkeypatch.setenv("INFLUXDB3_TOKEN", token)
    folder_of(tmp_path, "temperatures", url, REAL)
    since = ["-p", "start=2025-12-01"]
    rows = exported(tmp_path, "temperatures", *since)
    assert [r.split(",")[1:] for r in rows if "lyon" in r or "paris" in r] == [["lyon", "21.0"], ["paris", "30.25"]]
    assert len(rows) == 3 and "2025-12-01 08:00" in rows[0].replace("T", " ")
    assert len(exported(tmp_path, "temperatures", *since, "-p", "site=lyon")) == 1
    assert len(exported(tmp_path, "temperatures", *since, "-p", 'site=l\'isle "x"')) == 1

    def real(sql, params, values=None, **more):
        source = ApiSource(api=url, auth={"type": "bearer", "token": token})
        request = Request(database=REAL, influx_sql=sql, params=params, **more)
        return fetch(source, request, values or {}, max_rows=100, max_bytes=100_000)

    found = real("select * from sensor where site = $s and time >= $t order by time", {"s": "lyon", "t": ":t"},
                 {"t": datetime(2025, 12, 1, 8)})
    assert [r["time"] for r in found] == [datetime(2025, 12, 1, 8, 0, 0, 123456)] * 2  # two points, still two rows
    assert found[1]["big"] == 18446744073709551615 and found[0]["big"] is None and found[1]["ok"] is True
    rows = real("select distinct site from sensor where site in ($s)", {"s": ":reader_site"},
                {"reader_site": ("lyon", "l'isle \"x\"", "none")}, fields=["site"])
    assert sorted(r["site"] for r in rows) == ["l'isle \"x\"", "lyon"]
    assert real("select temp from sensor where site = $s", {"s": "x' or 1=1 --"}) == []
    for sql, reason in (("select * from nothere", "not found"), ("drop table sensor", "not supported"),
                        ("select cast(site as double) from sensor", "answered 500: ")):
        with pytest.raises(RestError, match=reason) as e:
            real(sql, {})
        assert token not in str(e.value)
    with pytest.raises(RestError, match="answered 401: ") as e:
        fetch(ApiSource(api=url, auth={"type": "bearer", "token": TOKEN}), Request(**SQL | {"database": REAL}), {"site": "a"}, max_rows=1,
              max_bytes=1000)
    assert TOKEN not in str(e.value) and json.dumps(TOKEN) not in str(e.value)


@pytest.fixture(scope="module")
def influxdb2():
    url, token = os.environ["YAMLBOARD_TEST_INFLUXDB2_URL"], os.environ["YAMLBOARD_TEST_INFLUXDB2_TOKEN"]
    post(url, token, f"/api/v2/write?org=acme&bucket={REAL}&precision=ns", LINES.encode())
    return url, token


@pytest.mark.db("influxdb2")
def test_on_a_real_influxdb_2(influxdb2, tmp_path, monkeypatch):
    url, token = influxdb2
    monkeypatch.setenv("INFLUXDB2_TOKEN", token)
    folder_of(tmp_path, "machines", url, REAL)
    since = ["-p", "start=2025-12-01"]
    assert len(exported(tmp_path, "machines", *since)) == 2
    [row] = exported(tmp_path, "machines", *since, "-p", "site=paris")
    assert row.endswith(",,30.25,9223372036854775807")
    assert len(exported(tmp_path, "machines", *since, "-p", 'site=l\'isle "x"')) == 1
    assert exported(tmp_path, "machines", *since, "-p", 'site=x" or true) //') == []

    def real(query, params=None, values=None, **more):
        source = ApiSource(api=url, auth={"type": "bearer", "token": token})
        return fetch(source, Request(org="acme", flux=query, params=params or {}, **more), values or {}, max_rows=100,
                     max_bytes=100_000)

    base = f'from(bucket: "{REAL}") |> range(start: params.t) '
    day = {"t": date(2025, 12, 1)}
    found = real(base + '|> filter(fn: (r) => contains(value: r.site, set: params.s) and r._field == "temp")',
                 {**day, "s": ":reader_site"}, {"reader_site": ("lyon", "paris")},
                 fields=["_time", "site", "machine", "_value", "table"])
    assert sorted((r["site"], r["machine"], r["_value"]) for r in found if r["machine"]) == [
        ("lyon", "m1", 20.5), ("lyon", "m1", 21.5)]
    assert len(found) == 3 and len({r["table"] for r in found}) == 2
    assert [r["_time"] for r in found if r["machine"]] == [datetime(2025, 12, 1, 8, 0, 0, 123456)] * 2
    assert real(base + '|> filter(fn: (r) => r._measurement == "none")', day) == []

    text = 'a"b\\c${1+1}\n\t é😀 // */'
    values = {"s": text, "i": -5, "f": Decimal("-2.5"), "b": True, "t": datetime(2026, 1, 1, 0, 0, 0, 123456)}
    [row] = real('import "array"\narray.from(rows: [{s: params.s, i: params.i, f: params.f, b: params.b, '
                 't: params["t"], k: "<${params.i}>"}])', {k: f":{k}" for k in values}, values)
    assert {k: row[k] for k in values} == {**values, "f": -2.5} and row["k"] == "<-5>"

    for query, reason in (('import "array"\narray.from(rows: [{a: 1}]) |> map(fn: (r) => ({b: 1 / 0}))', "divi"),
                          ("array.from()", "undefined identifier"), ('from(bucket: "nothere") |> range(start: 0)',
                                                                     "could not find bucket")):
        with pytest.raises(RestError, match=reason) as e:
            real(query)
        assert token not in str(e.value)


@pytest.mark.parametrize("query, value", [
    ({"influx_sql": "select * from sensor where time >= $since", "database": "plant"}, "2026-12-23"),
    ({"flux": 'from(bucket: "b") |> range(start: params.since)', "org": "acme"}, "2026-12-23T00:00:00Z"),
])
def test_a_day_counted_from_today_goes_as_a_value(query, value):
    request = Request(**query, params={"since": ":since"}, dates={"since": "today-7d"})
    assert not request.parameters      # not one of the report's
    assert json.dumps(value) in json.dumps(rest._Values(request, request.days(date(2026, 12, 30))).body())
