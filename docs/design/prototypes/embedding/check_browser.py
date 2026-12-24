"""The prototype in a real browser: portal.test and board.test are two sites, both on this machine.

    uv run --with playwright python docs/design/prototypes/embedding/check_browser.py WORK_DIR build
    uv run --with playwright python docs/design/prototypes/embedding/check_browser.py WORK_DIR access|life|hostile|unframed

One group of checks a run; the four can run side by side. Needs Google Chrome. Prints one line a check.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import start
from playwright.sync_api import Browser, Frame, Page, sync_playwright

WORK, GROUP = Path(sys.argv[1]).resolve(), sys.argv[2]
PORT = {"access": 1, "life": 2, "hostile": 3, "unframed": 4}.get(GROUP, 0)
PORTAL, BOARD, EVIL = (f"http://{n}.test:{p + PORT}" for n, p in (("portal", 4240), ("board", 8640), ("evil", 4240)))
LIFETIME = {"life": 14}.get(GROUP, 300)
REGIONS = {"North", "South", "East", "West"}
WAITING = "This board opens inside its application"
failed: list[str] = []


def check(name: str, ok: Any, seen: object = "") -> None:
    print(("ok    " if ok else "FAIL  ") + name + (f"  [{seen}]" if seen != "" else ""), flush=True)
    if not ok:
        failed.append(name)


def until(test: Callable[[], Any], seconds: float = 15) -> Any:
    end = time.time() + seconds
    while time.time() < end:
        try:
            if found := test():
                return found
        except Exception:  # noqa: BLE001, S110 — the frame is being replaced
            pass
        time.sleep(0.1)
    return None


def frame(page: Page) -> Frame:
    return next(f for f in page.frames if f.url.startswith(BOARD))


def text(page: Page) -> str:
    return frame(page).evaluate("document.body.textContent")


def regions(page: Page) -> set[str]:
    return {r for r in REGIONS if r in " ".join(frame(page).locator("svg text").all_text_contents())}


def title(page: Page) -> list[str]:
    return frame(page).locator("h1").all_text_contents()


def portal(browser: Browser, who: str, **options: Any) -> Page:
    page = browser.new_context(viewport={"width": 1200, "height": 820}, **options).new_page()
    page.goto(f"{PORTAL}/login?as={who}")
    return page


def log() -> str:
    return (WORK / GROUP / "board.out").read_text() + (WORK / GROUP / "logs" / "yamlboard.log").read_text()


def rotate(keep: int) -> None:
    request = urllib.request.Request(f"http://127.0.0.1:{4240 + PORT}/rotate", json.dumps({"keep": keep}).encode(),
                                     {"Origin": PORTAL})
    urllib.request.urlopen(request).close()


def access(browser: Browser) -> None:
    began = time.time()
    ana = portal(browser, "ana")
    check("ana sees North only", until(lambda: regions(ana) == {"North"}), f"{time.time() - began:.1f} s, page included")
    ana.screenshot(path=WORK / "ana.png")
    check("ana is not offered the report behind a right", "Margins" not in text(ana))
    ana.get_by_role("button", name="Margins").click()
    until(lambda: title(ana) == ["Regional sales"])  # the report she may see, in its place
    ana.wait_for_timeout(1500)
    check("nor by its address", "Margins" not in text(ana))
    ana.get_by_role("button", name="Dashboard").click()
    check("ana's dashboard has her rows", until(lambda: regions(ana) == {"North"} and "My regions" in text(ana)))
    check("and not the other cell", "Margins" not in text(ana))

    bob = portal(browser, "bob")
    check("bob sees South and East", until(lambda: regions(bob) == {"South", "East"}))
    check("on the report the address names, not the first one", title(bob) == ["Regional sales"], frame(bob).url)
    frame(bob).goto(f"{BOARD}/?report=regional_sales&embed=true")
    until(lambda: title(bob))
    bob.wait_for_timeout(1000)
    print("note  the address by the report's id opens", title(bob))
    bob.get_by_role("button", name="Margins").click()
    check("bob opens the report behind the right", until(lambda: title(bob) == ["Margins"]))
    bob.get_by_role("button", name="Dashboard").click()
    check("bob's dashboard has both cells", until(lambda: "Margins" in text(bob) and "My regions" in text(bob)))
    bob.wait_for_timeout(1500)
    bob.screenshot(path=WORK / "bob-dashboard.png")

    cookies = {c["name"]: c["sameSite"] for c in ana.context.cookies(BOARD)}
    check("no sign-in cookie on the board", "_streamlit_user" not in cookies, cookies)

    frame(bob).goto(f"{BOARD}/?report=Regional%20sales&embed=true")
    until(lambda: title(bob) == ["Regional sales"] and regions(bob) == {"South", "East"})
    frame(bob).get_by_text("Download", exact=True).click()
    with bob.expect_download(timeout=8000) as download:
        frame(bob).get_by_text("CSV").first.click()
    check("a download works in the frame", download.value.path().stat().st_size > 0, download.value.suggested_filename)

    page = portal(browser, "ana")
    until(lambda: regions(page) == {"North"})
    page.wait_for_timeout(2500)  # the page still redraws after its chart: a menu opened before that closes
    answers: list[int] = []
    page.on("response", lambda r: answers.append(r.status) if "upload_file" in r.url else None)
    frame(page).locator("button").filter(has_text="folder_open").first.click()
    page.wait_for_timeout(1500)
    frame(page).locator("input[type=file]").first.set_input_files(
        {"name": "view.json", "mimeType": "application/json", "buffer": b"{}"})
    page.wait_for_timeout(2500)  # not `until`: Playwright delivers no event during a plain sleep
    check("known limit: a file opened in the frame is refused (XSRF cookie Lax)", answers == [403], answers)

    rotate(keep=1)
    page = portal(browser, "ana")
    check("a new key, published beside the old, signs in", until(lambda: regions(page) == {"North"}))
    rotate(keep=0)
    page = portal(browser, "ana")
    check("the old key withdrawn, the new one signs in", until(lambda: regions(page) == {"North"}))
    check("no token in the logs or the session", "eyJ" not in log() and "CHECK" not in log())
    check("the log names the reader", "email=ana%40example.com" in log() or "email=ana@example.com" in log())


def life(browser: Browser) -> None:
    page = portal(browser, "ana")
    asked: list[float] = []
    page.on("request", lambda r: asked.append(time.time()) if r.url.endswith("/api/board-token") else None)
    until(lambda: regions(page) == {"North"})
    frame(page).evaluate("document.querySelector('[data-testid=stApp]').dataset.mark = 'same'")
    runs = log().count(" run ") + log().count("SELECT")
    page.wait_for_timeout((LIFETIME + 4) * 1000)
    check("renewed past the first token's end", regions(page) == {"North"}, f"{len(asked)} more tokens")
    check("without running the page's queries again", log().count(" run ") + log().count("SELECT") == runs)

    rules = WORK / GROUP / "reports" / "access.yml"
    rules.write_text(rules.read_text().replace("- values: [North]\n", "- values: [West]\n"))
    check("access.yml changed, the page untouched: the renewal applies it",
          until(lambda: regions(page) == {"West"}, LIFETIME + 5))
    rules.write_text(rules.read_text().replace("- values: [West]\n", "- values: [North]\n"))

    allowed = rules.read_text()
    rules.write_text(allowed.replace("domains: [example.com, hq.example.com]", "domains: [hq.example.com]"))
    check("no longer allowed by access.yml: the renewal empties the board",
          until(lambda: "your account is not allowed here" in text(page) and not regions(page), LIFETIME + 5))
    rules.write_text(allowed)
    check("allowed again: the renewal opens it", until(lambda: regions(page) == {"North"}, LIFETIME + 5))

    page.context.add_cookies([{"name": "host_session", "value": "bob", "url": PORTAL}])
    check("another reader in the same tab: their rows, not a mix",
          until(lambda: regions(page) == {"South", "East"}, LIFETIME + 5))
    page.context.clear_cookies()
    began = time.time()
    check("signed out of the host: the board empties", until(lambda: WAITING in text(page), LIFETIME + 5),
          f"{time.time() - began:.0f} s, tokens of {LIFETIME} s")

    silent = portal(browser, "ana")
    until(lambda: regions(silent) == {"North"})
    silent.route("**/api/board-token", lambda route: None)  # the host stops answering
    check("a silent host: the board empties at the token's end", until(lambda: WAITING in text(silent), LIFETIME + 5))


def stale(browser: Browser) -> None:
    """A reader who disables the board's timers: the server refuses by itself."""
    context = browser.new_context(viewport={"width": 1200, "height": 1600})
    context.add_init_script(
        "const t = window.setTimeout; window.setTimeout = (f, ms, ...a) => t(f, ms > 4000 ? 1e8 : ms, ...a)")
    page = context.new_page()
    page.goto(f"{PORTAL}/login?as=ana")
    until(lambda: regions(page) == {"North"})
    frame(page).get_by_text("Detail", exact=True).click()
    until(lambda: frame(page).locator("[data-testid=stBidiComponentRegular] table").count())
    page.wait_for_timeout((LIFETIME + 1) * 1000)
    header = frame(page).locator("th").filter(has_text="Amount").first
    header.click()  # a fragment's rerun: `gate` does not run
    check("timers disabled: a query after the end is refused",
          until(lambda: "session in the application has ended" in text(page) or WAITING in text(page), 8),
          "by the query" if "has ended" in text(page) else "by the gate")


