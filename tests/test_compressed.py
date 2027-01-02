"""Streamlit's files compressed by the board, once each, and never twice."""

import asyncio
import gzip

import pytest

from yamlboard import compressed
from yamlboard.compressed import Compressed

SCRIPT = b"export const a = 1;\n" * 400
PATHS = frozenset(f"{base}/static/js/{name}.js" for base in ("", "/board") for name in ("index.abc", "a", "b")) | {"/static/css/index.abc.css"}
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


def get(app, path="/static/js/index.abc.js", method="GET", kind="http", raw=None, **headers):
    headers = {"accept-encoding": "gzip, deflate, br", **{k.replace("_", "-"): v for k, v in headers.items()}}
    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": kind, "method": method, "path": path, "headers": [(k.encode(), v.encode()) for k, v in headers.items() if v is not None]}
    if raw is not None:
        scope["raw_path"] = raw
    asyncio.run(app(scope, None, send))
    return sent[0]["status"], dict(sent[0]["headers"]), b"".join(m.get("body", b"") for m in sent[1:])


@pytest.mark.parametrize("path", ["/static/js/index.abc.js", "/board/static/js/index.abc.js", "/static/css/index.abc.css"])
def test_a_file_is_compressed_once(path):
    files = Files(kind=b"text/css" if path.endswith("css") else b"text/javascript")
    app = Compressed(files, PATHS)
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
    app = Compressed(Files(), PATHS)
    get(app)
    _, headers, body = get(app, **given)
    assert body == SCRIPT and b"content-encoding" not in headers and headers[b"vary"] == b"Accept-Encoding" and headers[b"etag"] == b'"x"'


@pytest.mark.parametrize("files", [
    Files(headers=(FOREVER, (b"content-encoding", b"br"))),  # already
    Files(kind=b"text/html", headers=((b"cache-control", b"no-cache"),)),  # a name Streamlit does not know: its page
    Files(headers=()), Files(status=404), Files(kind=b"font/woff2"),
    Files(headers=(FOREVER, (b"set-cookie", b"who=me")))])
def test_any_other_answer_is_left_as_it_is(files):
    app = Compressed(files, PATHS)
    for _ in range(2):
        status, headers, body = get(app)
        assert (status, body, headers) == (files.status, files.body, {**dict(files.headers), b"vary": b"Accept-Encoding"})
    assert len(files.asked) == (3 if files.status == 200 else 4)  # asked for once to see, and no more where it will stay so
    assert not app._kept and files.asked[-1]["headers"] == [(b"accept-encoding", b"gzip, deflate, br")]  # the reader's own request


@pytest.mark.parametrize("asked", [{"path": "/"}, {"path": "/media/abc.csv"}, {"path": "/_stcore/health"}, {"path": "/app/static/file.js"},
                                   {"method": "HEAD"}, {"method": "POST"}])
def test_nothing_else_is_touched(asked):
    files = Files()
    _, headers, body = get(Compressed(files, PATHS), **asked)
    assert body == SCRIPT and headers == dict(files.headers)


def test_only_the_one_path_of_a_file_is_kept():
    """Streamlit serves it under many, to somebody not signed in too: 121 of them had filled the memory for what is kept."""
    files = Files()
    app = Compressed(files, PATHS)
    spelled = [f"/static/js/{'./' * n}{'/' * m}a.js" for n in range(11) for m in range(11)][1:]
    for path in [*spelled, "/static/js/A.js", "/static/js/a.js/", "/static/js/a.js.", "/static/js/..%2Fjs/a.js", "//static/js/a.js", "/static/js/c.js",
                 "/other/static/js/a.js"]:
        _, headers, body = get(app, path)
        assert body == SCRIPT and headers == dict(files.headers)
    assert not app._kept
    get(app, "/static/js/b.js")
    assert [*app._kept] == ["/static/js/b.js"]


def test_a_path_is_taken_as_it_was_written():
    """A server decodes it: ``%61.js`` arrives as ``a.js``."""
    app = Compressed(Files(), PATHS)
    get(app, "/static/js/a.js", raw=b"/static/js/%61.js")
    assert not app._kept
    get(app, "/static/js/a.js", raw=b"/static/js/a.js")
    assert app._kept


def test_the_paths_are_streamlits_files(tmp_path):
    for folder in ("js", "css", "media"):
        (tmp_path / "static" / folder).mkdir(parents=True)
    for name in ("js/a.js", "js/a.js.map", "css/a.css", "media/a.woff2"):
        (tmp_path / "static" / name).write_bytes(b"x" * compressed.LEAST)
    (tmp_path / "static" / "js" / "small.js").write_bytes(b"x")
    assert compressed.paths(tmp_path, "") == {"/static/js/a.js", "/static/css/a.css"}
    assert compressed.paths(tmp_path, "/team/board/") == {"/team/board/static/js/a.js", "/team/board/static/css/a.css"}
    assert compressed.paths(tmp_path / "none", "") == frozenset()


class Slow(Files):
    """Answers once it is told to."""

    async def __call__(self, scope, receive, send):
        self.asked.append(scope)
        await self.go.wait()
        self.asked.pop()
        await super().__call__(scope, receive, send)


