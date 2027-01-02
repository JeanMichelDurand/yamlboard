"""``yamlboard run --metrics``: what is counted, under which labels, and where it listens."""

import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest
import yaml
from streamlit.testing.v1 import AppTest

from tests.conftest import EXAMPLES
from yamlboard import __version__, board, cli, engine, logs, metrics, sources
from yamlboard import query as q

MEMORY = "duckdb:///:memory:"


@pytest.fixture
def on(monkeypatch):
    """Counting, from nothing."""
    monkeypatch.setattr(metrics, "_on", True)
    monkeypatch.setattr(metrics, "_SERIES", {})
    monkeypatch.setattr(metrics, "_REPORTS", {"sales": "shop", "costs": metrics.JOINED})


def values(text: str | None = None) -> dict[str, float]:
    """Each sample that is not 0, without the histogram's buckets."""
    lines = (text or metrics.render(lambda: None)).splitlines()
    found = dict(line.rsplit(" ", 1) for line in lines if not line.startswith("#"))
    return {k: float(v) for k, v in found.items() if float(v) and "_bucket" not in k and "_sum" not in k
            and "build_info" not in k}


def port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url: str) -> tuple[int, str, str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.headers["Content-Type"], r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers["Content-Type"], e.read().decode()


# --- what is counted ---------------------------------------------------------------------------------------------

def test_off_nothing_is_counted(on, monkeypatch):
    monkeypatch.setattr(metrics, "_on", False)
    with logs.context(report="sales"):
        engine.run(engine.engine_for(MEMORY), q.Statement("SELECT 1 AS n", {}))
        metrics.hit()
    assert values() == {}


def test_a_query_an_error_a_time_limit_and_a_cancelled_one(on):
    db = engine.engine_for(MEMORY)
    with logs.context(report="sales"):
        engine.run(db, q.Statement("SELECT 1 AS n", {}))
        with pytest.raises(engine.DB_ERRORS):
            engine.run(db, q.Statement("SELECT nope", {}))

        def late(*_args):
            raise engine.TimeLimit(1)

        with pytest.raises(engine.TimeLimit):
            engine.execute(db, q.Statement("SELECT 1 AS n", {}), late)

        def left(*_args):
            raise engine.Cancelled

        with pytest.raises(engine.Cancelled):
            engine.execute(db, q.Statement("SELECT 1 AS n", {}), left)
    at = 'report="sales",datasource="shop"'
    assert values() == {f'yamlboard_queries_total{{{at},outcome="{o}"}}': 1 for o in metrics.OUTCOMES} | {
        f"yamlboard_query_duration_seconds_count{{{at}}}": 4}


def test_a_search_in_a_list_has_a_counter_of_its_own(on):
    """So that an alert on time limits does not ring for two letters typed."""
    metrics.declare({"sales": "shop"})
    with logs.context(report="sales", searched="customer"):
        metrics.ran(5, metrics.TIMEOUT)
        metrics.ran(0.01)
    at = 'report="sales",datasource="shop"'
    assert values() == {f'yamlboard_searches_total{{{at},outcome="{o}"}}': 1 for o in ("ok", "timeout")}


def test_the_series_of_a_report_start_together_at_0(on):
    with logs.context(report="sales"):
        metrics.hit()
    assert 'yamlboard_queries_total{report="sales",datasource="shop",outcome="error"} 0' in metrics.render(lambda: 0)


def test_the_buckets_add_up(on):
    with logs.context(report="sales"):
        for seconds in (0.001, 0.01, 0.2, 1000):
            metrics.ran(seconds)
    found = re.findall(r'_bucket\{.*le="(.+)"\} (\d+)', metrics.render(lambda: None))
    assert found[:4] == [("0.01", "2"), ("0.05", "2"), ("0.1", "2"), ("0.5", "3")] and found[-1] == ("+Inf", "4")
    assert found[-2] == ("300", "3")


def test_the_sources_of_a_joined_report_count_under_their_datasources(on):
    place = q.Joined((q.SourceQuery("a", "erp", MEMORY, "select 1 as n", (), (), 10),
                      q.SourceQuery("b", "timelog", MEMORY, "select 1 as n", (), (), 10)))
    with logs.context(report="costs"):
        engine.run(sources.engine_at(place), q.Statement("SELECT * FROM a JOIN b USING (n)", {}))
    counted = {k: n for k, n in values().items() if "queries_total" in k}
    assert counted == {f'yamlboard_queries_total{{report="costs",datasource="{d}",outcome="ok"}}': 1
                       for d in ("(joined)", "erp", "timelog")}


def test_a_name_that_is_no_report_of_the_folder_is_no_label(on):
    for name in ("typed by a reader", None):
        with logs.context(report=name, sub="u-1", email="ana@example.com", dashboard="Ana's own", view="Chart"):
            metrics.ran(0.1)
    assert values()['yamlboard_queries_total{report="(other)",datasource="(other)",outcome="ok"}'] == 2


def test_a_label_is_escaped(on):
    metrics.declare({'a"b\\c\nd': "x"})
    with logs.context(report='a"b\\c\nd'):
        metrics.hit()
    assert 'yamlboard_cache_hits_total{report="a\\"b\\\\c\\nd",datasource="x"} 1\n' in metrics.render(lambda: None)


def test_sessions_and_version():
    text = metrics.render(lambda: 3)
    assert "\nyamlboard_active_sessions 3\n" in text and f'yamlboard_build_info{{version="{__version__}"}} 1\n' in text
    assert "active_sessions" not in metrics.render(lambda: None)


def test_two_signed_in_readers_on_the_board(on, monkeypatch, tmp_path, warehouse_url, midday):
    """A page run by two readers: the second one's results come from the cache, and neither is named."""
    (tmp_path / "datasources.yml").write_text(yaml.safe_dump({"shop": warehouse_url}))
    (tmp_path / "access.yml").write_text("providers: [google]\n")
    (tmp_path / "secret-plan.yml").write_text(yaml.safe_dump({
        "id": "secret-plan", "title": "Orders", "datasource": "shop", "sql": "SELECT region, amount FROM sales.orders",
        "result_columns": [{"name": "region", "groupable": True, "filterable": True},
                           {"name": "amount", "type": "number", "measures": ["sum"]}],
        "view": {"rows": ["region"], "measures": [{"field": "amount", "aggregation": "sum"}]}}))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "missing_auth_packages", list)
    board._workspace.clear()
    board._access.clear()
    text = ""
    for name in ("ana", "bob"):
        monkeypatch.setattr(board, "claims", lambda name=name: {
            "iss": "https://accounts.google.com", "sub": f"id-{name}", "email": f"{name}@example.com",
            "email_verified": True, "name": name.title()})
        at = AppTest.from_file(str(EXAMPLES.parents[1] / "src/yamlboard/app.py"), default_timeout=30).run()
        assert not at.exception and not at.error
        text = metrics.render(lambda: None)
        if name == "ana":
            first = values(text)
    of = '{report="secret-plan",datasource="shop"'
    assert first[f'yamlboard_queries_total{of},outcome="ok"}}'] >= 2  # the columns' probe and the chart
    now = values(text)
    assert now[f'yamlboard_queries_total{of},outcome="ok"}}'] == first[f'yamlboard_queries_total{of},outcome="ok"}}']
    assert now[f"yamlboard_cache_hits_total{of}}}"] > first.get(f"yamlboard_cache_hits_total{of}}}", 0)
    assert not re.search(r"ana|bob|example\.com|North|google", text)


