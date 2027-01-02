"""``yamlboard run --hints``: who may ask for a look, what is read of the request, and what a flood costs."""

import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from tests.conftest import EXAMPLES
from yamlboard import cli, engine, hints, metrics, versions

TOKEN, NEXT = "a" * 32, "b" * 40


@pytest.fixture
def looked(monkeypatch):
    """How many times the versions were asked to look."""
    calls = []

    class Known:
        def called(self):
            calls.append(1)

        def figures(self):
            return {}

    monkeypatch.setattr(versions, "_shared", Known())
    return calls


@pytest.fixture
def at(monkeypatch, looked):
    monkeypatch.setenv(hints.TOKEN_VAR, TOKEN)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    stop = hints.serve("127.0.0.1", port)
    yield port
    stop()


def send(port, text, wait=10):
    """The whole answer to ``text``, sent as it is."""
    with socket.create_connection(("127.0.0.1", port), timeout=wait) as s:
        s.sendall(text if isinstance(text, bytes) else text.encode())
        out = b""
        try:
            while more := s.recv(4096):
                out += more
        except ConnectionResetError:
            pass
        return out.decode()


def post(port, token=TOKEN, path="/look", method="POST", more="", body=""):
    auth = f"Authorization: Bearer {token}\r\n" if token is not None else ""
    return send(port, f"{method} {path} HTTP/1.1\r\nHost: x\r\n{auth}{more}\r\n{body}")


def status(answer):
    return int(answer.split(" ")[1])


# --- who may ask -------------------------------------------------------------------------------------------------------


def test_the_right_token_asks_for_a_look_and_learns_nothing(at, looked):
    assert post(at) == "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n"
    assert looked == [1] and hints.counts() == {"accepted": 1, "refused": 0, "invalid": 0}
    request = urllib.request.Request(f"http://127.0.0.1:{at}/look", method="POST", headers={"authorization": f"bearer {TOKEN}"})
    with urllib.request.urlopen(request, timeout=10) as r:
        assert r.status == 204 and r.read() == b""


@pytest.mark.parametrize("token", [None, "", "a" * 31, "a" * 33, "A" * 32, f"{TOKEN}, {NEXT}", "é" * 32, TOKEN + "\0"])
def test_any_other_token_is_refused_and_costs_no_look(at, looked, token):
    answer = post(at, token)
    assert status(answer) == 401 and "WWW-Authenticate: Bearer" in answer
    assert not looked and hints.counts()["refused"] == 1


def test_two_tokens_in_one_request_are_refused(at, looked):
    assert status(post(at, more=f"Authorization: Bearer {NEXT}\r\n")) == 401 and not looked


@pytest.mark.parametrize(("method", "path", "code"), [
    ("GET", "/look", 405), ("PUT", "/look", 405), ("HEAD", "/look", 405), ("POST", "/", 404), ("POST", "/look/", 404), ("POST", "/look?a=1", 404),
    ("GET", "/metrics", 404), ("POST", "http://x/look", 404), ("post", "/look", 405)])
def test_nothing_else_exists(at, looked, method, path, code):
    answer = post(at, method=method, path=path)
    assert status(answer) == code and ("Allow: POST" in answer) == (code == 405)
    assert not looked and hints.counts()["invalid"] == 1


def test_two_tokens_are_accepted_while_one_replaces_the_other(at, looked, monkeypatch, tmp_path):
    monkeypatch.setenv(hints.TOKEN_VAR, f"{NEXT}, {TOKEN}")
    assert [status(post(at, t)) for t in (TOKEN, NEXT, f"{NEXT}, {TOKEN}")] == [204, 204, 401]
    secret = tmp_path / "hint"
    secret.write_text(NEXT + "\n")
    monkeypatch.setenv(hints.TOKEN_VAR, f"${{file:{secret}}}")
    assert [status(post(at, t)) for t in (TOKEN, NEXT)] == [401, 204]
    secret.write_text(TOKEN)
    assert [status(post(at, t)) for t in (TOKEN, NEXT)] == [204, 401], "a file is read at each call"