def hostile(browser: Browser) -> None:
    alone = browser.new_context().new_page()
    alone.goto(f"{BOARD}/?report=Regional%20sales&embed=true")
    check("opened without a host: nothing", until(lambda: WAITING in alone.inner_text("body")))
    check("the address names no token", "token" not in alone.url)

    out = browser.new_context().new_page()
    out.goto(PORTAL)
    check("no session in the host: nothing", until(lambda: WAITING in text(out)))
    zoe = portal(browser, "zoe")
    check("vouched for, but not allowed by access.yml", until(lambda: "your account is not allowed here" in text(zoe)))

    evil = browser.new_context().new_page()
    messages: list[str] = []
    evil.on("console", lambda m: messages.append(m.text))
    evil.goto(EVIL)
    evil.wait_for_timeout(2000)
    check("a site not listed cannot frame the board",
          until(lambda: any("frame-ancestors" in m for m in messages)), next((m for m in messages if "frame-ancestors" in m), "")[:100])

    ana = browser.new_context().new_page()
    ana.add_init_script("window.seen = []; addEventListener('message', (e) => {"
                        " if (e.data?.type === 'yamlboard:token-request') window.seen.push(e.data.nonce) })")
    tokens: list[str] = []
    ana.on("response", lambda r: tokens.append(r.json()["token"]) if r.url.endswith("/api/board-token") else None)
    ana.goto(f"{PORTAL}/login?as=ana")
    until(lambda: regions(ana) == {"North"})
    victim = browser.new_context().new_page()  # no session in the host: its frame waits
    victim.add_init_script("window.seen = []; addEventListener('message', (e) => {"
                           " if (e.data?.type === 'yamlboard:token-request') window.seen.push(e.data.nonce) })")
    victim.route("**/api/board-token", lambda route: None)
    victim.goto(PORTAL)
    until(lambda: victim.evaluate("window.seen.length"))
    send = ("([token, board]) => document.querySelector('iframe').contentWindow.postMessage("
            "{type: 'yamlboard:token', nonce: window.seen.at(-1), token}, board)")
    victim.evaluate(send, [tokens[0], BOARD])
    check("ana's token replayed in another session is refused",
          until(lambda: "embed token refused: nonce" in log()) and WAITING in text(victim))

    blocked = browser.new_context()
    blocked.add_init_script("if (window !== parent) Object.defineProperty(window, 'localStorage',"
                            " { get() { throw new DOMException('blocked', 'SecurityError') } })")
    page = blocked.new_page()
    page.goto(f"{PORTAL}/login?as=ana")
    check("browser storage refused in the frame: it still opens", until(lambda: regions(page) == {"North"}))
    check("no token in the logs", "eyJ" not in log())


