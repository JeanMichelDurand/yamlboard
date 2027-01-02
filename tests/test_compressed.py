"""Streamlit's files compressed by the board, once each, and never twice."""

import asyncio
import gzip

import pytest

from yamlboard import compressed
from yamlboard.compressed import Compressed

SCRIPT = b"export const a = 1;\n" * 400
FOREVER = (b"cache-control", b"public, immutable, max-age=31536000")


class Files:
    """An app that answers as Streamlit does, and counts."""

    def __init__(self, body=SCRIPT, kind=b"text/javascript; charset=utf-8", status=200, headers=(FOREVER,)):
        self.body, self.asked = body, []
        self.headers = [(b"content-type", kind), (b"content-length", str(len(body)).encode()), (b"etag", b'"x"'), *headers]
        self.status = status

    async def __call__(self, scope, receive, send):
        self.asked.append(scope)
        await send({"type": "http.response.start", "status": self.status, "headers": self.headers})
        for at in range(0, len(self.body), 3000):
            await send({"type": "http.response.body", "body": self.body[at:at + 3000], "more_body": True})
        await send({"type": "http.response.body", "body": b""})


def get(app, path="/static/js/index.abc.js", method="GET", kind="http", **headers):
    headers = {"accept-encoding": "gzip, deflate, br", **{k.replace("_", "-"): v for k, v in headers.items()}}
    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": kind, "method": method, "path": path, "headers": [(k.encode(), v.encode()) for k, v in headers.items() if v is not None]}
    asyncio.run(app(scope, None, send))
    return sent[0]["status"], dict(sent[0]["headers"]), b"".join(m.get("body", b"") for m in sent[1:])


@pytest.mark.parametrize("path", ["/static/js/index.abc.js", "/board/static/js/index.abc.js", "/static/css/index.abc.css"])
def test_a_file_is_compressed_once(path):
    files = Files(kind=b"text/css" if path.endswith("css") else b"text/javascript")
    app = Compressed(files)
    for _ in range(3):
        status, headers, body = get(app, path)
        assert status == 200 and gzip.decompress(body) == SCRIPT
        assert headers[b"content-encoding"] == b"gzip" and headers[b"vary"] == b"Accept-Encoding"
        assert headers[b"content-length"] == str(len(body)).encode() and headers[b"cache-control"] == FOREVER[1]
        assert b"etag" not in headers  # the file's, as it is
    assert len(files.asked) == 1


@pytest.mark.parametrize("given", [{"accept_encoding": None}, {"accept_encoding": "br"}, {"accept_encoding": "gzip;q=0, br"}, {"range": "bytes=0-9"},
                                   {"if_none_match": '"x"'}, {"if_modified_since": "Sat, 02 Jan 2027 00:00:00 GMT"}])
def test_who_does_not_take_it_gets_the_file_as_it_is(given):
    app = Compressed(Files())
    get(app)
    _, headers, body = get(app, **given)
    assert body == SCRIPT and b"content-encoding" not in headers and headers[b"vary"] == b"Accept-Encoding" and headers[b"etag"] == b'"x"'


@pytest.mark.parametrize("files", [
    Files(headers=(FOREVER, (b"content-encoding", b"br"))),  # already
    Files(kind=b"text/html", headers=((b"cache-control", b"no-cache"),)),  # a name Streamlit does not know: its page
    Files(headers=()), Files(status=404), Files(kind=b"font/woff2"), Files(body=b"a = 1")])
def test_any_other_answer_is_left_as_it_is(files):
    app = Compressed(files)
    for _ in range(2):
        status, headers, body = get(app)
        assert (status, body, headers) == (files.status, files.body, dict(files.headers))
    assert len(files.asked) == 2


@pytest.mark.parametrize("asked", [{"path": "/"}, {"path": "/media/abc.csv"}, {"path": "/_stcore/health"}, {"path": "/app/static/file.js"},
                                   {"method": "HEAD"}, {"method": "POST"}])
def test_nothing_else_is_touched(asked):
    files = Files()
    _, headers, body = get(Compressed(files), **asked)
    assert body == SCRIPT and headers == dict(files.headers)


def test_what_is_kept_has_a_limit(monkeypatch):
    monkeypatch.setattr(compressed, "MOST", 100)
    files = Files()
    app = Compressed(files)
    sizes = [len(get(app, f"/static/js/{n}.js")[2]) for n in range(3)]
    assert app._used <= 100 and app._used == sum(sizes[:len(app._kept)]) and len(app._kept) < 3
    assert gzip.decompress(get(app, "/static/js/2.js")[2]) == SCRIPT


def test_the_bytes_are_asked_for_not_a_path():
    files = Files()
    app = Compressed(files)
    scope = {"type": "http", "method": "GET", "path": "/static/js/a.js", "headers": [(b"accept-encoding", b"gzip")],
             "extensions": {"http.response.pathsend": {}, "other": {}}}

    async def send(message):
        pass

    asyncio.run(app(scope, None, send))
    assert files.asked[0]["extensions"] == {"other": {}}


@pytest.mark.parametrize(("header", "taken"), [("gzip", True), ("br;q=1.0, gzip;q=0.8", True), ("*", True), ("GZIP", True), ("", False), ("identity", False),
                                               ("gzip; q=0", False), ("x-gzip-not", False)])
def test_who_takes_gzip(header, taken):
    assert compressed.accepts(header.encode()) is taken