def ask_together(files, leaves, count=40):
    """What ``count`` readers receive who ask for one file at the same time; those whose number is in ``leaves`` go before it comes."""
    async def run():
        files.go = asyncio.Event()
        app = Compressed(files, PATHS)
        got = [[] for _ in range(count)]

        async def ask(n):
            async def send(message):
                got[n].append(message)
            headers = [(b"accept-encoding", b"gzip"), (b"cookie", f"reader={n}".encode())]
            await app({"type": "http", "method": "GET", "path": "/static/js/a.js", "headers": headers}, None, send)

        tasks = [asyncio.create_task(ask(n)) for n in range(count)]
        await asyncio.sleep(0.01)
        for n in leaves:
            tasks[n].cancel()
        await asyncio.sleep(0)
        files.go.set()
        ended = await asyncio.gather(*tasks, return_exceptions=True)
        assert not app._making
        return got, ended

    return asyncio.run(run())


@pytest.mark.parametrize("leaves", [(), (0,), (0, 7), range(39)])
def test_many_who_ask_at_once_wait_for_one_compression(leaves):
    """It was done for each: 27 s of CPU for 40 browsers on a board that had just started."""
    files = Slow()
    got, _ = ask_together(files, leaves)
    assert len(files.asked) == 1 and not any(name == b"cookie" for name, _ in files.asked[0]["headers"])
    for n, messages in enumerate(got):
        if n in leaves:
            assert not messages
        else:
            assert gzip.decompress(messages[1]["body"]) == SCRIPT


def test_what_is_not_kept_is_never_shared():
    files = Slow(headers=(FOREVER, (b"set-cookie", b"who=me")))
    got, _ = ask_together(files, (), 3)
    asked = [dict(s["headers"]).get(b"cookie") for s in files.asked]
    assert asked == [None, b"reader=0", b"reader=1", b"reader=2"] and all(b"".join(m.get("body", b"") for m in g[1:]) == SCRIPT for g in got)


def test_an_app_that_fails_fails_for_each():
    class Fails(Slow):
        async def __call__(self, scope, receive, send):
            raise OSError("gone")

    _, ended = ask_together(Fails(), (), 3)
    assert [str(e) for e in ended] == ["gone"] * 3


def test_the_bytes_are_asked_for_not_a_path():
    files = Files()
    app = Compressed(files, PATHS)
    scope = {"type": "http", "method": "GET", "path": "/static/js/a.js", "headers": [(b"accept-encoding", b"gzip")],
             "extensions": {"http.response.pathsend": {}, "other": {}}}

    async def send(message):
        pass

    asyncio.run(app(scope, None, send))
    assert files.asked[0]["extensions"] == {"other": {}}


@pytest.mark.parametrize(("header", "taken"), [("gzip", True), ("br;q=1.0, gzip;q=0.8", True), ("*", True), ("GZIP", True), ("", False), ("identity", False),
                                               ("gzip; q=0", False), ("x-gzip-not", False),
                                               ("*;q=0, gzip", True), ("gzip;q=0, *", False), ("*;q=0", False)])
def test_who_takes_gzip(header, taken):
    assert compressed.accepts(header.encode()) is taken


class Listens(Files):
    """Hears who leaves while it answers, as Starlette's do; or answers, then waits for it."""

    def __init__(self, after):
        super().__init__()
        self.after = after

    async def __call__(self, scope, receive, send):
        async def left():
            while (await receive())["type"] != "http.disconnect":
                pass

        listening = asyncio.create_task(left())
        await asyncio.sleep(0)
        assert not listening.done()
        await super().__call__(scope, receive, send)
        if self.after:
            await listening
        listening.cancel()


@pytest.mark.parametrize("after", [False, True])
def test_an_app_that_listens_for_who_leaves(after):
    """With a message always there, it had turned without end; with none ever, it never returned: nobody had the file."""
    got = ask_together(Listens(after), (), 3)[0]
    assert all(gzip.decompress(messages[1]["body"]) == SCRIPT for messages in got)


def test_an_app_that_never_ends_keeps_nobody(monkeypatch):
    """Each then has the file as the server gives it to them."""
    class Hangs(Files):
        async def __call__(self, scope, receive, send):
            if b"cookie" not in dict(scope["headers"]):  # ours
                await asyncio.Event().wait()
            await super().__call__(scope, receive, send)

    monkeypatch.setattr(compressed, "LONGEST", 0.05)
    files = Hangs()
    got, _ = ask_together(files, (), 3)
    assert all(b"".join(m.get("body", b"") for m in messages[1:]) == SCRIPT for messages in got) and len(files.asked) == 3


def test_an_app_that_stays_after_the_whole_file_is_not_waited_for(monkeypatch):
    class Stays(Files):
        async def __call__(self, scope, receive, send):
            await super().__call__(scope, receive, send)
            if b"cookie" not in dict(scope["headers"]):  # ours
                await asyncio.Event().wait()

    monkeypatch.setattr(compressed, "LONGEST", 0.5)
    files = Stays()
    got, _ = ask_together(files, (), 3)
    assert all(dict(messages[0]["headers"])[b"content-encoding"] == b"gzip" for messages in got) and len(files.asked) == 1


def test_two_headers_are_read_as_one():
    app = Compressed(Files(), PATHS)
    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": "/static/js/a.js", "headers": [(b"accept-encoding", b"gzip;q=0"), (b"accept-encoding", b"*")]}
    asyncio.run(app(scope, None, send))
    assert b"content-encoding" not in dict(sent[0]["headers"])
