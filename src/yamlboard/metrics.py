"""Metrics for Prometheus, and whatever reads its text format: ``yamlboard run --metrics`` (docs/how-to/metrics.md).

Off by default: nothing is counted and nothing listens. On, a small HTTP server of its own answers ``/metrics``, on this
machine only unless the address says otherwise, and never on the board's port: that one is what readers reach, often
through a public load balancer, and the sign-in of the pages does not cover a path beside them.

A label is a report's id or a datasource's name, as the reports folder writes them: never a reader, a value they chose,
a view's or a dashboard's name (a reader names theirs). What is not one of the folder's reports is ``(other)``.
"""

from __future__ import annotations

import os
import re
import socket
import sys
import threading
from bisect import bisect_left
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

import yamlboard
from yamlboard import logs

VAR = "YAMLBOARD_METRICS"  # [HOST:]PORT; empty or absent: off
PATH = "/metrics"
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
HERE = "127.0.0.1"
BUCKETS = (0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 10.0, 30.0, 60.0, 300.0)  # seconds, from a cached index to a warehouse's scan
OK, ERROR, TIMEOUT, CANCELLED = OUTCOMES = ("ok", "error", "timeout", "cancelled")
OTHER = "(other)"  # a run outside the folder's reports
JOINED = "(joined)"  # the DuckDB that joins a report's sources, each of which counts under its own datasource


@dataclass
class _Series:
    """The figures of one report on one datasource. All start together, at 0: an error counter that appeared with its
    first error would show no increase."""

    outcomes: dict[str, int] = field(default_factory=lambda: dict.fromkeys(OUTCOMES, 0))
    buckets: list[int] = field(default_factory=lambda: [0] * (len(BUCKETS) + 1))
    seconds: float = 0.0
    hits: int = 0
    searches: dict[str, int] = field(default_factory=lambda: dict.fromkeys(OUTCOMES, 0))


_on = False
_LOCK = threading.Lock()
_SERIES: dict[tuple[str, str], _Series] = {}
_REPORTS: dict[str, str] = {}  # each report's datasource, by its id
_SOURCE: ContextVar[str | None] = ContextVar("yamlboard_metrics_source", default=None)


def declare(reports: Mapping[str, str]) -> None:
    """The folder's reports, id -> datasource, replacing those known: the only ids that become a label."""
    global _REPORTS
    _REPORTS = dict(reports)


@contextmanager
def source(datasource: str) -> Iterator[None]:
    """What runs in the block runs on ``datasource``, one of a joined report's."""
    token = _SOURCE.set(datasource)
    try:
        yield
    finally:
        _SOURCE.reset(token)


def _series() -> _Series:
    report = logs.current().get("report")
    known = _REPORTS.get(report) if report else None
    key = (report if report and known is not None else OTHER, _SOURCE.get() or known or OTHER)
    return _SERIES.setdefault(key, _Series())


def ran(seconds: float, outcome: str = OK) -> None:
    """A statement, or an API's request, ended after ``seconds``."""
    if not _on:
        return
    with _LOCK:
        s = _series()
        if logs.current().get("searched"):  # of a list, as a reader types: short of its 5 seconds, it is no report that fails
            s.searches[outcome] += 1
            return
        s.outcomes[outcome] += 1
        s.buckets[bisect_left(BUCKETS, seconds)] += 1
        s.seconds += seconds


def hit() -> None:
    """The cache served a result."""
    if not _on:
        return
    with _LOCK:
        _series().hits += 1


def _sessions() -> int | None:
    """The browser tabs connected to the board; None: Streamlit is not serving yet, or no longer says. It is not imported
    here: a request that comes while the board starts would import it beside the main thread, and the board would crash."""
    runtime = sys.modules.get("streamlit.runtime")
    try:
        if runtime is None or not runtime.exists():
            return 0
        found = runtime.get_instance().stats_mgr.get_stats(family_names=["active_sessions"])
        return int(found["active_sessions"][0].value)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 — another Streamlit version: this one figure is left out, not the others
        return None


def _labels(**labels: str) -> str:
    def text(value: str) -> str:
        return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')

    return "{" + ",".join(f'{k}="{text(v)}"' for k, v in labels.items()) + "}"


