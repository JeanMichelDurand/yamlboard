"""The pages on Databricks Apps and Snowflake, whose files no platform has run: what they say is tried here."""

import base64
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
import yaml

from yamlboard import engine

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs" / "how-to"
APP = "my-board-1234567890123456.aws.databricksapps.com"  # as the page writes it


def blocks(page: str, language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```", (DOCS / page).read_text("utf-8"), re.DOTALL | re.MULTILINE)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def websocket(port: int, origin: str, *headers: str) -> str:
    """The status of the board's websocket, asked for as a proxy that writes its own ``Host`` would."""
    lines = ["GET /_stcore/stream HTTP/1.1", f"Host: 127.0.0.1:{port}", "Upgrade: websocket", "Connection: Upgrade",
             f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}", "Sec-WebSocket-Version: 13",
             f"Origin: {origin}", *headers, "", ""]
    with socket.create_connection(("127.0.0.1", port), 10) as s:
        s.sendall("\r\n".join(lines).encode())
        return s.recv(300).split(b"\r\n")[0].decode().split()[1]


def snowflake_args() -> list[str]:
    [spec] = [yaml.safe_load(b) for b in blocks("snowflake-services.md", "yaml") if b.startswith("spec:")]
    [container], [endpoint] = spec["spec"]["containers"], spec["spec"]["endpoints"]
    image = (ROOT / "Dockerfile").read_text("utf-8")
    assert f"EXPOSE {endpoint['port']}\n" in image and container["readinessProbe"]["port"] == endpoint["port"]
    assert container["readinessProbe"]["path"] in image
    assert 'ENTRYPOINT ["yamlboard"]' in image      # `args` come after it
    return [a.replace("ADDRESS", APP) for a in container["args"]] + ["--server.port=$DATABRICKS_APP_PORT", "--server.headless=true"]


def databricks_args() -> list[str]:
    [app] = [yaml.safe_load(b) for b in blocks("databricks-apps.md", "yaml") if b.startswith("command:")]
    assert app["command"][0] == "yamlboard" and app["command"][-1].endswith(APP)
    assert {"name": "YAMLBOARD_LOG_DIR", "value": "-"} in app["env"]
    return app["command"][1:]


@pytest.mark.parametrize("arguments", [databricks_args, snowflake_args])
def test_the_page_s_command_starts_a_board_that_a_proxy_can_serve(arguments, tmp_path):
    port = free_port()
    (tmp_path / "reports").mkdir()
    args = [a.replace("$DATABRICKS_APP_PORT", str(port)).replace("/reports", str(tmp_path / "reports")) for a in arguments()]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("STREAMLIT_", "YAMLBOARD_"))}
    env |= {"YAMLBOARD_LOG_DIR": "-", "PYTHONPATH": str(ROOT / "src")}
    board = subprocess.Popen([sys.executable, "-m", "yamlboard.cli", *args], cwd=tmp_path, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            try:
                assert urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=5).read() == b"ok"
                break
            except OSError:
                assert board.poll() is None, "the board stopped"
                time.sleep(0.5)
        else:
            pytest.fail("the board does not answer")
        made_up = ("X-Forwarded-Email: ana@example.com", "Sf-Context-Current-User: ANA")
        assert websocket(port, f"https://{APP}", *made_up) == "101"
        assert websocket(port, "https://other.example.com", *made_up) == "403"
    finally:
        board.terminate()
        board.wait(20)


def test_the_snowflake_url_gives_the_driver_what_the_container_has(tmp_path, monkeypatch):
    pytest.importorskip("snowflake.sqlalchemy")
    [text] = [b for b in blocks("snowflake-services.md", "yaml") if "datasources.yml" in b]
    token = tmp_path / "token"
    url = yaml.safe_load(text)["sf"].replace("/snowflake/session/token", str(token))
    monkeypatch.setenv("SNOWFLAKE_HOST", "snowflake.example.snowflakecomputing.com")
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "ABC12345")

    def driver() -> dict:
        built = engine.engine_for(url)
        return built.dialect.create_connect_args(built.url)[1]

    token.write_text("ver:1+a/b==")
    given = driver()
    assert (given["host"], given["account"], given["authenticator"], given["token"], given["warehouse"]) == (
        "snowflake.example.snowflakecomputing.com", "ABC12345", "oauth", "ver:1+a/b==", "REPORTING_WH")
    token.write_text("ver:2")       # Snowflake rewrites the file every few minutes
    assert driver()["token"] == "ver:2"
