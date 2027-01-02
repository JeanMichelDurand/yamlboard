"""What a link or the data holds, as a browser shows it: no outside address is asked for, and none can be clicked."""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser

EXAMPLES = Path(__file__).parents[1] / "examples" / "reports"
IMAGE, LINK, BARE = "![i](http://e.example/p.png)", "[Sign in again](http://e.example/login)", "http://e.example/bare"
VALUES = [
    IMAGE, LINK, BARE, "https://e.example/x", "HTTP://E.example/x", "www.e.example", "<http://e.example/x>", "<https:e.example/x>",
    "<https:/e.example/x>", "<ftp://e.example/x>", "<data:text/html,e.example>", "http&#58;//e.example/x", "https&colon;//e.example/x",
    r"http\://e.example/x", "w&#119;w.e.example", "[x] (http://e.example/x)", "[x]: http://e.example/x", "[x][y]\n\n[y]: http://e.example/x",
    "[x](//e.example/x)", "[x](\nhttp://e.example/x)", r"\[x](http://e.example/x)", r"\\[x](http://e.example/x)", "&#91;x](http://e.example/x)",
    '<a href="http://e.example/x">x</a>', '<img src="http://e.example/p.png">', ":link[http://e.example/x]", ":image[http://e.example/p.png]",
    r"$\href{http://e.example/x}{x}$", "~~[x](http://e.example/x)~~", ":red[[x](http://e.example/x)]", "`a` [x](http://e.example/x)",
    "` [x](http://e.example/x)", "`a ``b` [x](http://e.example/x) `", r"\` [x](http://e.example/x) \`", r"\`[x](http://e.example/x)`",
    "see https://e.example/x now", "![x](https://e.example/x)", "[x](https://e.example/x)", "<https://e.example/x>", "(HTTPS://e.example/x)",
    "``a` [x](http://e.example/x) `b", "`` ` [x](http://e.example/x) ` ``", "`a\n\n[x](http://e.example/x)\n\n`"]
PAGE = """import streamlit as st
from yamlboard.plain_text import as_label, as_text, without_links
for v in {values!r}:
    st.checkbox(as_label(v), key=v)
    for clean in (as_text, without_links):
        text = clean(v)
        st.error(text)
        st.error("- " + text)
        st.caption("Said of " + text + ", here")
        st.warning(clean("a message that quotes " + repr(v) + " and `code`"))
        st.toast(text)
st.write("the end")
"""


@contextmanager
def _served(command, log):
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    with log.open("w") as out:
        app = subprocess.Popen([sys.executable, "-m", *command, f"--server.port={port}", "--server.address=127.0.0.1", "--server.headless=true"],
                               stdout=out, stderr=out, env={**os.environ, "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false"})
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        for _ in range(300):
            try:
                direct.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=1).close()
                break
            except OSError:
                assert app.poll() is None, log.read_text()
                time.sleep(0.1)
        yield f"http://127.0.0.1:{port}"
    finally:
        app.terminate()
        app.wait(10)


@contextmanager
def _page():
    """A page, and the outside addresses that it asks for: none is reached."""
    from playwright.sync_api import sync_playwright

    asked = []

    def local(route):
        if urllib.parse.urlsplit(route.request.url).hostname == "127.0.0.1":
            return route.continue_()
        asked.append(route.request.url)
        return route.abort()

    with sync_playwright() as p:
        browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
        page = browser.new_context(viewport={"width": 1400, "height": 1000}).new_page()
        page.route("**/*", local)
        yield page, asked
        browser.close()


def _outside(page) -> list[str]:
    """Where the links and the images of the page lead, but to the board, its docs and a mailbox."""
    found = page.evaluate("() => [...document.querySelectorAll('a[href], img[src]')].map(e => e.href || e.src)")
    return [u for u in found if "example" in urllib.parse.unquote(u) and not u.startswith(("mailto:", page.url.split("?")[0]))]


def test_no_value_makes_a_link_or_an_image(tmp_path):
    (tmp_path / "page.py").write_text(PAGE.format(values=VALUES))
    with _served(["streamlit", "run", str(tmp_path / "page.py")], tmp_path / "log") as url, _page() as (page, asked):
        page.goto(url)
        page.get_by_text("the end").wait_for(timeout=60_000)
        page.get_by_test_id("stCheckbox").nth(len(VALUES) - 1).wait_for(timeout=30_000)
        page.wait_for_timeout(1000)
        assert not page.locator("[data-testid=stCheckbox] a").count()
        assert page.get_by_text("Sign in again").count() and page.locator("code", has_text="code").count() > 20
        assert _outside(page) == [] and not [u for u in asked if "e.example" in u]


AS_WRITTEN = ["write to ana.b@mail.example now", ":material/delete: x", ":red[red] x", ":streamlit: x", ":streamlit:streamlit: x", ":streamlit:streamlit:streamlit:", ":smile: x", "at 10:30:15 :100: :+1:", "a:red b", ":blue-badge[x]", ":small[x]", ":violet-background[x]", "x:smile:y", "a -> b <- c >= d <= e <-> f -- g",
              "-> x", "**b** _i_ a_b `c` $x$ ~~s~~", "1. a", "- a", "# a", "[9]", "<b>h</b> &amp; &lt;"]