def render(sessions: Callable[[], int | None] = _sessions) -> str:
    """Every metric, in Prometheus' text format."""
    out: list[str] = []

    def metric(name: str, kind: str, help_: str, lines: list[str]) -> None:
        out.extend([f"# HELP {name} {help_}", f"# TYPE {name} {kind}", *lines])

    metric("yamlboard_build_info", "gauge", "The version of yamlboard, always 1.",
           [f"yamlboard_build_info{_labels(version=yamlboard.__version__)} 1"])
    if (copy := getattr(sys.modules.get("yamlboard.deployed"), "known", lambda: None)()) is not None:
        metric("yamlboard_copy_info", "gauge", "The commit this board shows, on a deployed copy, always 1.",
               [f"yamlboard_copy_info{_labels(commit=copy.commit)} 1"])
        metric("yamlboard_copy_up_to_date", "gauge", "0: the storage does not answer, or what it holds was not taken (the log says why).",
               [f"yamlboard_copy_up_to_date {int(copy.up_to_date)}"])
    if (count := sessions()) is not None:
        metric("yamlboard_active_sessions", "gauge", "Browser tabs connected to this board.",
               [f"yamlboard_active_sessions {count}"])
    queries, durations, hits, searches = [], [], [], []
    with _LOCK:
        for (report, datasource), s in sorted(_SERIES.items()):
            of = {"report": report, "datasource": datasource}
            queries += [f"yamlboard_queries_total{_labels(**of, outcome=o)} {n}" for o, n in s.outcomes.items()]
            total = 0
            for bound, n in zip([*(f"{b:g}" for b in BUCKETS), "+Inf"], s.buckets, strict=True):
                total += n
                durations.append(f"yamlboard_query_duration_seconds_bucket{_labels(**of, le=bound)} {total}")
            durations += [f"yamlboard_query_duration_seconds_sum{_labels(**of)} {s.seconds:.6f}",
                          f"yamlboard_query_duration_seconds_count{_labels(**of)} {total}"]
            searches += [f"yamlboard_searches_total{_labels(**of, outcome=o)} {n}" for o, n in s.searches.items()]
            hits.append(f"yamlboard_cache_hits_total{_labels(**of)} {s.hits}")
    metric("yamlboard_queries_total", "counter", "Queries run on a datasource, by how they ended.", queries)
    metric("yamlboard_query_duration_seconds", "histogram", "Time a query took on its datasource, failed ones included.",
           durations)
    metric("yamlboard_cache_hits_total", "counter", "Results served from the cache, without a query.", hits)
    metric("yamlboard_searches_total", "counter", "Searches in a list to choose from, by how they ended. Not among the queries.", searches)
    if (called := getattr(sys.modules.get("yamlboard.hints"), "counts", lambda: None)()) is not None:
        metric("yamlboard_hints_total", "counter", "Calls to `--hints`: accepted, refused for their token, or not a call to it.",
               [f"yamlboard_hints_total{_labels(outcome=o)} {n}" for o, n in called.items()])
    if (looked := getattr(sys.modules.get("yamlboard.versions"), "known", lambda: None)()) is not None and (found := sorted(looked.figures().items())):
        metric("yamlboard_version_looks_total", "counter", "Looks at a version of the data, by how they ended.",
               [f"yamlboard_version_looks_total{_labels(version=name, outcome=o)} {n}" for name, (looks, failed, _) in found
                for o, n in ((OK, looks - failed), (ERROR, failed))])
        metric("yamlboard_version_known", "gauge", "0: no recent look says the version, and its reports are cached by time.",
               [f"yamlboard_version_known{_labels(version=name)} {int(known)}" for name, (*_, known) in found])
    if (rounds := getattr(sys.modules.get("yamlboard.board"), "PREPARING", None)) is not None and (done := sorted(rounds.figures().items())):
        metric("yamlboard_prepare_rounds_total", "counter", "Rounds of `prepare`; not_ready: one that ended with a page not ready.",
               [f"yamlboard_prepare_rounds_total{_labels(datasource=name, outcome=o)} {n}" for name, (every, unready) in done
                for o, n in ((OK, every - unready), ("not_ready", unready))])
    return "\n".join(out) + "\n"


# --- where it listens --------------------------------------------------------------------------------------------

_ADDRESS = re.compile(r"(?:(?P<host>\[[0-9A-Fa-f:.%\w]+\]|[^:\[\]\s/]+):)?(?P<port>[0-9]{1,5})")


def address(text: str) -> tuple[str, int]:
    """``PORT``, on this machine only, or ``HOST:PORT`` (``0.0.0.0:9464``, ``[::]:9464``). ``ValueError`` otherwise;
    ``:9464``, every address for some programs, is refused rather than guessed."""
    m = _ADDRESS.fullmatch(text.strip())
    if not m or not 1 <= int(m["port"]) <= 65535:
        raise ValueError(f"{text!r} is not PORT or HOST:PORT, such as 9464 or 0.0.0.0:9464")
    return (m["host"] or HERE).strip("[]"), int(m["port"])


def url(host: str, port: int, path: str = PATH) -> str:
    return f"http://{f'[{host}]' if ':' in host else host}:{port}{path}"


def serve(host: str, port: int) -> Callable[[], None]:
    """Count from now on, and answer ``/metrics`` on ``host`` and ``port`` from a thread; what stops both.
    ``OSError``: the address cannot be listened on."""
    from http.server import BaseHTTPRequestHandler
    from socketserver import ThreadingTCPServer

    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # seconds: a client that sends nothing does not keep its thread

        def do_GET(self) -> None:
            found = self.path.partition("?")[0] == PATH
            body = (render() if found else f"See {PATH}\n").encode()
            self.send_response(200 if found else 404)
            self.send_header("Content-Type", CONTENT_TYPE if found else "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def version_string(self) -> str:
            return "yamlboard"  # not Python's version

        def log_message(self, *_args: object) -> None:
            """Not a line in the log at each scrape."""

    class Server(ThreadingTCPServer):  # not HTTPServer, which looks the machine's name up in the DNS
        address_family = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][0]
        allow_reuse_address = os.name != "nt"  # on Windows it would share a port in use
        daemon_threads = True

        def handle_error(self, *_args: object) -> None:
            """A client that went away: not a traceback on stderr."""

    global _on
    server = Server((host, port), Handler)
    _on = True
    threading.Thread(target=server.serve_forever, name="yamlboard-metrics", daemon=True).start()

    def stop() -> None:
        global _on
        _on = False
        server.shutdown()
        server.server_close()

    return stop
