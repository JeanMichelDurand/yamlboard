"""Two replicas behind a load balancer (tests/replicas/compose.yml), and the Kubernetes example they stand for.

The live tests speak the board's own websocket protocol, as a browser does: a cookie from the page, then
``_stcore/stream`` with the session's id when it reconnects. They need the replicas running, and
``YAMLBOARD_TEST_REPLICAS_URL`` (CI's job `replicas`).
"""

import re
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from tests.conftest import db_url
from yamlboard import cli

ROOT = Path(__file__).resolve().parents[1]
KUBERNETES = ROOT / "examples" / "kubernetes"
COMPOSE = ROOT / "tests" / "replicas" / "compose.yml"
OPEN = "Open them as their YAML sets them"  # the button for a browser that keeps nothing, as this client


def manifests() -> dict[str, dict]:
    return {m["kind"]: m for m in yaml.safe_load_all((KUBERNETES / "board.yaml").read_text(encoding="utf-8"))}


# --- the example, without a server --------------------------------------------------------------------------------------

def test_the_example_runs_the_image_as_the_dockerfile_builds_it():
    pod = manifests()["Deployment"]["spec"]["template"]["spec"]
    board = pod["containers"][0]
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert f"--uid {pod['securityContext']['runAsUser']} " in dockerfile
    assert f"EXPOSE {board['ports'][0]['containerPort']}" in dockerfile
    assert "/_stcore/health" in dockerfile
    assert {p["httpGet"]["path"] for k, p in board.items() if k.endswith("Probe")} == {"/_stcore/health"}
    paths = {m["name"]: m["mountPath"] for m in board["volumeMounts"]}
    assert paths == {"reports": "/reports", "signin": "/app/.streamlit", "tmp": "/tmp"}
    assert 'CMD ["run", "/reports"' in dockerfile and "WORKDIR /app" in dockerfile


def test_the_example_s_names_agree():
    m = manifests()
    pod = m["Deployment"]["spec"]["template"]
    labels = pod["metadata"]["labels"].items()
    for selector in (m["Deployment"]["spec"]["selector"]["matchLabels"], m["Service"]["spec"]["selector"],
                     m["PodDisruptionBudget"]["spec"]["selector"]["matchLabels"]):
        assert selector.items() <= labels
    ingress = m["Ingress"]["spec"]
    host = ingress["rules"][0]["host"]
    assert ingress["tls"][0]["hosts"] == [host]  # the sticky cookie is `secure`: without TLS it is never sent back
    assert {"name": "STREAMLIT_BROWSER_SERVER_ADDRESS", "value": host} in pod["spec"]["containers"][0]["env"]
    assert ingress["rules"][0]["http"]["paths"][0]["backend"]["service"]["name"] == m["Service"]["metadata"]["name"]
    assert m["Service"]["metadata"]["annotations"]["traefik.ingress.kubernetes.io/service.sticky.cookie"] == "true"
    made = yaml.safe_load((KUBERNETES / "kustomization.yaml").read_text(encoding="utf-8"))["configMapGenerator"][0]
    volumes = {v["name"]: v for v in pod["spec"]["volumes"]}
    assert volumes["reports"]["configMap"]["name"] == made["name"]
    assert sorted(made["files"]) == sorted(f"reports/{p.name}" for p in (KUBERNETES / "reports").iterdir())


def test_the_example_s_reports_run():
    assert cli.main(["check", str(KUBERNETES / "reports")]) == 0


