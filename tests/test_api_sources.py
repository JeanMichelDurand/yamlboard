"""Reports whose ``sources`` are APIs (``request``), from the file to the pages, against a real HTTP server on this
machine: no real API is called. The client alone is ``test_rest.py``'s."""

import json
import logging
import re
import shutil
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
import yaml

from tests.test_rest import Server
from yamlboard import alerts, board, cli, export_cmd, rest, sources
from yamlboard import engine as eng
from yamlboard import query as q
from yamlboard.engine import SourceError, Workspace, read_datasources, run
from yamlboard.schema import Report, ReportError, parse_report

ROOT = Path(__file__).parents[1]
SRC = ROOT / "src" / "yamlboard"
SECRET = "s3cret/tok+en=="
TICKETS = [{"id": n, "team": {"name": ("Red", "Blue")[n % 2]}, "opened": f"2026-12-{n:02}T08:00:00Z", "cost": n + 0.5,
            "region": ("North", "South")[n % 2]} for n in range(1, 9)]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    sources.forget()
    rest._TOKENS.clear()
    monkeypatch.setattr(rest, "_sleep", lambda s: None)
    monkeypatch.setattr(eng, "_SECRETS", {})
    monkeypatch.setattr(rest, "_HELD", {})
    monkeypatch.setenv("YB_TEST_TOKEN", SECRET)
    yield
    sources.forget()


@pytest.fixture
def server():
    """An API that filters its tickets on ``region`` and ``since``, as asked."""
    def answer(call):
        found = TICKETS
        if "region" in call.query:
            regions = re.findall(r"region=(\w*)", call.target)
            found = [t for t in found if t["region"] in regions]
        return 200, {}, {"result": [t for t in found if t["opened"][:10] >= call.query.get("since", "")]}

    server = Server()
    server.answer = answer
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


REQUEST = {"path": "/tickets", "query": {"since": ":since"}, "records": "result",
           "fields": {"id": "id", "team": "team.name", "cost": {"path": "cost", "type": "number"},
                      "opened": {"path": "opened", "type": "timestamp"}}}


def api_report(request=REQUEST, **over) -> dict:
    return {
        "id": "tickets", "title": "Tickets", "parameters": [{"name": "since", "type": "date", "default": "2026-12-01"}],
        "sources": {"t": {"datasource": "desk", "request": request}}, "sql": "select * from t",
        "result_columns": [
            {"name": "id", "type": "integer"}, {"name": "team", "filterable": True, "groupable": True},
            {"name": "cost", "type": "number", "measures": ["sum"]},
            {"name": "opened", "type": "timestamp", "groupable_rows": True, "grains": ["day"]}],
        "view": {"rows": ["team"], "measures": [{"field": "cost", "aggregation": "sum"}]}, **over}


@pytest.fixture
def folder(tmp_path, server):
    with duckdb.connect(str(tmp_path / "erp.duckdb")) as con:
        con.execute("create table team as select * from (values ('Red', 100.5), ('Blue', 80.25)) t(name, budget)")
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({
        "desk": {"api": server.address, "auth": {"type": "bearer", "token": "${YB_TEST_TOKEN}"}},
        "erp": f"duckdb:///{tmp_path}/erp.duckdb?access_mode=read_only"}))
    write(tmp_path)
    return tmp_path


def write(folder: Path, **over) -> None:
    (folder / "tickets.yml").write_text(yaml.safe_dump(api_report(**over), sort_keys=False))


def rows(folder: Path, sql: str, params=None) -> list[tuple]:
    ws = Workspace.open(folder)
    assert not ws.errors
    report = ws.reports["tickets"]
    engine = sources.engine_at(q.place(report, ws.url(report), params or {}))
    return [tuple(r) for r in run(engine, q.Statement(sql, {})).itertuples(index=False)]


def describe(folder: Path, params=None) -> dict[str, str]:
    return {r[0]: r[1] for r in rows(folder, "describe t", params)}


# --- the files -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("source, message", [
    ({}, "write `sql` for a database, or `request` for an API"),
    ({"sql": "select 1", "request": {}}, "one of them"),
    ({"request": {"path": "tickets"}}, "starts with `/`"),
    ({"request": {"query": {"a": ":nope"}}}, "sql or a request uses undeclared parameters: nope"),
    ({"request": {"path": "/:reader_region", "fields": ["a"]}}, "request.path: :reader_region is a list"),
    ({"request": {"query": {"r": ":reader_region"}, "optional": ["reader_region"]}}, "signed-in reader's value"),
    ({"request": {"fields": ["a"]}, "types": {"b": "date"}}, "types: not in the request's `fields`: b"),
    ({"request": {"fields": {"a": {"path": "a", "type": "date"}}}, "types": {"a": "date"}}, "already typed"),
    ({"request": {"fields": [1]}}, "a list of names"),
    ({"request": {"headers": {"X": "y"}}}, "request.headers")])
def test_a_wrong_source_says_what_is_wrong(source, message):
    with pytest.raises(ReportError, match=re.escape(message)):
        parse_report(yaml.safe_dump(api_report(parameters=[], sources={"t": {"datasource": "desk", **source}})), "r")


