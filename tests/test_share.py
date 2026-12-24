import base64
import json
import zlib
from pathlib import Path

import pytest

from yamlboard.lite import share

YAML = "id: r\ntitle: Réport\nsql: select 1 as a\nfields: [{name: a, type: integer}]\n"
QUERY = {"r:filters": '[{"field":"a","op":"in","values":[1]}]', "r:period:start": "last_7_days", "r:param:n": "3"}


def test_a_link_restores_the_yaml_and_the_filters():
    token = share.encode(YAML, QUERY)
    assert share.decode(token) == (YAML, QUERY)


def test_the_token_is_base64url_with_no_padding():
    token = share.encode(YAML, QUERY)
    assert token.startswith("1.") and set(token[2:]) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def test_a_link_holds_only_the_link_keys():
    token = share.encode(YAML, {**QUERY, "example": "earthquakes", "share": "x", "other": "y"})
    assert share.decode(token)[1] == QUERY
    body = json.dumps({"yaml": YAML, "query": {"example": "e", "r:param:n": "1", "r:param:m": 2}})
    forged = "1." + base64.urlsafe_b64encode(zlib.compress(body.encode())).decode().rstrip("=")
    assert share.decode(forged)[1] == {"r:param:n": "1"}  # a key that is not one of url_state's, a value that is no text


def test_the_link_is_the_page_address_with_the_token():
    address = share.link("https://x.github.io/yamlboard/lite/", YAML, QUERY)
    assert address.startswith("https://x.github.io/yamlboard/lite/?share=1.")
    assert share.decode(address.split("=", 1)[1])[0] == YAML


def test_a_long_report_warns_and_a_short_one_does_not():
    assert not share.too_long(share.link("https://x/", YAML, QUERY))
    noise = "\n".join(f"# {zlib.crc32(str(i).encode()):08x}{zlib.crc32(str(-i).encode()):08x}" for i in range(2000))
    assert share.too_long(share.link("https://x/", YAML + noise, QUERY))


@pytest.mark.parametrize("token", [
    "", "no-dot", "2.abc", "1.", "1.!!!!", "1." + base64.urlsafe_b64encode(b"not deflate").decode(),
    "1." + base64.urlsafe_b64encode(zlib.compress(b"[1,2]")).decode(),
    "1." + base64.urlsafe_b64encode(zlib.compress(b'{"yaml": "", "query": {}}')).decode(),
    "1." + base64.urlsafe_b64encode(zlib.compress(b'{"yaml": "id: a", "query": []}')).decode(),
    "1." + base64.urlsafe_b64encode(zlib.compress(b"\xff\xfe")).decode(),
])
def test_a_token_that_is_none_is_refused(token):
    with pytest.raises(share.ShareError):
        share.decode(token)


def test_a_bomb_is_refused_not_unpacked():
    bomb = zlib.compress(b'{"yaml": "' + b"a" * (share.MAX_YAML * 4) + b'", "query": {}}', 9)
    assert len(bomb) < 10_000
    with pytest.raises(share.ShareError, match="too large"):
        share.decode("1." + base64.urlsafe_b64encode(bomb).decode().rstrip("="))


def test_a_link_cut_short_says_so():
    token = share.encode(YAML, QUERY)
    with pytest.raises(share.ShareError, match="cut short"):
        share.decode(token[: len(token) // 2])


# --- the lite pages, run by AppTest --------------------------------------------

REPORT_YAML = """\
id: r
title: R
datasource: x
sql: SELECT a FROM (VALUES (1), (2), (3)) v(a) WHERE a <= :k
parameters:
  - {name: k, type: integer, default: 3}
fields:
  - {name: a, type: integer, filterable: true, aggregations: [sum]}
"""
LINKED = {"r:filters": '[{"field":"a","op":"in","values":[1]}]', "r:param:k": "2"}
# A lite page as AppTest can run it: its real source, compiled with the top-level await that stlite allows.
RUNNER = """\
import ast, inspect
from pathlib import Path

code = compile(Path({source!r}).read_text(encoding="utf-8"), {source!r}, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
done = eval(code, {{"__name__": "__main__"}})
if inspect.iscoroutine(done):  # the fakes never suspend: one step runs it (a page runs inside the entry's)
    try:
        done.send(None)
    except StopIteration:
        pass
"""


@pytest.fixture
def lite_app(tmp_path, monkeypatch):
    """yamlboard lite's entry script and report page, with no browser: DuckDB-WASM is Python's DuckDB."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from tests.test_lite import _browser_like
    from yamlboard import ui
    from yamlboard.lite import duck, report_source

    async def connect():
        return "test"

    async def query(sql, binds=None):
        return _browser_like(sql)

    monkeypatch.setattr(duck, "connect", connect)
    monkeypatch.setattr(duck, "query", query)
    # As Chrome and Edge do (JSPI): a statement is waited for, with no rerun that would draw the page a second time.
    monkeypatch.setattr(report_source.make, "__defaults__", (lambda: True,))
    monkeypatch.setattr(report_source, "_wait", _browser_like)
    monkeypatch.setattr(report_source, "enable_components", lambda: None)
    monkeypatch.setattr(ui, "logo", lambda path: None)
    monkeypatch.setattr(st, "set_page_config", lambda **kwargs: None)
    lite = Path(share.__file__).parent
    (tmp_path / "lite_pages").mkdir()
    for name in ("app.py", "lite_pages/file.py", "lite_pages/schema.py", "lite_pages/query.py", "lite_pages/report.py"):
        stub = name not in ("app.py", "lite_pages/report.py")
        (tmp_path / name).write_text("" if stub else RUNNER.format(source=str(lite / name)), encoding="utf-8")
    return AppTest.from_file(str(tmp_path / "app.py"), default_timeout=30)


def test_opening_a_link_keeps_its_filters_and_parameters(lite_app):
    lite_app.query_params["share"] = share.encode(REPORT_YAML, LINKED)
    at = lite_app.run()
    assert not at.exception
    assert at.session_state.yaml_text == REPORT_YAML
    # AppTest gives a value as a list up to Streamlit 1.64, as text on 1.69.
    params = {k: at.query_params[k] for k in at.query_params}
    assert {k: v if isinstance(v, str) else v[0] for k, v in params.items()} == LINKED


def test_the_link_shown_follows_a_change(lite_app):
    lite_app.query_params["share"] = share.encode(REPORT_YAML, {})
    at = lite_app.run()
    at.session_state.source = {"kind": "duckdb", "name": "t.duckdb"}
    at.session_state.share_open = True
    at.switch_page("lite_pages/report.py").run()  # AppTest does not stay on the page a script switched to
    assert not at.exception
    at.sidebar.number_input[0].set_value(2)
    # The parameter is in the sidebar's form: on Streamlit 1.69 AppTest keeps the old value until it is submitted.
    next(b for b in at.sidebar.button if b.label == "Run").click().run()
    assert not at.exception
    assert share.decode(at.code[0].value.split("share=", 1)[1])[1] == {"r:param:k": "2"}
