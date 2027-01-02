"""A board in another application's page, in a browser: runs with YAMLBOARD_TEST_BROWSER set to chromium (firefox, webkit).

``examples/embedding`` as published, but for its ports: the portal is on ``localhost``, the board on ``127.0.0.1``, which
are two sites for a browser. Another ``localhost`` port plays a site that no list names."""

import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest

pytest.importorskip("joserfc", reason="the auth extra")
from joserfc import jwt
from joserfc.jwk import RSAKey

pytestmark = pytest.mark.browser
EXAMPLE = Path(__file__).parents[1] / "examples" / "embedding"
WAITING = "This page opens inside its application"
SHORT = 12  # seconds a token lasts on the board whose sessions end


def portal_module():
    spec = importlib.util.spec_from_file_location("yb_portal", EXAMPLE / "portal.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


def opened(url: str, data: bytes | None = None, **headers):
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        return direct.open(urllib.request.Request(url, data, headers), timeout=5)
    except urllib.error.HTTPError as e:
        return e


class Site:
    """A portal and its board."""

    def __init__(self, folder: Path, lifetime: int, sign_in=lambda port: "", portal_host="localhost", more=(), on_request=""):
        self.port, self.folder, self.logs = free_port(), folder / "reports", folder / "logs"
        self.board = f"http://127.0.0.1:{self.port}"
        shutil.copytree(EXAMPLE / "reports", self.folder)
        if on_request:
            with (self.folder / f"{on_request}.yml").open("a") as report:
                report.write("\nrun: on_request\n")
        self.portal = portal_module().Portal(0, self.board, self.folder / "portal-keys.json", lifetime)
        self.portal.origin = self.portal.origin.replace("localhost", portal_host)
        rules = self.folder / "access.yml"
        rules.write_text(sign_in(self.port) + rules.read_text().replace("http://localhost:4200", self.portal.origin))
        threading.Thread(target=self.portal.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.out = (folder / "board.out").open("w+")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "yamlboard", "run", str(self.folder), "--log-dir", str(self.logs), f"--server.port={self.port}",
             "--server.address=127.0.0.1", "--server.headless=true", "--server.fileWatcherType=none", "--logger.level=debug", *more],
            stdout=self.out, stderr=subprocess.STDOUT, cwd=folder)  # its .streamlit/secrets.toml
        for _ in range(300):
            try:
                opened(f"{self.board}/_stcore/health").close()
                return
            except OSError:
                assert self.process.poll() is None, Path(self.out.name).read_text()
                time.sleep(0.1)

    def said(self) -> str:
        return Path(self.out.name).read_text() + "".join(p.read_text() for p in self.logs.iterdir())

    def close(self) -> None:
        self.process.terminate()
        self.process.wait(10)
        self.out.close()
        self.portal.shutdown()
        self.portal.server_close()


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    out = Site(tmp_path_factory.mktemp("embed"), 300)
    yield out
    out.close()


@pytest.fixture(scope="module")
def brief(tmp_path_factory):
    """Tokens of a few seconds."""
    out = Site(tmp_path_factory.mktemp("brief"), SHORT)
    yield out
    out.close()


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        yield b
        b.close()


class Reader:
    """Someone in the portal, and what the frame shows them."""

    def __init__(self, browser, site, who=None, path="/"):
        self.site, self.page = site, browser.new_page(viewport={"width": 1200, "height": 900})
        self.asked, self.addresses = [], []
        self.page.on("request", lambda r: self.addresses.append(r.url))
        self.page.on("request", lambda r: self.asked.append(time.time()) if r.url.endswith("/api/board-token") else None)
        if who:
            self.page.goto(f"{site.portal.origin}/login?as={who}")
        if not who or path != "/":
            self.page.goto(site.portal.origin + path)

    @property
    def board(self):
        return self.page.frame_locator("#board")

    def text(self) -> str:
        return self.board.locator("body").inner_text()

    def shows(self, text: str, seconds: float = 20) -> None:
        self.board.get_by_text(text).first.wait_for(timeout=seconds * 1000)

    def regions(self) -> set[str]:
        self.board.locator("svg text, canvas").first.wait_for(timeout=20_000)
        return {r for r in ("North", "South", "East", "West") if r in " ".join(self.board.locator("svg text").all_text_contents())}

    def until(self, test, seconds: float = 20):
        end = time.time() + seconds
        while time.time() < end:
            if found := test():
                return found
            self.page.wait_for_timeout(100)
        pytest.fail(f"not within {seconds} s; the frame shows: {self.text()[:500]}")