def test_a_report_with_a_request_survives_json():
    report = Report.model_validate(api_report({**REQUEST, "paging": {"type": "offset", "total": "n", "size": 5}}))
    assert Report.model_validate_json(report.model_dump_json()) == report


@pytest.mark.parametrize("entry, message", [
    ({"api": "http://example.com"}, "must be an https:// address"),
    ({"api": "https://example.com", "auth": {"type": "bearer", "token": SECRET, "tokn": SECRET}}, "tokn"),
    ({"api": "https://example.com", "url": "x"}, "url: Extra inputs"),
    ({"api": "https://example.com", "cache": "soon"}, "cache")])
def test_a_wrong_api_names_the_file_and_quotes_no_secret(tmp_path, entry, message):
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"desk": entry}))
    with pytest.raises(ValueError, match=re.escape(message)) as e:
        read_datasources(tmp_path / "datasources.yml")
    assert "datasources.yml: datasource 'desk'" in str(e.value) and SECRET not in str(e.value)


def test_an_apis_cache_is_its_reports(folder):
    entries = yaml.safe_load((folder / "datasources.yml").read_text())
    entries["desk"]["cache"] = "2m"
    (folder / "datasources.yml").write_text(yaml.safe_dump(entries))
    assert Workspace.open(folder).reports["tickets"].cache == 120


@pytest.mark.parametrize("over, message", [
    ({"sources": {"t": {"datasource": "desk", "sql": "select :since"}}},
     "source 't': the datasource 'desk' is an API: write a `request`, not `sql`"),
    ({"sources": {"t": {"datasource": "erp", "request": REQUEST}}},
     "source 't': the datasource 'erp' is a database: write `sql`, not a `request`"),
    ({"sources": None, "datasource": "desk", "sql": "select :since"},
     "the datasource 'desk' is an API: read it with `sources` and a `request`")])
def test_a_source_of_the_wrong_kind(folder, over, message):
    write(folder, **over)
    assert Workspace.open(folder).errors["tickets"] == f"report 'tickets': {message}"


def test_validate_needs_no_network_and_no_secret(folder, server, monkeypatch, capsys):
    monkeypatch.delenv("YB_TEST_TOKEN")
    assert cli.main(["validate", str(folder)]) == 0
    assert not server.calls


# --- the rows --------------------------------------------------------------------------------------------------


def test_an_answer_becomes_a_typed_table(folder, server):
    assert describe(folder) == {"id": "BIGINT", "team": "VARCHAR", "cost": "DOUBLE", "opened": "TIMESTAMP"}
    assert rows(folder, "select count(*), sum(cost), min(opened) from t", {"since": "2026-12-03"})[0][:2] == (6, 36.0)
    assert server.calls[-1].query == {"since": "2026-12-03"}
    assert server.calls[-1].headers["Authorization"] == f"Bearer {SECRET}"


def test_an_empty_answer_keeps_the_columns_and_their_types(folder, server):
    before = describe(folder)
    assert describe(folder, {"since": "2027-01-01"}) == {**before, "id": "VARCHAR"}  # the one without a type
    write(folder, sources={"t": {"datasource": "desk", "request": REQUEST, "types": {"id": "integer"}}})
    assert describe(folder, {"since": "2027-01-01"}) == before
    write(folder, request={k: v for k, v in REQUEST.items() if k != "fields"})
    with pytest.raises(SourceError, match="no row, so no column: name the columns in the request's `fields`"):
        rows(folder, "select 1", {"since": "2027-01-01"})


def test_a_decimal_adds_up_to_the_cent(folder, server):
    request = {**REQUEST, "fields": {**REQUEST["fields"], "cost": {"path": "cost", "type": "decimal"}}}
    body = '{"result": [{"cost": 90071992547409.91}, {"cost": 0.10}, {"cost": "12345678901234567.8"}]}'
    server.answer = lambda call: (200, {}, body.encode())
    write(folder, request=request)
    assert rows(folder, "select cast(sum(cost) as varchar) from t")[0][0] == "12435750893781977.81"
    server.answer = lambda call: (200, {}, {"result": []})
    sources.forget()
    assert describe(folder)["cost"] == "DOUBLE"  # no value says its digits
    server.answer = lambda call: (200, {}, {"result": [{"cost": "1" * 39}]})
    sources.forget()
    with pytest.raises(SourceError, match="'cost'.*would be rounded"):
        rows(folder, "select 1")


def test_an_api_joins_a_database(folder):
    write(folder, sources={"t": {"datasource": "desk", "request": REQUEST},
                           "budget": {"datasource": "erp", "sql": "select * from team"}},
          sql="select t.*, b.budget from t join budget b on b.name = t.team",
          result_columns=[*api_report()["result_columns"], {"name": "budget", "type": "number", "measures": ["max"]}])
    out = folder / "o.csv"
    assert export_cmd.export_report(str(folder), "tickets", view="aggregate", fmt="csv", out=str(out)) == (0, "")
    assert out.read_text("utf-8-sig").splitlines()[1:] == ["Blue,18.0", "Red,22.0"]
    assert rows(folder, "select max(budget) from t join budget on name = team") == [(100.5,)]


