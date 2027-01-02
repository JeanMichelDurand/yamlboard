"""How the server of ``yamlboard run`` and ``dev`` is set up before Streamlit runs it."""

import ast
import asyncio
import contextlib
import gzip
import os
import socket
import ssl
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path
from typing import Any

import pytest
import streamlit

from tests.conftest import EXAMPLES
from yamlboard import cli, listening

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "tests" / "fixtures" / "accepted_server.py"


def certificate(folder: Path) -> list[str]:
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key, name, now = ec.generate_private_key(ec.SECP256R1()), x509.Name([]), datetime.now(timezone.utc)
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]), critical=True).sign(key, hashes.SHA256()))
    (folder / "cert.pem").write_bytes(made.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return [f"--server.sslCertFile={folder / 'cert.pem'}", f"--server.sslKeyFile={folder / 'key.pem'}"]


def asked(address: str, port: int, secure: bool, then: Callable[[socket.socket], Any]) -> Any:
    """``then`` of a connection on which the server has answered."""
    with (socket.create_connection((address, port), timeout=10) as plain,
          ssl._create_unverified_context().wrap_socket(plain) if secure else contextlib.nullcontext(plain) as s):
        s.sendall(b"GET /_stcore/health HTTP/1.1\r\nHost: localhost\r\n\r\n")
        assert s.recv(100).startswith(b"HTTP/1.1 200")
        return then(s)


LARGEST = max((Path(streamlit.__file__).parent / "static" / "static" / "js").glob("*.js"), key=lambda p: p.stat().st_size)


def script(address: str, port: int, secure: bool, coding: str) -> bytes:
    """One of Streamlit's files as the board sends it, which must be compressed for who takes it, and for them alone."""
    with (socket.create_connection((address, port), timeout=30) as plain,
          ssl._create_unverified_context().wrap_socket(plain) if secure else contextlib.nullcontext(plain) as s):
        s.sendall(f"GET /static/js/{LARGEST.name} HTTP/1.1\r\nHost: localhost\r\nAccept-Encoding: {coding}\r\nConnection: close\r\n\r\n".encode())
        head, _, body = b"".join(iter(lambda: s.recv(65536), b"")).partition(b"\r\n\r\n")
    assert (b"content-encoding: gzip" in head.lower()) is (coding == "gzip")
    return gzip.decompress(body) if coding == "gzip" else body


@pytest.mark.skipif(sys.platform != "linux", reason="seen on Linux only: an accepted connection takes the listening socket's option")
@pytest.mark.parametrize(("command", "address", "secure"), [
    (["run", str(EXAMPLES)], "127.0.0.1", False), (["dev"], "127.0.0.1", False), (["run", str(EXAMPLES)], "::1", False),
    (["run", str(EXAMPLES)], "127.0.0.1", True)], ids=["run", "dev", "ipv6", "certificate"])
def test_every_connection_sends_small_answers_at_once(monkeypatch, tmp_path, command, address, secure):
    """Streamlit leaves TCP_NODELAY off: each small file then took 44 ms."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        with socket.socket(family) as s:
            s.bind((address, 0))
            port = s.getsockname()[1]
    except OSError:
        pytest.skip(f"no {address} here")
    given = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: given.update(cmd=cmd, env=env) or 0)
    assert cli.main([*command, "--log-dir", str(tmp_path), f"--server.port={port}", "--server.headless=true",
                     f"--server.address={address}", *(certificate(tmp_path) if secure else [])]) == 0
    assert given["cmd"][:3] == [sys.executable, "-m", "yamlboard"]
    with (tmp_path / "err.txt").open("wb") as err, subprocess.Popen(
            [sys.executable, str(SERVER), *given["cmd"][3:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True,
            env=given["env"] | {"PYTHONPATH": f"{ROOT / 'src'}:{ROOT}"}) as process:
        try:
            end = time.monotonic() + 60
            while True:  # a connection made before the server answers does not have the option
                try:
                    asked(address, port, secure, lambda s: None)
                    break
                except OSError:
                    assert process.poll() is None and time.monotonic() < end, (tmp_path / "err.txt").read_text("utf-8")
                    time.sleep(0.1)

            def no_delay(s: socket.socket) -> str:
                process.stdin.write(f"{s.getsockname()[1]}\n")
                process.stdin.flush()
                while not (said := process.stdout.readline()).startswith("NO_DELAY"):
                    assert said, (tmp_path / "err.txt").read_text("utf-8")
                return said.split()[1]

            assert int(asked(address, port, secure, no_delay))
            assert script(address, port, secure, "gzip") == script(address, port, secure, "identity") == LARGEST.read_bytes()
        finally:
            process.kill()
    assert "not known" not in (tmp_path / "err.txt").read_text("utf-8")


def test_the_pages_are_loaded_before_the_server_starts():
    """And nothing of theirs needs a page, or writes a line, to be loaded."""
    done = subprocess.run([sys.executable, "-c", """import sys
from streamlit.web import cli
cli.main = lambda args, prog_name: print(*[m in sys.modules for m in ("pandas", "altair", "sqlalchemy", "yamlboard.board")]) or 0
from yamlboard.cli import main
sys.exit(main(["streamlit", "run", "app.py"]))"""], capture_output=True, text=True, timeout=60, check=False,
                          env={**os.environ, cli.SERVES: "1"})
    assert (done.returncode, done.stdout.split(), done.stderr) == (0, ["True"] * 4, "")


def test_a_page_that_does_not_load_does_not_stop_the_server(monkeypatch):
    monkeypatch.setattr(listening, "PAGES", ("yamlboard.nothing_here", "yamlboard.board"))
    listening.load()


def test_a_server_that_changed_is_left_as_it_is(monkeypatch, capsys):
    from uvicorn import Server

    async def startup(self):
        """Without its sockets."""

    monkeypatch.setattr(Server, "startup", startup)
    listening.set_up_server()
    assert Server.startup is startup
    assert capsys.readouterr().err.count("TCP_NODELAY not set") == 1


def test_a_socket_that_is_not_tcp_and_none_are_passed_on(monkeypatch):
    from uvicorn import Server

    seen = []

    async def startup(self, sockets=None):
        seen.append(sockets)

    monkeypatch.setattr(Server, "startup", startup)
    listening.set_up_server()
    a, b = socket.socketpair()
    with a, b:
        asyncio.run(Server.startup(None, sockets=[a]))
        asyncio.run(Server.startup(None))
    assert seen == [[a], None]


def test_no_page_shows_a_bare_expression():
    """Streamlit's magic, which would show it, is off (``cli._streamlit``)."""
    package = ROOT / "src" / "yamlboard"
    pages = [package / "app.py", package / "dev.py", package / "lite" / "app.py", ROOT / "examples" / "streamlit-cloud" / "streamlit_app.py",
             *package.glob("*_pages/*.py")]
    assert len(pages) > 8
    for page in pages:
        tree = ast.parse(page.read_text(encoding="utf-8"))
        holders = [n for n in ast.walk(tree) if isinstance(n, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)]
        docs = {id(n.body[0]) for n in holders if ast.get_docstring(n) is not None}
        bare = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Expr) and id(n) not in docs
                and not isinstance(n.value, ast.Call | ast.Await | ast.Yield | ast.YieldFrom)]
        assert not bare, f"{page}: lines {bare}"