def test_the_replicas_ci_starts_are_as_locked_as_the_example_s():
    pod = manifests()["Deployment"]["spec"]["template"]["spec"]
    board = pod["containers"][0]
    a = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]["a"]
    assert a["read_only"] is board["securityContext"]["readOnlyRootFilesystem"] is True
    assert a["cap_drop"] == board["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert a["user"] == f"{pod['securityContext']['runAsUser']}:{pod['securityContext']['runAsGroup']}"
    assert a["tmpfs"] == [m["mountPath"] for m in board["volumeMounts"] if not m.get("readOnly")]
    assert {"name": "YAMLBOARD_LOG_DIR", "value": a["environment"]["YAMLBOARD_LOG_DIR"]} in board["env"]


# --- live ---------------------------------------------------------------------------------------------------------------

class Reader:
    """One browser: its cookies, its session, and what the last run of the page showed."""

    def __init__(self, base: str):
        import httpx

        self.base = base
        self.http = httpx.Client(base_url=base, trust_env=False)
        assert self.http.get("/").status_code == 200
        self.session = None
        self.shown = ""
        self.buttons: dict[str, str] = {}

    def run(self, click: str | None = None) -> str:
        """Connect, as after a lost connection when there is a session, run the page, disconnect. The session's id."""
        from streamlit.proto.BackMsg_pb2 import BackMsg
        from streamlit.proto.ForwardMsg_pb2 import ForwardMsg
        from websockets.sync.client import connect

        ask = BackMsg()
        ask.rerun_script.query_string = "report=Sales"
        if click:
            ask.rerun_script.widget_states.widgets.add(id=self.buttons[click], trigger_value=True)
        known = [self.session] if self.session else []
        cookies = "; ".join(f"{k}={v}" for k, v in self.http.cookies.items())
        shown = []
        with connect(self.base.replace("http", "ws", 1) + "/_stcore/stream", max_size=None, proxy=None,
                     subprotocols=["streamlit", "PLACEHOLDER_AUTH_TOKEN", *known],
                     additional_headers={"Cookie": cookies}) as ws:
            ws.send(ask.SerializeToString())
            while True:
                said = ForwardMsg.FromString(ws.recv(timeout=60))
                kind = said.WhichOneof("type")
                if kind == "new_session":
                    self.session = said.new_session.initialize.session_id
                    shown.clear()  # a page that reruns itself starts again
                elif kind == "delta":
                    shown.append(str(said.delta))
                    if said.delta.new_element.WhichOneof("type") == "button":
                        self.buttons[said.delta.new_element.button.label] = said.delta.new_element.button.id
                elif kind == "script_finished" and said.script_finished != ForwardMsg.FINISHED_EARLY_FOR_RERUN:
                    break
        self.shown = "\n".join(shown)
        return self.session

    @property
    def chart(self) -> bool:
        return "arrow_vega_lite_chart" in self.shown or "vega_lite_chart" in self.shown


def port(url: str, n: int) -> str:
    """Another port of the compose file: 8601 without stickiness, 8602 and 8603 each replica alone."""
    return re.sub(r":\d+$", f":{n}", url.rstrip("/"))


def open_board(base: str) -> Reader:
    reader = Reader(base)
    reader.run()
    assert not reader.chart
    reader.run(click=OPEN)
    assert reader.chart, reader.shown[:2000]
    return reader


@pytest.mark.db("replicas")
def test_a_reader_who_reconnects_finds_their_session():
    readers = [open_board(db_url("replicas")) for _ in range(4)]
    assert len({r.http.cookies["yamlboard_replica"] for r in readers}) == 2  # both replicas serve
    for reader in readers:
        for _ in range(5):
            before = reader.session
            assert reader.run() == before
            assert reader.chart  # what they clicked is remembered: the board does not ask again


@pytest.mark.db("replicas")
def test_without_the_cookie_the_session_is_lost():
    """What the test above would miss if one replica, or a shared state, answered for both."""
    base = port(db_url("replicas"), 8601)
    reader = Reader(base)
    sessions = [reader.run() for _ in range(4)]
    assert len(set(sessions)) > 1


@pytest.mark.db("replicas")
def test_a_reader_whose_replica_stops_goes_on_with_the_other():
    base = db_url("replicas")
    reader = open_board(base)
    session, cookie = reader.session, reader.http.cookies["yamlboard_replica"]
    # Each replica is asked for the session, alone: the one that knows it is the reader's.
    theirs = [s for s, n in (("a", 8602), ("b", 8603)) if _knows(port(base, n), session)]
    assert len(theirs) == 1
    compose = ["docker", "compose", "-f", str(COMPOSE)]
    try:
        subprocess.run([*compose, "stop", *theirs], check=True, capture_output=True)
        end = time.monotonic() + 30
        while reader.http.get("/_stcore/health").status_code != 200:  # until the proxy has seen it
            assert time.monotonic() < end
            time.sleep(0.2)
        assert reader.http.cookies["yamlboard_replica"] != cookie
        assert reader.run() != session  # a new session there: the address says the report and its filters
        reader.run(click=OPEN)
        assert reader.chart
        session = reader.session
        assert reader.run() == session  # and it stays there
    finally:
        subprocess.run([*compose, "start", "--wait", *theirs], check=True, capture_output=True)


def _knows(base: str, session: str) -> bool:
    alone = Reader(base)
    alone.session = session
    return alone.run() == session