def test_graphql(folder, server):
    def answer(call):
        nodes = [{"id": n} for n in range(1, 4)]
        first = "after" not in call.json["variables"]
        return 200, {}, {"data": {"issues": {"nodes": nodes[:2] if first else nodes[2:], "pageInfo": {
            "hasNextPage": first, "endCursor": "c"}}}}

    server.answer = answer
    write(folder, request={
        "path": "/graphql", "graphql": "query($s: Date) { x }", "variables": {"s": ":since"},
        "records": "data.issues.nodes", "fields": ["id"],
        "paging": {"type": "cursor", "param": "after", "cursor": "data.issues.pageInfo.endCursor",
                   "more": "data.issues.pageInfo.hasNextPage"}},
        result_columns=[{"name": "id", "type": "integer"}], view={})
    assert rows(folder, "select sum(id) from t") == [(6,)]
    assert [c.json["variables"] for c in server.calls] == [{"s": "2026-12-01"}, {"s": "2026-12-01", "after": "c"}]
    server.answer = lambda call: (200, {}, {"errors": [{"message": "no such field"}], "data": None})
    sources.forget()
    with pytest.raises(SourceError, match="source 't' .datasource 'desk'.*no such field"):
        rows(folder, "select 1")


def test_the_limits_name_the_source(folder):
    write(folder, sources={"t": {"datasource": "desk", "request": REQUEST, "max_rows": 3}})
    with pytest.raises(SourceError, match="source 't' .*more than 3 rows: .*`max_rows`"):
        rows(folder, "select 1")


# --- whose rows ------------------------------------------------------------------------------------------------

OWN = {**REQUEST, "query": {"since": ":since", "region": ":reader_regions"}}


def owner(folder: Path, *regions: str) -> q.Joined:
    ws = Workspace.open(folder)
    return q.place(ws.reports["tickets"], ws.url(ws.reports["tickets"]), q.reader_params({"regions": regions}))


def ids(place) -> set[int]:
    return set(run(sources.engine_at(place), q.Statement("select id from t", {}))["id"])


def test_two_readers_never_share_an_answer(folder, server):
    write(folder, request=OWN)
    with pytest.raises(q.NotAllowed):
        q.place(Workspace.open(folder).reports["tickets"], {"t": None}, {})
    north, south = ({t["id"] for t in TICKETS if t["region"] == r} for r in ("North", "South"))
    for _ in range(2):
        assert ids(owner(folder, "North")) == north
        assert ids(owner(folder, "South")) == south
        assert ids(owner(folder, "North", "South")) == north | south
    assert len(server.calls) == 3


@pytest.mark.parametrize("regions", [(), ("",), (None,)])
def test_a_reader_without_a_value_gets_no_row_and_nothing_is_asked(folder, server, regions):
    write(folder, request=OWN)
    assert ids(owner(folder, *regions)) == set()
    assert not server.calls


def test_the_boards_result_cache_tells_readers_apart(folder, server, monkeypatch):
    write(folder, request=OWN)
    monkeypatch.setattr(board.st, "session_state", {})
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.st.cache_data.clear()
    for _ in range(2):
        for region in ("North", "South"):
            got = board.fetch(owner(folder, region), "select distinct id from t", {}, 60)["id"]
            assert set(got) == {t["id"] for t in TICKETS if t["region"] == region}
    assert len(server.calls) == 2


def test_another_account_is_another_answer(folder, server, monkeypatch):
    """The settings' repr hides a secret, and Streamlit's hash cannot tell two apart: the key must."""
    monkeypatch.setattr(board.st, "session_state", {})
    monkeypatch.delenv("YAMLBOARD_CACHE_TTL", raising=False)
    board.st.cache_data.clear()
    server.answer = lambda call: (200, {}, {"result": [{"id": len(server.calls)}]})
    write(folder, request={**REQUEST, "fields": ["id"]})
    seen = []
    for token in (SECRET, "another-token", SECRET):
        monkeypatch.setenv("YB_TEST_TOKEN", token)
        place = owner_of_all(folder)
        assert token not in repr(place) + "".join(place.key)
        seen.append(board.fetch(place, "select id from t", {}, 60)["id"].tolist())
    assert seen == [[1], [2], [1]] and len(server.calls) == 2


def owner_of_all(folder: Path) -> q.Joined:
    ws = Workspace.open(folder)
    return q.place(ws.reports["tickets"], ws.url(ws.reports["tickets"]), {})


@pytest.mark.parametrize("change", [
    {"api": "https://b.example.com"}, {"auth": {"type": "bearer", "token": "y"}}, {"auth": None}, {"timeout": 5},
    {"headers": {"X-A": "2"}}, {"headers": {"X-B": "1"}},
    {"auth": {"type": "api_key", "header": "X-K", "key": "x"}},
    {"auth": {"type": "oauth2", "token_url": "https://a.example.com/t", "client_id": "x", "client_secret": "x"}}])
def test_an_identity_covers_every_setting(change):
    entry = {"api": "https://a.example.com", "auth": {"type": "bearer", "token": "x"}, "headers": {"X-A": "1"}}
    one, same, other = (rest.ApiSource.parse("d", e) for e in (entry, entry, {**entry, **change}))
    assert one.identity == same.identity != other.identity


