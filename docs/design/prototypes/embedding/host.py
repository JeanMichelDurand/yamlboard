"""PROTOTYPE: the host application's server. It signs its reader in (here: a link), and signs the board's tokens.

A real host does the same three things in its own language: check its own session, copy the nonce, sign.
"""

from __future__ import annotations

import json
import os
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from joserfc import jwt
from joserfc.jwk import ECKey

CONFIG = json.loads(Path(os.environ["EMBED_CONFIG"]).read_text(encoding="utf-8"))
KEYS, WEB = Path(CONFIG["keys"]), Path(os.environ["EMBED_WEB"])
PAGE = f"""<!doctype html><meta charset="utf-8"><title>Portal</title><app-root></app-root>
<script>const BOARD = {json.dumps(CONFIG["audience"])}</script><script type="module" src="/main.js"></script>"""
LIFETIME = int(os.environ.get("EMBED_LIFETIME", "300"))
READERS = {"ana": "ana@example.com", "bob": "bob@example.com", "zoe": "zoe@elsewhere.example"}
signing: list[ECKey] = []


def new_key(keep: int) -> None:
    """Sign with a new key from now on; publish it with the ``keep`` keys before it."""
    signing.append(ECKey.generate_key("P-256", {"kid": f"k{len(signing) + 1}"}, private=True))
    published = [k.as_dict(private=False) for k in signing[-1 - keep:]]
    KEYS.write_text(json.dumps({"keys": published}), encoding="utf-8")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes = b"", kind: str = "application/json", **headers: str) -> None:
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Cache-Control": "no-store", **headers}.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def _reader(self) -> str | None:
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("host_session")
        return cookie.value if cookie and cookie.value in READERS else None

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/login":  # stands for the host's own sign-in, which would not be a link nor trust a name
            who = parse_qs(url.query).get("as", [""])[0]
            if who not in READERS:  # nothing from the address goes into a header unchecked
                return self._send(400)
            self._send(303, Location="/", Set_Cookie=f"host_session={who}; HttpOnly; SameSite=Lax; Path=/")
        elif url.path == "/main.js":
            self._send(200, (WEB / "main.js").read_bytes(), "text/javascript")
        elif url.path == "/":
            self._send(200, PAGE.encode(), "text/html; charset=utf-8")
        else:
            self._send(404)

    def do_POST(self) -> None:
        body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 4096))
        if self.headers.get("Origin") not in CONFIG["origins"]:  # another site asking with the reader's cookie
            return self._send(403)
        if self.path == "/rotate":  # test only: a real host rotates in its own key store
            new_key(int(json.loads(body)["keep"]))
            return self._send(204)
        who = self._reader()
        if self.path != "/api/board-token" or who is None:
            return self._send(401)
        now = int(time.time())
        token = jwt.encode(
            {"alg": "ES256", "typ": "yamlboard-embed+jwt", "kid": signing[-1].kid},
            {"iss": CONFIG["issuer"], "aud": CONFIG["audience"], "sub": f"user-{who}", "email": READERS[who],
             "name": who.capitalize(), "nonce": str(json.loads(body)["nonce"]), "iat": now, "exp": now + LIFETIME},
            signing[-1])
        self._send(200, json.dumps({"token": token}).encode())


if __name__ == "__main__":
    new_key(keep=0)
    ThreadingHTTPServer(("127.0.0.1", int(os.environ["EMBED_HOST_PORT"])), Handler).serve_forever()