@pytest.fixture
def reader(browser):
    made = []

    def make(*args, **kwargs):
        made.append(Reader(browser, *args, **kwargs))
        return made[-1]

    yield make
    for r in made:
        r.page.close()


def test_each_reader_sees_their_rows_and_no_menu(site, reader):
    for who, regions in (("ana", {"North"}), ("bob", {"South", "East"})):
        r = reader(site, who)
        r.until(lambda r=r, regions=regions: r.regions() == regions)
        text = r.text()
        assert "Sales of your regions" in text
        assert not re.search("Dashboards|Advanced mode|Sign out|yamlboard", text)
        assert r.board.locator("section[data-testid=stSidebar]:visible, header[data-testid=stHeader]:visible").count() == 0
        assert r.board.locator("[data-testid=stFileUploader]").count() == 0


def test_a_dashboard_leaves_out_a_chart_without_its_right(site, reader):
    ana, bob = (reader(site, who, "/dashboard") for who in ("ana", "bob"))
    bob.shows("Margin of each product")
    ana.shows("By region")
    ana.until(lambda: ana.regions() == {"North"})
    assert "Margin" not in ana.text()
    assert ana.board.get_by_role("button", name="New dashboard").count() == 0


def test_a_chart_on_request_has_its_button(tmp_path, reader):
    """In the two kinds of frame: nothing is run before."""
    site = Site(tmp_path, 300, on_request="sales")
    try:
        for who, path, regions in (("ana", "/", {"North"}), ("bob", "/dashboard", {"South", "East"})):  # what one has run, the other does not see
            r = reader(site, who, path)
            r.shows("This report runs when you ask for it.")
            r.board.get_by_role("button", name="Run", exact=False).first.click()
            r.until(lambda r=r, regions=regions: r.regions() == regions)
    finally:
        site.close()


def test_a_frames_address_never_widens_its_readers_rows(site, reader):
    ana = reader(site, "ana", "/dashboard")
    ana.shows("Regions")
    ana.page.evaluate("""() => { const f = document.querySelector('#board'); const u = new URL(f.src);
        u.searchParams.set('filter:region', '["South"]'); u.searchParams.set('period', 'SECRET'); f.src = u; }""")
    ana.shows("Left out of the link, not valid for this dashboard")
    ana.until(lambda: ana.regions() == {"North"})
    assert "SECRET" not in ana.text()


def test_an_unknown_report_looks_like_a_forbidden_one(site, reader):
    said = []
    for report in ("margins", "nothing"):
        r = reader(site, "ana")
        r.page.evaluate("(src) => document.getElementById('board').src = src", f"{site.board}/embed?report={report}")
        r.shows("there is none of this name, or your account may not see it")
        said.append(r.text().strip())
    assert said[0] == said[1]


def test_a_link_stays_in_the_frame_with_the_targets_rights_and_rows(site, reader):
    bob, ana = reader(site, "bob"), reader(site, "ana")
    for r in (bob, ana):
        r.shows("Sales of your regions")
        r.board.get_by_text("Detail", exact=True).first.click()
        r.board.get_by_role("cell", name="Chairs").first.wait_for(timeout=20_000)
    assert ana.board.locator("a[href*=report]").count() == 0 and "argin" not in ana.board.locator("body").inner_html()
    links = bob.board.get_by_role("link", name="Lamps")
    assert links.count() == 2
    top, asked = bob.page.url, len(bob.asked)
    links.first.click()
    bob.shows("Margins")
    bob.until(lambda: "Lamps" in bob.text() or "Lamps" in " ".join(bob.board.locator("svg text").all_text_contents()))
    assert bob.page.url == top and len(bob.page.context.pages) == 1
    assert len(bob.asked) == asked + 1  # a new page, which asks who is there
    shown = bob.page.frames[1].url
    assert "/embed?report=margins&" in shown
    bob.board.get_by_text("Detail", exact=True).first.click()
    bob.board.get_by_role("link", name="Lamps").wait_for(timeout=20_000)
    assert bob.board.locator("a[href*='report=']").count() == 1  # the one product clicked (Streamlit 1.69 has a link of its own)
    bob.board.get_by_role("link", name="Lamps").click()
    bob.shows("Sales of your regions")
    bob.until(lambda: bob.regions() == {"South", "East"})
    # The same address in Ana's frame: the words of an unknown report.
    ana.page.evaluate("(src) => document.getElementById('board').src = src", shown)
    ana.shows("there is none of this name, or your account may not see it")