# --- what shows ------------------------------------------------------------------------------------------------


def test_no_secret_in_an_error_or_the_log(folder, server, caplog, capsys):
    caplog.set_level(logging.DEBUG, "yamlboard")
    server.answer = lambda call: (400, {}, {"message": f"bad token {SECRET} for {call.headers['Authorization']}"})
    assert cli.main(["check", str(folder)]) == 1
    said = caplog.text + capsys.readouterr().err
    assert "bad token" in said and SECRET not in said
    # a value of an answer goes through the columns' own errors, after the client: the board's redaction
    server.answer = lambda call: (200, {}, {"result": [{"id": SECRET}]})
    write(folder, sources={"t": {"datasource": "desk", "types": {"id": "integer"},
                                 "request": {"path": "/", "query": {"s": ":since"}, "records": "result"}}})
    assert cli.main(["check", str(folder)]) == 1
    said = caplog.text + capsys.readouterr().err
    assert "'${YB_TEST_TOKEN}' is not a integer" in said and SECRET not in said


@pytest.mark.parametrize("types", [{}, {"id": "integer"}])
def test_the_token_of_a_sign_in_is_a_secret_after_the_client_too(folder, server, caplog, capsys, types):
    token = "gIvEn-" + "t0ken" * 12  # longer than what an error quotes: half of it would be left

    def answer(call):
        if call.path == "/token":
            return 200, {}, {"access_token": token, "expires_in": 3600}
        return 200, {}, {"result": [{"id": call.headers["Authorization"]}]}

    server.answer = answer
    (folder / "datasources.yml").write_text(yaml.safe_dump({"desk": {"api": server.address, "auth": {
        "type": "oauth2", "token_url": server.address + "/token", "client_id": "ann", "client_secret": "abcdefgh"}}}))
    request = {"path": "/", "query": {"s": ":since"}, "records": "result"}
    write(folder, sources={"t": {"datasource": "desk", "types": types, "request": request}})
    caplog.set_level(logging.DEBUG, "yamlboard")
    if types:
        assert cli.main(["check", str(folder)]) == 1
    else:  # it is then DuckDB that quotes the value, when the report's SQL converts it
        with pytest.raises(eng.DB_ERRORS) as e:
            rows(folder, "select cast(id as integer) from t")
        caplog.handler.stream.write(eng.error_text(e.value))
    said = caplog.text + capsys.readouterr().err
    assert "Bearer ***" in said and "gIvEn" not in said


@pytest.mark.parametrize("command", ["check", "export"])
@pytest.mark.parametrize("entry", [{"api": "${U}"}, {"api": "http://${U}"}, {"token_url": "${U}"}])
def test_the_path_of_an_address_in_a_variable_shows_nowhere(folder, server, monkeypatch, caplog, capsys, entry, command):
    host = server.address.partition("://")[2] if entry.get("api", "").startswith("http") else server.address
    monkeypatch.setenv("U", f"{host}/hook/Sup3rS3cretTok")
    api = {"api": server.address, "auth": {"type": "oauth2", "client_id": "ann", "client_secret": "abcdefgh", **entry}
           } if "token_url" in entry else entry
    (folder / "datasources.yml").write_text(yaml.safe_dump({"desk": api}))
    server.answer = lambda call: (500, {}, {"message": f"bad {call.path}"})
    caplog.set_level(logging.DEBUG, "yamlboard")
    args = [str(folder)] if command == "check" else ["tickets", "--reports", str(folder), "--format", "csv", "--out",
                                                     str(folder / "o.csv")]
    assert cli.main([command, *args]) != 0
    said = caplog.text + "".join(capsys.readouterr())
    assert "answered 500: bad " in said and "S3cret" not in said
    # a value of an answer, quoted after the client
    ws = Workspace.open(folder)
    eng._remember_secrets(ws.datasources["desk"])
    assert "S3cret" not in eng.redact("Could not convert '/hook/Sup3rS3cretTok' or 'hook%2FSup3rS3cretTok' or 'Sup3rS3cretTok'")


def test_an_address_of_common_words_does_not_garble_other_errors(folder, monkeypatch):
    said = 'no such table "customers" in erp; GET /v2/orders; column a of abcdef'
    for address in ("https://h.example.com/customers", "https://h.example.com/v2", "https://a@h.example.com"):
        monkeypatch.setenv("U", address)
        monkeypatch.setenv("T", "abc")
        eng._remember_secrets(rest.ApiSource(api="${U}", headers={"X-Lang": "${T}"}))
        assert eng.redact(said) == said


def test_a_short_secret_in_an_answer_is_not_in_the_error(folder, server, monkeypatch, caplog):
    monkeypatch.setenv("YB_TEST_TOKEN", "zq9")
    server.answer = lambda call: (200, {}, {"result": [{"id": "key zq9"}]})
    write(folder, sources={"t": {"datasource": "desk", "types": {"id": "integer"}, "request": {
        "path": "/", "query": {"s": ":since"}, "records": "result"}}})
    with pytest.raises(SourceError, match="'<left out>' is not a integer"):
        rows(folder, "select 1")
    assert "zq9" not in caplog.text