# --- where it listens --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("9464", ("127.0.0.1", 9464)), ("0.0.0.0:9464", ("0.0.0.0", 9464)), ("[::1]:80", ("::1", 80)),
    ("metrics.local:9464", ("metrics.local", 9464))])
def test_an_address(text, expected):
    assert metrics.address(text) == expected


@pytest.mark.parametrize("text", ["", ":9464", "0", "65536", "localhost", "::1:9464", "http://localhost:9464", "a b:1"])
def test_not_an_address(text):
    with pytest.raises(ValueError, match="PORT"):
        metrics.address(text)


def test_the_server_answers_metrics_and_nothing_else(on):
    at = port()
    stop = metrics.serve("127.0.0.1", at)
    try:
        status, kind, body = get(f"http://127.0.0.1:{at}/metrics")
        assert (status, kind) == (200, metrics.CONTENT_TYPE) and body.startswith("# HELP yamlboard_build_info")
        assert get(f"http://127.0.0.1:{at}/")[0] == 404
        with pytest.raises(OSError):
            metrics.serve("127.0.0.1", at)
    finally:
        stop()
    assert not metrics._on


def test_run_passes_the_address_on(monkeypatch, tmp_path, capsys):
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv(metrics.VAR, raising=False)
    run = ["run", str(tmp_path), "--log-dir", str(tmp_path)]
    assert cli.main(run) == 0
    assert metrics.VAR not in seen["env"] and seen["cmd"][1:4] == ["-m", "yamlboard", "streamlit"]

    assert cli.main([*run, "--metrics", "9464"]) == 0
    assert seen["env"][metrics.VAR] == "9464" and seen["cmd"][1:5] == ["-m", "yamlboard", "streamlit", "run"]
    said = capsys.readouterr().err
    assert "http://127.0.0.1:9464/metrics" in said and "whoever" not in said

    monkeypatch.setenv(metrics.VAR, "0.0.0.0:9464")
    assert cli.main(run) == 0 and seen["env"][metrics.VAR] == "0.0.0.0:9464"
    assert "whoever reaches it" in capsys.readouterr().err
    seen.clear()
    assert cli.main(["dev", "--log-dir", str(tmp_path)]) == 0 and metrics.VAR not in seen["env"]

    seen.clear()
    assert cli.main([*run, "--metrics", ""]) == 2 and cli.main([*run, "--metrics", ":9464"]) == 2 and not seen