def test_what_a_reader_picks_is_not_in_the_frames_address(site, reader):
    r = reader(site, "bob")
    r.until(lambda: r.regions() == {"South", "East"})
    before, steps = r.page.frames[1].url, r.page.evaluate("history.length")
    r.board.get_by_role("combobox", name="Group by").click()
    r.board.get_by_role("option", name="Product").click()
    r.until(lambda: "Lamps" in " ".join(r.board.locator("svg text").all_text_contents()))
    r.page.wait_for_timeout(500)
    assert (r.page.frames[1].url, r.page.evaluate("history.length")) == (before, steps)
    assert r.page.frames[1].evaluate("Object.keys(localStorage).filter(k => k.includes('sales'))") == []


def test_a_frame_in_french(tmp_path, reader):
    """Its page says its language, for a screen reader; an address in English keeps its words."""
    out = Site(tmp_path, 300, more=["--language", "fr"])
    try:
        r = reader(out, "bob")
        r.until(lambda: r.regions() == {"South", "East"})
        r.until(lambda: r.page.frames[1].evaluate("document.documentElement.lang") == "fr")
        assert r.board.get_by_role("combobox", name="Regrouper par").count() == 1
        assert r.board.locator(".st-key-yb-language").evaluate("e => getComputedStyle(e).position") == "absolute"  # no gap above
        r.page.evaluate("(src) => document.getElementById('board').src = src", f"{out.board}/embed?report=sales&sales:chart=Bar")
        r.until(lambda: "chart=Bar" in r.page.frames[1].url and r.regions() == {"South", "East"})
        r.page.wait_for_timeout(1000)
        assert "Barres" not in r.page.frames[1].url
    finally:
        out.close()


def test_nobody_in_the_application_sees_nothing(site, reader):
    r = reader(site)
    r.shows(WAITING)
    r.until(lambda: r.asked)
    assert "Sales" not in r.text()


def test_opened_directly_nothing_shows(site, browser):
    page = browser.new_page()
    for path, said in (("embed?report=sales", WAITING), ("embed-dashboard?dashboard=Regions", WAITING),
                       ("", "This board opens inside its application")):
        page.goto(f"{site.board}/{path}")
        page.get_by_text(said).wait_for(timeout=20_000)
        assert "Sales" not in page.inner_text("body")
    page.close()


def test_another_site_cannot_frame_any_page(site, browser):
    class Evil(BaseHTTPRequestHandler):
        def do_GET(self):
            body = f'<iframe id="board" src="{site.board}/{self.path[1:]}"></iframe>'.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Evil)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for path in ("embed?report=sales", "", "dashboard"):
            page = browser.new_page()
            refused = []
            page.on("console", lambda m, refused=refused: refused.append(m.text))
            page.goto(f"http://localhost:{server.server_port}/{path}")
            page.wait_for_timeout(1500)
            assert page.frame_locator("#board").locator("[data-testid=stApp]").count() == 0
            assert any("frame-ancestors" in m for m in refused), refused
            page.close()
    finally:
        server.shutdown()
        server.server_close()


def test_the_application_cannot_frame_the_board_itself(site, reader):
    """Streamlit's page reads the address as written: ``x%2Fembed`` is no page it knows, so it shows the ordinary board."""
    r = reader(site, "ana")
    r.until(lambda: r.regions() == {"North"})
    refused = []
    r.page.on("console", lambda m: refused.append(m.text))
    for path in ("x%2Fembed?report=sales", "%65mbed?report=sales", "x/embed?report=sales"):
        refused.clear()
        r.page.evaluate("src => { document.querySelector('#board').src = src }", f"{site.board}/{path}")
        r.until(lambda: any("frame-ancestors" in m for m in refused))
        r.page.wait_for_timeout(1000)
        assert r.board.locator("[data-testid=stApp]").count() == 0, path