def test_a_column_named_by_a_short_secret_is_not_named_in_the_error(folder, server, monkeypatch, caplog):
    """An answer's keys are the server's words, as its values are; a name that the report's author wrote is shown."""
    monkeypatch.setenv("YB_TEST_TOKEN", "zq9")
    request = {"path": "/", "query": {"s": ":since"}, "records": "result"}
    write(folder, request=request)
    server.answer = lambda call: (200, {}, {"result": [{"zq9": 1}, {"zq9": "a"}]})
    with pytest.raises(SourceError, match="column '<left out>' mixes numbers and texts") as e:
        rows(folder, "select 1")
    assert "zq9" not in caplog.text + str(e.value)
    write(folder, request={**request, "fields": ["zq9"]})
    with pytest.raises(SourceError, match="column 'zq9' mixes numbers and texts"):
        rows(folder, "select 1")


@pytest.mark.parametrize("size", [290, 300, 310, 1000])
def test_a_long_value_is_cut_before_it_is_cleaned_without_half_a_secret(folder, server, monkeypatch, size):
    secret, seen = ("Zq9xK" * size)[:size], []
    monkeypatch.setenv("YB_TEST_TOKEN", secret)
    monkeypatch.setattr("yamlboard.sources.redact", lambda text: seen.append(len(text)) or eng.redact(text))
    write(folder, sources={"t": {"datasource": "desk", "types": {"id": "integer"}, "request": {
        "path": "/", "query": {"s": ":since"}, "records": "result"}}})
    for said, expected in (("no " + "x" * 1_000_000, "no xxx"), (secret * 40, "")):
        server.answer = lambda call, said=said: (200, {}, {"result": [{"id": said}]})
        with pytest.raises(SourceError, match=expected) as e:
            rows(folder, "select 1")
        assert "is not a integer" in str(e.value) and "Zq9" not in str(e.value)
    assert max(seen) <= 6000


@pytest.mark.parametrize("region, message", [
    ("alice@corp.example", "column 'n': '<reader value>' is not a integer"), ("al", "column 'n': '<left out>' is not a")])
def test_a_reader_value_in_an_answer_is_not_in_the_error_or_the_log(folder, server, caplog, region, message):
    server.answer = lambda call: (200, {}, {"result": [{"n": region}]})
    write(folder, sources={"t": {"datasource": "desk", "types": {"n": "integer"}, "request": {
        "path": "/", "query": {"r": ":reader_regions", "s": ":since"}, "records": "result", "fields": ["n"]}}})
    caplog.set_level(logging.DEBUG, "yamlboard")
    with pytest.raises(SourceError, match=re.escape(message)) as e:
        ids(owner(folder, region))
    assert repr(region) not in caplog.text + str(e.value)
    assert " s: BadRows. Its text is left out" in caplog.text and "<left out>" not in caplog.text


# What a server can do to a reader's value (`alice.martin@corp.example`) in its own words: no search finds these.
CHANGED = ["no user alice.mar…", "no user ecilA", "hash 5c1f0e of alice", "unknown: ALICE-MARTIN"]


@pytest.mark.parametrize("said", CHANGED)
@pytest.mark.parametrize("answer", [
    lambda said: (400, {}, {"message": said}), lambda said: (503, {}, {"message": said}), lambda said: (200, {}, {"error": said}),
    lambda said: (200, {"Content-Type": f"text/{said.split()[-1].strip('…')}"}, b"<p>")])
def test_a_servers_own_words_are_not_logged_when_a_reader_value_was_sent(folder, server, monkeypatch, capsys, caplog, said, answer):
    monkeypatch.setattr(rest, "_sleep", lambda s: None)
    server.answer = lambda call: answer(said)
    tests = [{"reader": {"values": {"regions": ["alice.martin@corp.example"]}}, "not_null": ["id"]}]
    write(folder, request={**OWN, "error": "error"}, tests=tests)
    caplog.set_level(logging.DEBUG, "yamlboard")
    with pytest.raises(SourceError) as e:
        ids(owner(folder, "alice.martin@corp.example"))
    word = said.split()[-1].strip("…").lower()
    assert word in str(e.value).lower()  # the reader's own page keeps them
    assert cli.main(["test", str(folder), "-p", "since=2026-01-01"]) == 1
    printed = "".join(capsys.readouterr())
    for text in (printed, caplog.text):
        assert "The API's words are left out: they can quote" in text and word not in text.lower()
        assert re.search(r"answered (400|503)|reports an error…?|is not JSON", text)


def test_without_a_reader_value_the_servers_words_are_logged(folder, server, caplog):
    server.answer = lambda call: (400, {}, {"message": "no field nope"})
    caplog.set_level(logging.INFO, "yamlboard")
    with pytest.raises(SourceError, match="no field nope"):
        rows(folder, "select 1")
    assert "answered 400: no field nope" in caplog.text and "left out" not in caplog.text


