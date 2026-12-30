"""The Map view in a browser, MapLibre checked against its hashes: runs with YAMLBOARD_TEST_BROWSER set, as CI does.
What unpkg.com serves is its npm package's files: they are read from npm's registry and given to the page in its place,
but for one test on unpkg.com itself."""

import base64
import hashlib
import io
import os
import re
import socket
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

import pytest

from yamlboard import maps

pytestmark = pytest.mark.browser
EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "reports"
FAILED = "The map library could not be loaded"


@pytest.fixture(scope="module")
def files() -> dict[str, bytes]:
    version = re.search(r"@([\d.]+)/", maps.MAPLIBRE)[1]
    with urllib.request.urlopen(f"https://registry.npmjs.org/maplibre-gl/-/maplibre-gl-{version}.tgz", timeout=60) as r:
        packed = io.BytesIO(r.read())
    with tarfile.open(fileobj=packed) as package:
        return {kind: package.extractfile(f"package/dist/maplibre-gl.{kind}").read() for kind in ("js", "css")}


@pytest.fixture(scope="module")
def board(tmp_path_factory):
    folder = tmp_path_factory.mktemp("map")
    (folder / "places.yml").write_bytes((EXAMPLES / "places.yml").read_bytes())
    (folder / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', encoding="utf-8")
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with (folder / "board.log").open("w") as out:
        app = subprocess.Popen(
            [sys.executable, "-m", "yamlboard", "run", str(folder), "--log-dir", str(folder / "logs"),
             f"--server.port={port}", "--server.address=127.0.0.1", "--server.headless=true"], stdout=out, stderr=out)
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for _ in range(300):
            try:
                direct.open(f"{url}/_stcore/health", timeout=1).close()
                break
            except OSError:
                assert app.poll() is None, (folder / "board.log").read_text()
                time.sleep(0.1)
        yield url
    finally:
        app.terminate()
        app.wait(10)


@pytest.fixture
def open_map(board):
    """The example's page once its map is drawn or has failed, unpkg.com serving ``given`` (None: what it does serve)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()

        def opened(given: dict[str, bytes] | None):
            page = browser.new_page()

            def cdn(route):
                if given is None:
                    return route.continue_()
                kind = route.request.url.rpartition(".")[2]
                return route.fulfill(body=given[kind], headers={"Access-Control-Allow-Origin": "*", "Content-Type":
                                     {"js": "text/javascript", "css": "text/css"}[kind]})

            page.route(lambda url: not url.startswith(board), lambda route: route.abort())  # the tiles
            page.route("https://unpkg.com/**", cdn)
            page.goto(board)
            page.locator(".maplibregl-canvas").or_(page.get_by_text(FAILED)).first.wait_for(timeout=30_000)
            return page

        yield opened
        browser.close()


def test_the_hashes_are_those_of_the_published_files(files):
    assert maps.INTEGRITY == {kind: "sha384-" + base64.b64encode(hashlib.sha384(body).digest()).decode()
                              for kind, body in files.items()}


def test_the_map_is_drawn_with_the_published_files(open_map, files):
    page = open_map(files)
    assert page.locator(".maplibregl-canvas").count() == 1 and not page.get_by_text(FAILED).count()
    styled = "e => getComputedStyle(e).position"   # maplibre-gl.css is applied in the component
    assert page.locator(".maplibregl-ctrl-top-right").evaluate(styled) == "absolute"


@pytest.mark.skipif(not os.environ.get("CI"), reason="needs unpkg.com: run in CI")
def test_the_map_is_drawn_with_what_unpkg_serves(open_map):
    """A hash needs unpkg.com to allow other origins: without its header, no map at all."""
    page = open_map(None)
    assert page.locator(".maplibregl-canvas").count() == 1 and not page.get_by_text(FAILED).count()
    corner = page.locator(".maplibregl-ctrl-top-right")
    for _ in range(100):  # the style sheet can come after the canvas
        if corner.evaluate("e => getComputedStyle(e).position") == "absolute":
            break
        page.wait_for_timeout(100)
    else:
        raise AssertionError("maplibre-gl.css is not applied")


def test_a_changed_script_is_refused(open_map, files):
    page = open_map({**files, "js": b"window.changed = 1;" + files["js"]})
    assert page.get_by_text(FAILED).count() == 1
    assert page.evaluate("window.changed === undefined && window.maplibregl === undefined")


def test_a_changed_stylesheet_is_not_applied(open_map, files):
    page = open_map({**files, "css": files["css"] + b" "})
    assert page.locator(".maplibregl-ctrl-top-right").evaluate("e => getComputedStyle(e).position") == "static"