def test_the_header_on_each_address(site):
    here, portal = "frame-ancestors 'self'", f"frame-ancestors {site.portal.origin}"
    for path, policy in (("", here), ("dashboard", here), ("_stcore/health", here), ("embed", portal),
                         ("embed/", portal), ("embed%2F", portal),  # Streamlit redirects both to `embed`
                         ("x%2Fembed?report=sales", here), ("%65mbed", here), ("x/embed", here),
                         ("embed-dashboard", portal), ("embed?x=/dashboard", portal), ("x?y=/embed", here)):
        with opened(f"{site.board}/{path}") as answer:
            assert answer.headers.get_all("Content-Security-Policy") == [policy], path


def test_another_reader_in_the_same_tab(site, reader):
    r = reader(site, "ana")
    r.until(lambda: r.regions() == {"North"})
    r.page.goto(f"{site.portal.origin}/login?as=bob")
    r.until(lambda: r.regions() == {"South", "East"})


def test_a_download_follows_the_formats_and_the_time(brief, reader, tmp_path):
    r = reader(brief, "bob")
    r.until(lambda: r.regions() == {"South", "East"})
    r.board.get_by_role("button", name="Download").first.click()
    assert r.board.get_by_role("button", name="Excel").count() == 0  # `formats: [CSV]`
    with r.page.expect_download() as got:
        r.board.get_by_role("button", name="CSV").click()
    address = got.value.url
    got.value.save_as(tmp_path / "x.csv")
    assert "South" in (tmp_path / "x.csv").read_text("utf-8-sig") and "North" not in (tmp_path / "x.csv").read_text("utf-8-sig")
    with opened(address) as answer:
        assert answer.status == 200


def test_a_token_is_renewed_and_the_page_is_not_run_again(brief, reader):
    r = reader(brief, "ana")
    r.until(lambda: r.regions() == {"North"})
    runs = brief.said().count("report=sales view=Chart")
    r.page.wait_for_timeout((SHORT + 3) * 1000)
    assert r.regions() == {"North"}
    assert len(r.asked) >= 3
    assert brief.said().count("report=sales view=Chart") == runs


def test_the_frame_empties_when_the_reader_signs_out(brief, reader):
    r = reader(brief, "ana")
    r.until(lambda: r.regions() == {"North"})
    r.page.evaluate("fetch('/logout')")
    r.shows(WAITING, SHORT)
    assert "Sales" not in r.text()
    asked = len(r.asked)
    r.page.wait_for_timeout(4000)
    assert len(r.asked) - asked <= 4  # still asked, less and less often
    r.page.evaluate("fetch('/login?as=bob')")
    r.until(lambda: r.regions() == {"South", "East"}, 40)  # and the reader who signs in is let in


def test_the_frame_empties_when_the_application_is_silent(brief, reader):
    r = reader(brief, "ana")
    r.until(lambda: r.regions() == {"North"})
    r.board.get_by_role("button", name="Download").first.click()
    with r.page.expect_download() as got:
        r.board.get_by_role("button", name="CSV").click()
    address = got.value.url
    got.value.delete()
    r.page.route("**/api/board-token", lambda route: route.abort())
    r.shows(WAITING, SHORT + 5)
    assert "Sales" not in r.text()
    r.until(lambda: opened(address).status == 404, 10)  # the file goes with the page


def test_the_server_refuses_after_the_end_whatever_the_browser_does(brief, reader):
    """The browser's timers are stopped, so nothing tells the page that the time is over: a click finds out."""
    r = reader(brief, "ana")
    r.until(lambda: r.regions() == {"North"})
    r.page.route("**/api/board-token", lambda route: route.abort())
    r.page.frames[1].evaluate("for (let i = setTimeout(() => {}, 0); i > 0; i--) clearTimeout(i)")
    r.page.wait_for_timeout((SHORT + 1) * 1000)
    assert "Sales" in r.text()
    r.board.get_by_role("button", name="Download").first.click()
    r.board.get_by_role("button", name="CSV").click()
    r.page.wait_for_timeout(1500)
    assert "the reader's session has ended" in brief.said()
    r.page.keyboard.press("Escape")
    r.board.get_by_role("combobox", name="Group by").click()
    r.board.get_by_role("option", name="Product").click()
    r.shows(WAITING)