def test_the_run_log_has_the_request_and_no_reader_value(folder, caplog):
    write(folder, request=OWN)
    caplog.set_level(logging.INFO, "yamlboard")
    ids(owner(folder, "North"))
    assert "on the API desk\nGET /tickets\n" in caplog.text and 'region = ":reader_regions"' in caplog.text
    assert "'reader_regions': '<reader value>'" in caplog.text and "North" not in caplog.text
    assert re.search(r"run [0-9a-f-]{36}: 4 rows in ", caplog.text)


# --- the commands ----------------------------------------------------------------------------------------------


def test_check_shows_what_the_author_should_look_at(folder, server, capsys):
    server.answer = lambda call: (200, {"Link": '</tickets?page=2>; rel="next"'}, {"result": TICKETS})
    assert cli.main(["check", str(folder), "--format", "github"]) == 0
    out = capsys.readouterr()
    assert "warn   report 'tickets': source 't': GET /tickets on 127.0.0.1" in out.err and "only the first page" in out.err
    assert "::warning file=" in out.out
    write(folder, sources={"t": {"datasource": "desk", "types": {"nope": "date"}, "request": {
        **{k: v for k, v in REQUEST.items() if k != "fields"}}}}, result_columns=[{"name": "id"}], view={})
    assert cli.main(["check", str(folder)]) == 0
    assert "no row has nope, named in `types`" in capsys.readouterr().err


def test_test_and_sql(folder, server, capsys):
    write(folder, request=OWN, tests=[{"not_null": ["id"]}])
    before = len(server.calls)
    assert cli.main(["sql", str(folder / "tickets.yml"), "-p", "since=2026-12-02", "--reader", "regions=North,South"]) == 0
    assert "GET /tickets?since=2026-12-02&region=North&region=South\n" in capsys.readouterr().out
    assert len(server.calls) == before
    write(folder, tests=[{"not_null": ["id"]}, {"row_count": {"min": 9}}])
    assert cli.main(["test", str(folder)]) == 1
    out = capsys.readouterr().out
    assert "PASS   tickets  not_null(id)" in out and "FAIL   tickets  row_count" in out


def test_sql_of_a_request_that_would_be_refused(folder, capsys):
    write(folder, request={**REQUEST, "query": {"q": "since>:since^who=:who"}},
          parameters=[*api_report()["parameters"], {"name": "who"}])
    assert cli.main(["sql", str(folder / "tickets.yml"), "-p", "who=a^ORactive=true"]) == 1
    assert "source 't': parameter 'who' holds a character" in capsys.readouterr().err


def test_a_day_counted_from_today(folder, server, monkeypatch, capsys):
    """``dates``: a day, or its first instant, in a text or alone; asked for again when the day changes."""
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-12-30")
    write(folder, parameters=[], sql="select * from t", request={
        **REQUEST, "query": {"since": ":since", "q": "updated>=:day^next=:next", "at": ":at"},
        "dates": {"since": "today-180d", "day": "today-1d", "next": "today+2d", "at": "today-180d 00:00"}})
    assert not Workspace.open(folder).errors
    for _ in range(2):
        owner_of(folder)
    asked = server.calls[0].query
    assert (asked["since"], asked["q"], asked["at"]) == ("2026-07-03", "updated>=2026-12-29^next=2027-01-01", "2026-07-03T00:00:00Z")
    assert len(server.calls) == 1
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-12-31")
    owner_of(folder)
    assert len(server.calls) == 2 and server.calls[1].query["since"] == "2026-07-04"
    assert cli.main(["sql", str(folder / "tickets.yml")]) == 0
    assert "since=2026-07-04" in capsys.readouterr().out


@pytest.mark.parametrize("zone, today, since, end", [
    ("Europe/Paris", "2026-03-08", "2026-02-28T23:00:00Z", "2026-03-08T23:00:00Z"),  # its 1 March starts the evening before, in UTC
    ("America/New_York", "2026-03-08", "2026-03-01T05:00:00Z", "2026-03-09T04:00:00Z"),  # the clock changes on the 8th
    ("Asia/Beirut", "2026-03-28", "2026-03-20T22:00:00Z", "2026-03-28T22:00:00Z"),  # the 29th starts at 01:00: midnight is skipped
    ("America/Havana", "2026-10-31", "2026-10-24T04:00:00Z", "2026-11-01T04:00:00Z"),  # its 1 November has midnight twice
    ("UTC", "2026-03-08", "2026-03-01T00:00:00Z", "2026-03-09T00:00:00Z")])
def test_the_first_instant_of_a_day_is_the_board_s(folder, server, monkeypatch, zone, today, since, end):
    monkeypatch.setenv("YAMLBOARD_TODAY", today)
    (folder / "board.yml").write_text(f"time_zone: {zone}")
    write(folder, parameters=[], sql="select * from t", request={
        **REQUEST, "query": {"since": ":since", "end": ":end", "day": ":day"},
        "dates": {"since": "today-7d 00:00", "end": "today+1d 00:00", "day": "today-7d"}})
    assert not Workspace.open(folder).errors
    owner_of(folder)
    asked = server.calls[0].query
    assert (asked["since"], asked["end"]) == (since, end)
    assert asked["day"] == str(date.fromisoformat(today) - timedelta(days=7))  # a plain day stays one


def owner_of(folder: Path) -> None:
    ws = Workspace.open(folder)
    sources.engine_at(q.place(ws.reports["tickets"], ws.url(ws.reports["tickets"]), {}))