def test_a_library_that_stops_python_is_named(monkeypatch, capsys):
    monkeypatch.setattr(listening.importlib, "import_module", lambda name: sys.exit(3))
    with pytest.raises(SystemExit):
        listening.load()
    assert capsys.readouterr().err == "yamlboard: not starting: yamlboard.board, or a library it loads, asked to stop\n"


def test_a_slow_load_says_so(monkeypatch, capfd):
    monkeypatch.setattr(listening, "SLOW", 0.05)
    monkeypatch.setattr(listening.importlib, "import_module", lambda name: time.sleep(0.5) if name == "yamlboard.board" else None)
    listening.load()
    assert capfd.readouterr().err == "yamlboard: still loading yamlboard.board; the board answers after that\n"


@pytest.mark.skipif(os.name != "posix", reason="a signal sent as Ctrl+C does")
def test_ctrl_c_while_it_loads_ends_it_without_a_word():
    """It printed the traceback of an import."""
    done = subprocess.run([sys.executable, "-c", """import importlib, os, signal, sys, time
from yamlboard.cli import main
importlib.import_module = lambda name: (os.kill(os.getpid(), signal.SIGINT), time.sleep(30))
sys.exit(main(["streamlit", "run", "app.py"]))"""], capture_output=True, text=True, timeout=25, check=False, env={**os.environ, cli.SERVES: "1"})
    assert (done.returncode, done.stdout, done.stderr) == (130, "", "")