def test_a_token_that_cannot_be_read_refuses_everybody_and_is_said_once(at, looked, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(hints.TOKEN_VAR, f"${{file:{tmp_path / 'gone'}}}")
    assert [status(post(at, t)) for t in (TOKEN, "", None)] == [401] * 3 and not looked
    assert caplog.text.count("every call is refused") == 1


@pytest.mark.parametrize(("value", "said"), [
    ("", "set YAMLBOARD_HINT_TOKEN"), ("hunter2", "32 characters at least"), (f"{TOKEN},hunter2", "32 characters at least"),
    (f"{TOKEN},{NEXT},{'c' * 32}", "one token, or two"), ("${NOT_SET_HERE}", "NOT_SET_HERE is not set"), ("hunter2 " * 8, "without a space"),
    ("é" * 40, "ASCII"), (",", "one token")])
def test_a_token_that_would_not_do_stops_the_board(monkeypatch, tmp_path, capsys, value, said):
    monkeypatch.setenv(hints.TOKEN_VAR, value)
    monkeypatch.setattr(cli, "_call", lambda cmd, env: pytest.fail("started"))
    assert cli.main(["run", str(tmp_path), "--log-dir", str(tmp_path), "--hints", "9465"]) == 2
    err = capsys.readouterr().err
    assert said in err and "hunter2" not in err and TOKEN not in err


def test_the_token_is_taken_out_of_messages(at, monkeypatch):
    monkeypatch.setattr(engine, "_SECRETS", {})
    post(at)
    assert engine.redact(f"cannot connect to x?{TOKEN}") == "cannot connect to x?${YAMLBOARD_HINT_TOKEN}"


# --- what is read ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["\r\n\r\n", "hello\r\n\r\n", "POST /look\r\n\r\n", "POST  /look HTTP/1.1\r\n\r\n", "POST /look SMTP\r\n\r\n"])
def test_what_is_not_http(at, looked, text):
    assert status(send(at, text)) == 400 and not looked


def test_long_headers_are_not_read(at, looked):
    assert status(post(at, more="X: " + "x" * (hints.MAX_HEAD - 150) + "\r\n")) == 204
    assert status(post(at, more="X: " + "x" * hints.MAX_HEAD + "\r\n")) == 431 and looked == [1]


def test_a_body_is_not_waited_for_nor_takes_the_answer_back(at, looked):
    assert status(post(at, more="Content-Length: 1000000000\r\n")) == 204
    assert status(post(at, more="Content-Length: 40000\r\n", body="x" * 40000)) == 204


def test_a_slow_request_ends_in_time_however_it_trickles(at, looked, monkeypatch):
    monkeypatch.setattr(hints, "SECONDS", 0.5)
    start = time.monotonic()
    with socket.create_connection(("127.0.0.1", at), timeout=10) as s:
        s.settimeout(0.1)
        got = b""
        while not got and time.monotonic() - start < 5:
            s.sendall(b"P")  # a byte at a time, each one in time
            try:
                got = s.recv(100)
            except TimeoutError:
                continue
    assert b" 408 " in got and time.monotonic() - start < 2 and not looked


def test_silent_callers_do_not_take_all_the_threads(at, looked, monkeypatch):
    monkeypatch.setattr(hints, "SECONDS", 1)
    silent = [socket.create_connection(("127.0.0.1", at), timeout=10) for _ in range(hints.AT_ONCE + 20)]
    time.sleep(0.2)
    assert sum("process_request_thread" in t.name for t in threading.enumerate()) <= hints.AT_ONCE
    for s in silent:
        s.close()
    until = time.monotonic() + 5
    while not (answer := send(at, f"POST /look HTTP/1.1\r\nAuthorization: Bearer {TOKEN}\r\n\r\n")):
        assert time.monotonic() < until
        time.sleep(0.05)
    assert status(answer) == 204, "and it answers again once they are gone"


@pytest.mark.skipif(sys.platform != "linux", reason="only there is all of 127.0.0.0/8 this machine")
def test_one_address_does_not_take_the_room_of_the_others(at, looked):
    silent = [socket.create_connection(("127.0.0.1", at), timeout=10) for _ in range(hints.AT_ONCE)]
    time.sleep(0.2)
    assert sum("process_request_thread" in t.name for t in threading.enumerate()) == hints.EACH
    with socket.create_connection(("127.0.0.1", at), timeout=10, source_address=("127.0.0.2", 0)) as s:
        s.sendall(f"POST /look HTTP/1.1\r\nAuthorization: Bearer {TOKEN}\r\n\r\n".encode())
        assert b" 204 " in s.recv(100)
    for s in silent:
        s.close()


# --- a flood -----------------------------------------------------------------------------------------------------------


def test_a_flood_is_a_look_a_second_and_a_line_a_second(monkeypatch, caplog):
    caplog.set_level(logging.INFO, "yamlboard")
    clock = [1000.0]
    found = versions.Versions(threads=False, clock=lambda: clock[0])
    asked = []
    ask = lambda begun: asked.append(1) or [[("v", 1)]]
    found.now("d", "w", "q", ask, 3600)
    found.turn()
    monkeypatch.setattr(versions, "_shared", found)
    monkeypatch.setenv(hints.TOKEN_VAR, TOKEN)
    calls = hints._Calls(clock=lambda: clock[0])
    head = f"POST /look HTTP/1.1\r\nAuthorization: Bearer {TOKEN}".encode()
    clock[0] += 10
    caplog.clear()
    for _ in range(1000):
        assert hints.answer(head, calls, "10.0.0.9") == 204
        found.turn()
        clock[0] += 0.01
    assert len(asked) <= 1 + 11
    lines = [r.getMessage() for r in caplog.records]
    assert 10 <= len(lines) <= 11 and all("10.0.0.9" in x and TOKEN not in x for x in lines) and " more since the last line" in lines[1]


def test_refused_calls_are_a_line_a_second_without_what_they_sent(monkeypatch, caplog):
    caplog.set_level(logging.INFO, "yamlboard")
    monkeypatch.setenv(hints.TOKEN_VAR, TOKEN)
    clock = [1000.0]
    calls = hints._Calls(clock=lambda: clock[0])
    for _ in range(12):
        assert hints.answer(f"POST /look HTTP/1.1\r\nAuthorization: Bearer {NEXT}".encode(), calls, "10.0.0.9") == 401
        clock[0] += 0.25
    calls.told(hints.ACCEPTED, "10.0.0.8")
    *lines, accepted = [r.getMessage() for r in caplog.records]
    assert len(lines) == 3 and NEXT not in caplog.text
    assert lines[1].startswith("hint from 10.0.0.9: refused") and lines[1].endswith("(3 more since the last line)")
    assert accepted == "hint from 10.0.0.8: looking at the versions in use", "each kind has its own line"


def test_an_error_of_ours_is_said_once_by_its_type(at, monkeypatch, caplog):
    monkeypatch.setattr(hints, "_look", lambda: {}[TOKEN])
    assert [post(at), post(at)] == ["", ""]
    assert caplog.text.count("hints: a call failed: KeyError") == 1 and TOKEN not in caplog.text


def test_before_any_page_a_call_is_accepted(monkeypatch):
    monkeypatch.setattr(versions, "_shared", None)
    monkeypatch.setenv(hints.TOKEN_VAR, TOKEN)
    assert hints.answer(f"POST /look HTTP/1.1\r\nAuthorization: Bearer {TOKEN}".encode(), hints._Calls(), "x") == 204


def test_the_metrics_count_the_calls(at, looked):
    post(at)
    post(at, "no")
    post(at, path="/")
    said = metrics.render(lambda: 0)
    for outcome in hints.OUTCOMES:
        assert f'yamlboard_hints_total{{outcome="{outcome}"}} 1' in said
    assert TOKEN not in said


# --- the command -------------------------------------------------------------------------------------------------------


def test_run_passes_the_address_on(monkeypatch, tmp_path, capsys):
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    monkeypatch.delenv(hints.VAR, raising=False)
    monkeypatch.delenv(metrics.VAR, raising=False)
    monkeypatch.setenv(hints.TOKEN_VAR, TOKEN)
    run = ["run", str(tmp_path), "--log-dir", str(tmp_path)]
    assert cli.main(run) == 0 and hints.VAR not in seen["env"]
    assert cli.main([*run, "--hints", "9465"]) == 0
    assert seen["env"][hints.VAR] == "9465" and seen["cmd"][1:5] == ["-m", "yamlboard", "streamlit", "run"]
    said = capsys.readouterr().err
    assert "http://127.0.0.1:9465/look" in said and "plain HTTP" not in said and TOKEN not in said
    monkeypatch.setenv(hints.VAR, "0.0.0.0:9465")
    assert cli.main(run) == 0 and "plain HTTP" in capsys.readouterr().err
    assert cli.main(["dev", "--log-dir", str(tmp_path)]) == 0 and hints.VAR not in seen["env"]
    seen.clear()
    assert cli.main([*run, "--hints", ":9465"]) == 2 and not seen


def test_a_port_in_use_stops_the_board(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_run_streamlit", lambda argv: pytest.fail("started"))
    monkeypatch.setenv(hints.TOKEN_VAR, TOKEN)
    monkeypatch.delenv(metrics.VAR, raising=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        monkeypatch.setenv(hints.VAR, str(s.getsockname()[1]))
        monkeypatch.setenv(cli.SERVES, "1")
        assert cli.main(["streamlit", "run", "app.py"]) == 2
    assert "not starting" in capsys.readouterr().err


def test_an_answer_imports_nothing():
    """While the board starts, its main thread imports Streamlit: a request that did too could crash it."""
    code = ("import os, sys, socket; from yamlboard import hints; stop = hints.serve('127.0.0.1', int(sys.argv[1])); before = set(sys.modules);"
            "s = socket.create_connection(('127.0.0.1', int(sys.argv[1])));"
            "s.sendall(b'POST /look HTTP/1.1\\r\\nAuthorization: Bearer ' + os.environ[hints.TOKEN_VAR].encode() + b'\\r\\n\\r\\n');"
            "said = s.recv(100); stop(); print(said[:12], sorted(set(sys.modules) - before))")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    done = subprocess.run([sys.executable, "-c", code, str(port)], capture_output=True, text=True, timeout=60, check=False,
                          env={**os.environ, hints.TOKEN_VAR: TOKEN})
    assert done.stdout.strip() == "b'HTTP/1.1 204' []", done.stdout[-300:] + done.stderr


def test_the_board_answers_before_anybody_opens_it(tmp_path):
    ports = []
    for _ in range(2):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            ports.append(s.getsockname()[1])
    out = tmp_path / "out"
    with out.open("w") as f:
        proc = subprocess.Popen([sys.executable, "-m", "yamlboard", "run", str(EXAMPLES), "--log-dir", str(tmp_path), "--hints", str(ports[0]),
                                 "--server.port", str(ports[1]), "--server.headless", "true", "--server.address", "127.0.0.1"],
                                stdout=f, stderr=subprocess.STDOUT, env={**os.environ, hints.TOKEN_VAR: TOKEN})
    try:
        until = time.monotonic() + 30
        while True:
            try:
                assert status(post(ports[0])) == 204
                with urllib.request.urlopen(f"http://127.0.0.1:{ports[1]}/_stcore/health", timeout=5) as r:
                    assert r.status == 200
                break
            except (ConnectionError, urllib.error.URLError):
                assert proc.poll() is None and time.monotonic() < until, out.read_text()
                time.sleep(0.1)
        with pytest.raises(urllib.error.HTTPError) as e:  # the readers' port knows nothing of it
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{ports[1]}/look", method="POST"), timeout=5)
        assert e.value.code in (403, 404, 405)
    finally:
        proc.terminate()
        proc.wait(15)
    assert TOKEN not in out.read_text()
