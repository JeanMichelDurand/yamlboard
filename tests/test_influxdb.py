"""InfluxDB: the requests on a stand-in that answers as the real servers did (2026-12-29, 3.12.4), and the same reports
on a real one when ``YAMLBOARD_TEST_INFLUXDB3_URL`` and ``_TOKEN`` are set."""

import json
import os
import re
import urllib.request
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from tests.test_rest import make_server, server, waits  # noqa: F401 — fixtures
from yamlboard import cli, rest, sources
from yamlboard import engine as eng
from yamlboard.rest import ApiSource, Request, RestError, fetch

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
    ({"database": "d"}, "go with `influx_sql`"),
    ({"params": {"a": 1}}, "go with `influx_sql`"),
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


def test_the_log_has_the_query_and_no_value():
    request = Request(**SQL)
    assert rest.written(request) == ('POST /api/v3/query_sql\ndatabase = plant\nselect * from sensor where site = $site\n'
                                     '{"site": ":site"}')
    assert rest.preview(request, {"site": "é"}).endswith('$site\n{"site": "é"}')


# --- the page's reports ---


def blocks():
    return [b for b in re.findall(r"^```yaml\n(.*?)^```", PAGE, re.MULTILINE | re.DOTALL)]


def folder_of(path, page, address, database="plant"):
    """The page's report ``page`` and its datasource, on ``address``."""
    api = next(yaml.safe_load(b) for b in blocks() if "\n  api: " in b and "${INFLUXDB3_TOKEN}" in b)
    for entry in api.values():
        entry["api"] = address
    (path / "datasources.yml").write_text(yaml.safe_dump(api))
    (path / f"{page}.yml").write_text(next(b for b in blocks() if b.startswith(f"id: {page}\n")).replace(
        "database: plant", f"database: {database}"))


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


def test_the_pages_requests_load():
    requests = [s["request"] for b in map(yaml.safe_load, blocks()) for s in b.get("sources", {}).values()]
    requests += [b["request"] for b in map(yaml.safe_load, blocks()) if "request" in b]
    assert len(requests) >= 2 and all(Request(**r) for r in requests)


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