@pytest.mark.parametrize("dates, message", [
    ({"since": "yesterday"}, "is `today`, `today-180d`"), ({"since": "today - 180d"}, "is `today`, `today-180d`"),
    ({"since": "today-180d", "other": "today"}, "'other' is not used"), ({"reader_x": "today"}, "is not a name")])
def test_a_wrong_day_says_what_is_wrong(folder, dates, message):
    write(folder, request={**REQUEST, "dates": dates}, parameters=[])
    assert message in Workspace.open(folder).errors[str(folder / "tickets.yml")]


def test_a_day_has_not_the_name_of_a_parameter(folder):
    """The request would get today, and the SQL the reader's value."""
    write(folder, sql="select * from t where opened >= :since", parameters=[{"name": "since", "type": "date"}],
          request={**REQUEST, "query": {"since": ":since"}, "dates": {"since": "today"}})
    assert "sources.t.request.dates: 'since' is a parameter of the report too" in Workspace.open(folder).errors[str(folder / "tickets.yml")]


def test_check_of_a_report_of_reader_values_asks_nothing(folder, server):
    write(folder, request=OWN)
    assert cli.main(["check", str(folder)]) == 0
    assert not server.calls


def test_an_export_that_fails(folder, server, tmp_path, monkeypatch):
    out = str(tmp_path / "o.csv")
    monkeypatch.delenv("YB_TEST_TOKEN")
    code, message = export_cmd.export_report(str(folder), "tickets", view="detail", fmt="csv", out=out)
    assert code == export_cmd.USAGE and "environment variable YB_TEST_TOKEN is not set" in message
    monkeypatch.setenv("YB_TEST_TOKEN", SECRET)
    server.answer = lambda call: (500, {}, {})
    code, message = export_cmd.export_report(str(folder), "tickets", view="detail", fmt="csv", out=str(tmp_path / "o.csv"))
    assert code == export_cmd.DB_FAILED and "source 't' (datasource 'desk'): GET /tickets" in message


def test_an_alert_asks_for_each_period(folder, server, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_TODAY", "2026-12-28")
    write(folder, request={**REQUEST, "query": {"since": ":since", "until": ":until"}},
          parameters=[{"name": n, "type": "date"} for n in ("since", "until")],
          ranges=[{"start": "since", "end": "until", "label": "Period"}],
          alerts=[{"name": "Drop", "measure": {"field": "cost", "aggregation": "sum"}, "period": "last_7_days",
                   "when": {"change": {"above": 1}}, "notify": ["ops"]}])
    ws = Workspace.open(folder)
    report = ws.reports["tickets"]
    assert len(alerts.evaluate(report, report.alerts[0], ws.url(report), {})) == 1
    asked = [datetime.fromisoformat(c.query["since"]) for c in server.calls]
    assert len(asked) == 2 and (asked[0] - asked[1]).days == 7


# --- the pages -------------------------------------------------------------------------------------------------


def app(name, monkeypatch, **env):
    from streamlit.testing.v1 import AppTest

    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    board.st.cache_data.clear()
    board.st.cache_resource.clear()
    return AppTest.from_file(str(SRC / name), default_timeout=60)


def test_the_board_asks_once_for_a_page_and_its_clicks(folder, server, monkeypatch):
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=folder).run()
    assert not at.exception and not at.error and len(server.calls) == 1
    at.session_state["tickets:filters"] = [q.Filter("team", "in", ("Red",))]
    at.run()
    assert not at.exception and not at.error and len(server.calls) == 1


def test_the_board_shows_an_apis_error(folder, server, monkeypatch):
    server.answer = lambda call: (403, {}, {"message": f"{SECRET} may not"})
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=folder).run()
    assert not at.exception
    assert "source 't' (datasource 'desk'): GET /tickets on 127.0.0.1" in at.error[0].value
    assert SECRET not in at.error[0].value


def test_the_cells_of_a_dashboard_share_one_request(folder, server, monkeypatch):
    (folder / "dashboards").mkdir()
    cells = [{"report": "tickets", "title": f"C{i}", "view": {"chart": "bar", "row": row}}
             for i, row in enumerate(["team", "opened", "team", "opened"])]
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": cells}))
    at = app("app.py", monkeypatch, YAMLBOARD_REPORTS=folder)
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error
    assert len(at.get("vega_lite_chart") or at.get("arrow_vega_lite_chart")) == 4 and len(server.calls) == 1


def test_the_dev_app_opens_one(folder, server, monkeypatch):
    at = app("dev.py", monkeypatch, YAMLBOARD_DEV_YAML=folder / "tickets.yml",
             YAMLBOARD_DEV_DATASOURCES=folder / "datasources.yml")
    at.run().switch_page("dev_pages/report.py").run()
    assert not at.exception and not at.error and len(server.calls) == 1