COPIED = ["ana.b@mail.example", "env:prod", "ERR:timeout", "S1:B2", "10:30", "10:30:15", "aa:bb:cc:us:dd", "2001:db8:0:1", "/var/log/app_1.log", r"C:\temp\x.csv",
          "+33 6 12 34 56 78", "(514) 555-0100", "a-b--c", "x>=3", ":smile:", ":material/delete:", ":red[x]"]


@pytest.mark.parametrize("text", COPIED)
def test_what_is_copied_holds_nothing_that_does_not_show(text):
    from yamlboard.plain_text import as_label, as_text, without_links

    for clean in (as_label, as_text, without_links):
        assert re.sub(r"\\([!-/:-@[-`{-~])", r"\1", clean(text)) == text


def test_a_value_reads_as_it_is_written(tmp_path):
    """Streamlit replaces some of these after the escapes are read: two values could look alike."""
    (tmp_path / "page.py").write_text(f"""import streamlit as st
from yamlboard.plain_text import as_label, as_text
for v in {AS_WRITTEN + COPIED!r}:
    st.checkbox(as_label(v), key=v)
    st.caption(as_text(v))
st.write("the end")
""")
    with _served(["streamlit", "run", str(tmp_path / "page.py")], tmp_path / "log") as url, _page() as (page, _):
        page.goto(url)
        page.get_by_text("the end").wait_for(timeout=60_000)
        for place in ("stCheckbox", "stCaptionContainer"):
            shown = page.locator(f"[data-testid={place}]")
            shown.nth(len(AS_WRITTEN + COPIED) - 1).wait_for(timeout=30_000)  # each kind of widget loads its own script
            texts = [t.strip() for t in shown.all_inner_texts()]
            assert [t.replace("\u2060", "") for t in texts[:len(AS_WRITTEN)]] == AS_WRITTEN and texts[len(AS_WRITTEN):] == COPIED
            assert not shown.locator("a:not([href^='mailto:']), img, strong, em, code, del, li, h1, .katex").count()


@pytest.mark.parametrize("advanced", [False, True])
def test_an_address_puts_no_link_or_image_on_a_report(tmp_path, advanced):
    region = {"field": "region", "op": "in", "values": [IMAGE, LINK, BARE]}
    refused = {"field": "quantity", "op": "in", "values": [BARE]}
    asked_for = urllib.parse.urlencode({"report": "Sales", "sales:filters": json.dumps([region, refused]), "sales:period:start": IMAGE})
    with _served(["yamlboard", "run", str(EXAMPLES), "--log-dir", str(tmp_path / "logs")], tmp_path / "log") as url, _page() as (page, asked):
        page.goto(f"{url}/?{asked_for}")
        page.get_by_text("Left out of the link").first.wait_for(timeout=60_000)
        if advanced:
            page.get_by_text("Advanced mode", exact=True).first.click()
            page.get_by_text("SQL", exact=True).first.click()
            page.get_by_text("Binds:").first.wait_for(timeout=30_000)
        page.wait_for_timeout(1500)
        assert "Sign in again" in page.inner_text("body")
        assert _outside(page) == [] and not [u for u in asked if "e.example" in u]


def _dashboard(folder: Path) -> None:
    """The examples and a dashboard whose filter is a text in one chart's report and a number in the other's."""
    shutil.copytree(EXAMPLES, folder)
    head, tail = (folder / "sales.yml").read_text(encoding="utf-8").split("- name: region", 1)
    head = head.replace("order_date, region,", "order_date, 1 as region,", 1).replace("id: sales", "id: other", 1)
    (folder / "other.yml").write_text(head + "- name: region\n    type: integer" + tail, encoding="utf-8")
    (folder / "dashboards" / "B.json").write_text(json.dumps({
        "yamlboard_dashboard": 1, "name": "B", "variables": [{"field": "region"}, {"field": "quantity"}],
        "cells": [{"report": "sales"}, {"report": "other"}]}), encoding="utf-8")


@pytest.mark.parametrize("asked_for, said", [
    ({"filter:region": json.dumps([IMAGE, LINK, BARE])}, "Sign in again"),  # taken by a chart, refused by the other
    ({"filter:region": json.dumps([[LINK]]), "filter:quantity": json.dumps([IMAGE]), "period": IMAGE, "grain": LINK}, "the period"),
    ({"period": "custom", "from": BARE, "to": LINK}, "the dates of the period"),
    ({"filter:" + IMAGE: "[]", "filter:" + LINK: json.dumps([BARE])}, "a filter this dashboard does not have"),
    ({"dashboard": LINK, "filter:region": json.dumps([IMAGE])}, "which is not here")])
def test_an_address_puts_no_link_or_image_on_a_dashboard(tmp_path, asked_for, said):
    """The first case quotes the values. The others quote nothing of the address: they fail the day a notice does."""
    _dashboard(tmp_path / "reports")
    address = urllib.parse.urlencode({"dashboard": "B"} | asked_for)
    with (_served(["yamlboard", "run", str(tmp_path / "reports"), "--log-dir", str(tmp_path / "logs")], tmp_path / "log") as url,
          _page() as (page, asked)):
        page.goto(f"{url}/dashboard?{address}")
        page.get_by_text(said).first.wait_for(timeout=60_000)
        page.locator("[data-testid=stVegaLiteChart], [data-testid=stAlert]").first.wait_for(timeout=30_000)
        page.wait_for_timeout(2000)
        assert _outside(page) == [] and not [u for u in asked if "e.example" in u]