def unframed(browser: Browser) -> None:
    """The board served without frame-ancestors, on a page of a site that is not listed."""
    evil = browser.new_context().new_page()
    evil.add_init_script("window.got = []; addEventListener('message', (e) => window.got.push(e.data?.type))")
    evil.goto(EVIL)
    check("framed by a site not listed, without the header: nothing", until(lambda: WAITING in text(evil)))
    evil.wait_for_timeout(5000)
    got = evil.evaluate("window.got")
    check("and that site is not asked", "yamlboard:token-request" not in got, got)


def main() -> int:
    if GROUP == "build":
        start.build(WORK / "web")
        return 0
    if GROUP == "unframed":
        os.environ["EMBED_NO_POLICY"] = "1"
    servers = start.start(WORK / GROUP, WORK / "web", PORTAL, BOARD, LIFETIME)
    try:
        until(lambda: urllib.request.urlopen(f"http://127.0.0.1:{8640 + PORT}/_stcore/health").status == 200, 40)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", args=["--host-resolver-rules=MAP *.test 127.0.0.1"])
            for group in {"access": [access], "life": [stale, life], "hostile": [hostile], "unframed": [unframed]}[GROUP]:
                group(browser)
            print("browser", browser.version)
    finally:
        for s in servers:
            s.terminate()
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