def test_lite_refuses_one():
    from streamlit.testing.v1 import AppTest

    def page(text):
        import streamlit as st

        from yamlboard import board, report_page
        for k, v in {"yaml_text": text, "yaml_version": 0, "tested_params": {}}.items():
            st.session_state.setdefault(k, v)
        report_page.draw(lambda t: None, lambda r, t: None, "duckdb", board.SOURCE, lambda: None, "x")

    at = AppTest.from_function(page, args=(yaml.safe_dump(api_report()),)).run()
    assert not at.exception and not at.error
    assert any("which cannot reach them" in i.value for i in at.info)


# --- the example -----------------------------------------------------------------------------------------------


def test_the_example_runs_on_a_stand_in(server, tmp_path, monkeypatch, capsys):
    """``examples/api`` as published, but for the addresses."""
    folder = tmp_path / "api"
    shutil.copytree(ROOT / "examples" / "api", folder)
    path = folder / "datasources.yml"
    path.write_text(re.sub(r"https://(example\.service-now|tracker\.example)\.com", server.address, path.read_text()))
    for name in ("SERVICENOW_CLIENT_ID", "SERVICENOW_CLIENT_SECRET", "TRACKER_TOKEN"):
        monkeypatch.setenv(name, f"value-of-{name}")
    tickets = [{"number": f"INC001000{n}", "short_description": f"Ticket {n}", "priority": str(n % 4 + 1),
                "assignment_group.name": "Network", "opened_at": f"2026-12-0{n} 08:00:00", "resolved_at": ""}
               for n in range(1, 4)]

    def answer(call):
        if call.path == "/oauth_token.do":
            return 200, {}, {"access_token": "t0ken", "expires_in": 1799}
        if call.path == "/graphql":
            return 200, {}, {"data": {"issues": {
                "nodes": [{"id": "A-1", "title": "One", "createdAt": "2026-12-01T10:00:00Z", "assignee": None}],
                "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
        start = int(call.query["sysparm_offset"])
        return 200, {"X-Total-Count": "3"}, {"result": tickets[start:]}

    server.answer = answer
    assert cli.main(["check", str(folder)]) == 0, capsys.readouterr().err
    out = folder / "o.csv"
    assert export_cmd.export_report(str(folder), "ticket_time", view="aggregate", fmt="csv", out=str(out)) == (0, "")
    assert out.read_text("utf-8-sig").splitlines()[1:] == ["Network,4.0,3"]


@pytest.mark.parametrize("page", ["rest-api", "graphql", "servicenow"])
def test_the_report_of_a_page_runs(page, server, tmp_path, monkeypatch):
    blocks = re.findall(r"^```yaml\n(.*?)^```", (ROOT / "docs" / "how-to" / f"{page}.md").read_text("utf-8"), re.MULTILINE | re.DOTALL)
    (tmp_path / "datasources.yml").write_text(re.sub(
        r"https://[\w.-]+\.com", server.address, next(b for b in blocks if "\n  api: " in b)))
    (tmp_path / "r.yml").write_text(next(b for b in blocks if b.startswith("id: ")))
    for name in ("SERVICENOW_CLIENT_ID", "SERVICENOW_CLIENT_SECRET", "TRACKER_TOKEN", "CRM_TOKEN"):
        monkeypatch.setenv(name, "x")
    server.answer = lambda call: (200, {"X-Total-Count": "0"}, {
        "access_token": "t", "result": [], "links": {"next": None},
        "data": {"items": [], "issues": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}})
    assert cli.main(["check", str(tmp_path), "-p", "team=core"]) == 0
    assert server.calls


def test_what_an_assistant_reads_of_an_api(folder, server):
    """``yamlboard mcp --database``: no value, no number and no name of the answer, nor the API's words or the secret."""
    from yamlboard.mcp_server import Folder

    tools = Folder(folder, database=True)
    assert tools.check_report("tickets.yml")["ok"]
    paging = {"type": "page", "param": "page", "size_param": "n", "size": 8, "total": "total"}
    asked = {k: v for k, v in REQUEST.items() if k != "fields"}
    plain = {"result_columns": [{"name": "zz"}], "view": {}}
    for over, answer in (
        ({}, lambda call: (400, {}, {"error": f"Zoe 4711 {SECRET}"})),
        ({"sources": {"t": {"datasource": "desk", "request": {**REQUEST, "paging": paging}}}},
         lambda call: (200, {}, {"total": 4711, "result": TICKETS if call.query["page"] == "1" else []})),
        ({"sources": {"t": {"datasource": "desk", "request": asked}}, **plain}, lambda call: (200, {}, {"result": [{"Zoe 4711": 1}]})),
        ({"sources": {"t": {"datasource": "desk", "request": asked, "types": {"zz": "date"}}}, **plain, "sql": "select 1 as zz from t"},
         lambda call: (200, {}, {"result": [{"Zoe 4711": 1}]})),
        ({}, lambda call: (200, {}, {"result": [{"id": 1, "cost": "Zoe 4711", "opened": "2026-12-01T00:00:00Z", "team": {"name": "x"}}]})),
        ({}, lambda call: (200, {}, "Zoe 4711")),
    ):
        sources.forget()
        server.answer = answer
        write(folder, **over)
        got = tools.check_report("tickets.yml")
        assert got["problems"], over
        said = json.dumps(got)
        assert not any(w in said for w in ("Zoe", "4711", "4,711", SECRET, "zz")), said