def test_a_new_key_then_the_old_one_removed(site, reader):
    before = reader(site, "ana")
    before.until(lambda: before.regions() == {"North"})
    site.portal.new_key(keep=1)
    beside = reader(site, "bob")
    beside.until(lambda: beside.regions() == {"South", "East"})
    site.portal.new_key(keep=0)
    alone = reader(site, "ana")
    alone.until(lambda: alone.regions() == {"North"})


def test_a_right_withdrawn_counts_while_the_page_is_open(brief, reader):
    r = reader(brief, "bob", "/dashboard")
    r.shows("Margin of each product")
    rules = brief.folder / "access.yml"
    text = rules.read_text()
    rules.write_text(text.replace("managers: {emails: [bob@", "managers: {emails: [eve@"))
    try:
        r.until(lambda: "Margin of each product" not in r.text(), 75)  # read again within a minute
        assert "By region" in r.text()
    finally:
        rules.write_text(text)


def test_bad_tokens_close_the_session(site, reader, monkeypatch):
    monkeypatch.setattr(site.portal, "token", lambda who, nonce: "eyJhbGciOiJub25lIn0.eyJzdWIiOiJtYWdpYyJ9.")
    r = reader(site, "ana")
    r.shows("did not prove who you are")
    asked = len(r.asked)
    assert asked == 3
    r.page.wait_for_timeout(3000)
    assert len(r.asked) == asked


def test_no_token_in_an_address_nor_in_the_log(site, brief, reader):
    r = reader(site, "ana")
    r.until(lambda: r.regions() == {"North"})
    assert not [a for a in r.addresses if "eyJ" in a]
    said = site.said() + brief.said()  # at the debug level
    assert "embed token accepted" in said
    assert "eyJ" not in said


# --- with the audit trail, the metrics and a theme ---


@pytest.fixture
def watched(tmp_path):
    (tmp_path / "theme.yml").write_text('title: Acme figures\nlight: {primary: "#ffd400"}\n')
    metrics = free_port()
    out = Site(tmp_path, 300, more=["--audit", str(tmp_path / "audit.jsonl"), "--metrics", str(metrics),
                                    "--theme", str(tmp_path / "theme.yml")])
    out.audit, out.metrics = tmp_path / "audit.jsonl", f"http://127.0.0.1:{metrics}/metrics"
    yield out
    out.close()


def test_a_frame_is_recorded_counted_and_in_the_theme(watched, reader):
    ana, bob = reader(watched, "ana"), reader(watched, "bob")
    for r, regions in ((ana, {"North"}), (bob, {"South", "East"})):
        r.until(lambda r=r, regions=regions: r.regions() == regions)
    ink = bob.board.locator('button [data-testid="stMarkdownContainer"] p > em')
    assert ink.count() and ink.first.evaluate("e => e.getBoundingClientRect().width") <= 1  # an icon's name is not shown
    assert not re.search("Alert me|Send this|Acme figures", bob.text())
    bob.board.get_by_role("button", name="Download").first.click()
    with bob.page.expect_download():
        bob.board.get_by_role("button", name="CSV").click()
    ana.page.evaluate("(src) => document.getElementById('board').src = src", f"{watched.board}/embed?report=typed-by-ana")
    ana.shows("there is none of this name, or your account may not see it")
    ana.page.evaluate("(src) => document.getElementById('board').src = src", f"{watched.board}/embed?report=margins")
    ana.until(lambda: '"report":"margins"' in watched.audit.read_text())
    watched.portal.token = lambda who, nonce: "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0."
    reader(watched, "ana").shows("did not prove who you are")
    lines = [json.loads(x) for x in watched.audit.read_text().splitlines()]
    found = {(x["event"], x["outcome"], x["reason"], x["email"], x["report"]) for x in lines}
    assert {("sign_in", "ok", None, "ana@example.com", None), ("read", "ok", None, "bob@example.com", "sales"),
            ("export", "ok", None, "bob@example.com", "sales"), ("read", "refused", "unknown_report", "ana@example.com", None),
            ("read", "refused", "rights", "ana@example.com", "margins"), ("sign_in", "refused", "no_identity", None, None)} <= found
    with opened(watched.metrics) as answer:
        counted = answer.read().decode()
    assert re.search(r'yamlboard_queries_total\{report="sales",.*outcome="ok"\} [1-9]', counted)
    assert re.search("yamlboard_active_sessions [23]\\b", counted)
    said = watched.said() + watched.audit.read_text() + counted
    assert "eyJ" not in said and "typed-by-ana" not in said