def test_a_port_in_use_stops_the_board(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_run_streamlit", lambda argv: pytest.fail("started"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        monkeypatch.setenv(metrics.VAR, str(s.getsockname()[1]))
        monkeypatch.setenv(cli.SERVES, "1")
        assert cli.main(["streamlit", "run", "app.py"]) == 2
    assert "not starting" in capsys.readouterr().err


def test_an_answer_imports_nothing():
    """While the board starts, its main thread imports Streamlit: a request that did too could crash it."""
    code = ("import sys, urllib.request; from yamlboard import metrics; stop = metrics.serve('127.0.0.1', int(sys.argv[1])); "
            "before = set(sys.modules); said = urllib.request.urlopen(metrics.url('127.0.0.1', int(sys.argv[1]))).read().decode(); "
            "stop(); print('active_sessions 0' in said, sorted(m for m in set(sys.modules) - before if 'streamlit' in m))")
    done = subprocess.run([sys.executable, "-c", code, str(port())], capture_output=True, text=True, timeout=60,
                          check=False)
    assert done.stdout.strip() == "True []", done.stdout[-300:] + done.stderr


def test_the_board_answers_before_anybody_opens_it(tmp_path):
    at = port()
    out = tmp_path / "out"
    with out.open("w") as f:
        proc = subprocess.Popen([sys.executable, "-m", "yamlboard", "run", str(EXAMPLES), "--log-dir", str(tmp_path),
                                 "--metrics", str(at), "--server.port", str(port()), "--server.headless", "true",
                                 "--server.address", "127.0.0.1", "--browser.serverAddress", "localhost"],
                                stdout=f, stderr=subprocess.STDOUT)
    try:
        until = time.monotonic() + 30
        while True:
            try:
                body = get(f"http://127.0.0.1:{at}/metrics")[2]
                if "active_sessions 0" in body and "view your Streamlit app" in out.read_text():
                    break
            except urllib.error.URLError:
                pass
            assert proc.poll() is None and time.monotonic() < until, out.read_text()
            time.sleep(0.1)
    finally:
        proc.terminate()
        proc.wait(15)
