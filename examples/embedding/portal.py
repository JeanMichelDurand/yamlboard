"""An application that shows a yamlboard report in its page, and tells the board who its reader is (docs/how-to/embed.md).

    yamlboard run examples/embedding/reports --server.address 127.0.0.1 --server.port 8501
    python examples/embedding/portal.py            # then open http://localhost:4200

It needs `joserfc` (`pip install "yamlboard[auth]"`). To try on one machine only: the sign-in is a link that trusts the name
in it. What a real application copies, in its own language, is `token` and the four checks before it.
"""

from __future__ import annotations

import argparse
import json
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from joserfc import jwt
from joserfc.jwk import ECKey

READERS = {"ana": "ana@example.com", "bob": "bob@example.com"}  # the application's own users
AUDIENCE = "yamlboard-demo"  # access.yml: embed.audience
LIFETIME = 300  # seconds, the most the board accepts

PAGE = """<!doctype html><meta charset="utf-8"><title>Portal</title>
<p>__WHO__ · <a href="/login?as=ana">Ana</a> · <a href="/login?as=bob">Bob</a> · <a href="/logout">Sign out</a></p>
<iframe id="board" src="__BOARD__/__PATH__" title="Report" style="width: 100%; height: 85vh; border: 0"></iframe>
<script>
const BOARD = "__BOARD__", frame = document.getElementById("board")
window.addEventListener("message", async (e) => {
  // Only the board, only from this frame, only this message: Streamlit sends others.
  if (e.origin !== BOARD || e.source !== frame.contentWindow || e.data?.type !== "yamlboard:token-request") return
  const answer = await fetch("/api/board-token", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nonce: e.data.nonce }) })
  const message = answer.ok ? { type: "yamlboard:token", nonce: e.data.nonce, token: (await answer.json()).token }
                            : { type: "yamlboard:end" }  // signed out here: the board empties at once
  frame.contentWindow.postMessage(message, BOARD)
})
</script>"""


class Portal(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, board: str, keys: Path, lifetime: int = LIFETIME):
        super().__init__(("127.0.0.1", port), Handler)
        self.origin, self.board, self.keys, self.lifetime = f"http://localhost:{self.server_port}", board, keys, lifetime
        self.signing: list[ECKey] = []
        self.new_key()

    def new_key(self, keep: int = 0) -> None:
        """Sign with a new key from now on, and publish it beside the ``keep`` ones before it. The private key stays here."""
        self.signing.append(ECKey.generate_key("P-256", {"kid": f"{int(time.time())}-{len(self.signing)}"}, private=True))
        public = [k.as_dict(private=False) for k in self.signing[-1 - keep:]]
        self.keys.write_text(json.dumps({"keys": public}, indent=2), encoding="utf-8")

    def token(self, who: str, nonce: str) -> str:
        now, key = int(time.time()), self.signing[-1]
        return jwt.encode(
            {"alg": "ES256", "typ": "yamlboard-embed+jwt", "kid": key.kid},
            {"iss": self.origin, "aud": AUDIENCE, "nonce": nonce, "iat": now, "exp": now + self.lifetime,
             "sub": f"user-{who}", "email": READERS[who], "name": who.capitalize()}, key)


class Handler(BaseHTTPRequestHandler):
    server: Portal

    def _send(self, code: int, body: bytes = b"", kind: str = "application/json", **headers: str) -> None:
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store", **headers}.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def _reader(self) -> str | None:
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("portal_session")
        return cookie.value if cookie and cookie.value in READERS else None

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path in ("/login", "/logout"):  # stands for the application's own sign-in
            who = parse_qs(url.query).get("as", [""])[0]
            session = f"portal_session={who if who in READERS else ''}; HttpOnly; SameSite=Lax; Path=/"
            self._send(303, Location="/", Set_Cookie=session)
        elif url.path in ("/", "/dashboard"):
            path = "embed?report=sales" if url.path == "/" else "embed-dashboard?dashboard=Regions"
            page = PAGE.replace("__WHO__", self._reader() or "Nobody").replace("__BOARD__", self.server.board)
            self._send(200, page.replace("__PATH__", path).encode(), "text/html; charset=utf-8")
        else:
            self._send(404)

    def do_POST(self) -> None:
        body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4096))
        if self.path != "/api/board-token":
            self._send(404)
        elif self.headers.get("Origin") != self.server.origin:  # another site, asking with the reader's cookie
            self._send(403)
        elif (who := self._reader()) is None:  # the reader comes from this application's session, never from the request
            self._send(401)
        else:
            self._send(200, json.dumps({"token": self.server.token(who, str(json.loads(body)["nonce"]))}).encode())

    def log_message(self, *args: object) -> None:
        pass


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--port", type=int, default=4200)
    args.add_argument("--board", default="http://127.0.0.1:8501")
    args.add_argument("--keys", type=Path, default=Path(__file__).with_name("reports") / "portal-keys.json")
    given = args.parse_args()
    portal = Portal(given.port, given.board, given.keys)
    print(f"Open {portal.origin}")
    portal.serve_forever()