# --- beside the board's own sign-in ---


class Provider(BaseHTTPRequestHandler):
    """An OpenID Connect provider that signs everybody in as Bob."""

    def do_GET(self):
        me, url = f"http://127.0.0.1:{self.server.server_port}", urlsplit(self.path)
        asked = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/authorize":
            self.server.nonce = asked.get("nonce")
            self.send_response(302)
            self.send_header("Location", f"{asked['redirect_uri']}?code=c&state={quote(asked['state'])}")
            self.end_headers()
            return
        self.answer({"/jwks": {"keys": [self.server.key.as_dict(private=False)]}}.get(url.path, {
            "issuer": me, "authorization_endpoint": f"{me}/authorize", "token_endpoint": f"{me}/token", "jwks_uri": f"{me}/jwks",
            "id_token_signing_alg_values_supported": ["RS256"]}))

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        now = int(time.time())
        claims = {"iss": f"http://127.0.0.1:{self.server.server_port}", "aud": "board", "sub": "9", "iat": now, "exp": now + 600,
                  "nonce": self.server.nonce, "email": "bob@example.com", "email_verified": True, "name": "Bob at the provider"}
        self.answer({"access_token": "a", "token_type": "Bearer", "expires_in": 600,
                     "id_token": jwt.encode({"alg": "RS256", "kid": "p"}, claims, self.server.key)})

    def answer(self, body):
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


@pytest.fixture
def both(tmp_path):
    """A board with a sign-in of its own, and a portal on the same site as the board: its cookie does reach the frame."""
    pytest.importorskip("authlib", reason="the auth extra")
    provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    provider.key = RSAKey.generate_key(2048, {"kid": "p"}, private=True)
    threading.Thread(target=provider.serve_forever, daemon=True).start()

    def secrets(port):
        (tmp_path / ".streamlit").mkdir()
        (tmp_path / ".streamlit" / "secrets.toml").write_text(
            f'[auth]\nredirect_uri = "http://127.0.0.1:{port}/oauth2callback"\ncookie_secret = "{"x" * 40}"\n[auth.stand]\n'
            f'client_id = "board"\nclient_secret = "s"\n'
            f'server_metadata_url = "http://127.0.0.1:{provider.server_port}/.well-known/openid-configuration"\n')
        return "providers: {stand: Stand}\n"

    out = Site(tmp_path, 300, secrets, "127.0.0.1")
    yield out
    out.close()
    provider.shutdown()
    provider.server_close()


def test_a_sign_in_on_the_board_and_a_frame_beside_it(both, browser, tmp_path):
    """The board starts another way with `embed`: its sign-in and its uploads work as before. And who signed in there is
    nobody in a frame, though the cookie comes with it."""
    context = browser.new_context()
    page = context.new_page()
    page.goto(both.board)
    page.get_by_role("button", name="Sign in with Stand").click()
    page.get_by_text("Bob at the provider").wait_for(timeout=20_000)
    page.get_by_role("heading", name="Margins").wait_for(timeout=20_000)  # his right
    page.locator("button", has_text="folder_open").first.click()
    view = tmp_path / "view.json"
    view.write_text("{}")
    page.locator("[data-testid=stFileUploader] input[type=file]").first.set_input_files(view)
    page.get_by_text("view.json: ").wait_for(timeout=10_000)  # it arrived, and was read
    cookies = {c["name"]: c["sameSite"] for c in context.cookies(both.board)}
    assert cookies["_streamlit_user"] == "Lax"

    sent = []
    frame = context.new_page()
    frame.on("request", lambda r: sent.append(r.all_headers().get("cookie", "")) if "/embed" in r.url else None)
    frame.goto(both.portal.origin)  # nobody in the portal
    board = frame.frame_locator("#board")
    board.get_by_text(WAITING).wait_for(timeout=20_000)
    assert any("_streamlit_user" in c for c in sent)
    frame.wait_for_timeout(1500)
    assert "Sales" not in board.locator("body").inner_text()
    frame.goto(f"{both.portal.origin}/login?as=ana")
    board.get_by_text("Sales of your regions").wait_for(timeout=20_000)
    frame.wait_for_timeout(1500)
    said = " ".join(board.locator("svg text").all_text_contents())
    assert "North" in said and "South" not in said
    context.close()
