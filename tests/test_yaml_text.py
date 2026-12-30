"""The error of a file that is not valid gives the reason and the line, and nothing of what the file holds."""

from __future__ import annotations

import json
import logging
import traceback
from pathlib import Path

import pytest

from yamlboard import access, channels, cli, engine, import_cmd, region, schema, theme, yaml_text

APP = Path(cli.__file__).with_name("app.py")
PASSWORD = "Zq7wvXk9"  # invented; its two halves are looked for too
VALUES = {  # what a line of a file holds, wrong in each of PyYAML's ways
    "a colon": f"postgresql://ana:{PASSWORD}@db/shop: x",
    "an alias": f"*{PASSWORD}",
    "an anchor": f"&{PASSWORD} x\n  b: &{PASSWORD} y\n  c: *no{PASSWORD}",
    "a tag": f"!{PASSWORD} x",
    "a tag handle": f"!{PASSWORD}!x y",
    "a python tag": f"!!python/name:{PASSWORD} x",
    "a percent": f"%{PASSWORD}",
    "an at": f"@{PASSWORD}",
    "a bar": f"|{PASSWORD}",
    "an open quote": f'"{PASSWORD}',
    "after a quote": f'"a" {PASSWORD}',
    "an escape": f'"\\{PASSWORD}"',
    "a bracket": f"[{PASSWORD}",
    "a brace": f"{{{PASSWORD}: [}}",
    "a control character": f"{PASSWORD}\x01",
    "no integer": f"!!int {PASSWORD}",
    "no boolean": f"!!bool {PASSWORD}",
    "no date": f"!!timestamp {PASSWORD}",
    "no binary": f"!!binary {PASSWORD}é",
    "a tab": f"x\n\t{PASSWORD}: y",
    "a second document": f"x\n--- {PASSWORD}\n... {PASSWORD}",
}


def quiet(text: str) -> None:
    for piece in (PASSWORD, PASSWORD[:4], PASSWORD[4:], "Zq", "k9", "ana:", "unicode string", "input_value"):
        assert piece not in text, text


def whole(e: BaseException) -> str:
    """The error and all that is chained to it, whether Python would print it or not."""
    out, todo, seen = [], [e], set()
    while todo:
        at = todo.pop()
        if at is not None and id(at) not in seen:
            seen.add(id(at))
            out += [str(at), repr(at.args)]
            todo += [at.__cause__, at.__context__]
    return "\n".join([*out, "".join(traceback.format_exception(e, limit=0))])


@pytest.mark.parametrize("value", VALUES.values(), ids=VALUES)
def test_no_piece_of_a_value(value):
    with pytest.raises(yaml_text.BadYaml) as e:
        yaml_text.load(f"a:\n  url: {value}\n")
    quiet(whole(e.value))


@pytest.mark.parametrize(("text", "said"), [
    ("a: 1\nb: c: d\n", "mapping values are not allowed here, line 2"),
    ("a: 1\nb: *c\n", "found an alias (*name) that nothing defines: quote a text that starts with *, line 2"),
    ("a: 1\nb: [1\nc: 2\n", "expected ',' or ']', line 3 (in what starts at line 2)"),
    ("a: 1\nb: 2026-02-30\n", "a value does not fit its type, such as a day that does not exist"),
    ("a:\n\tb: 1\n", "found a tab: indent with spaces, line 2"),
    ("a: 1\n---\nb: 2\n", "expected a single document: remove the second ---, line 2 (in what starts at line 1)"),
    ('"a" b\n', "found a text after the end of what the file holds: quote the whole text, line 1"),
    ("a: 1\nb: \x01\n", "found a character that YAML does not allow, line 2"),
])
def test_the_reason_and_the_line(text, said):
    with pytest.raises(yaml_text.BadYaml) as e:
        yaml_text.load(text)
    assert str(e.value) == said


FILES = {
    "datasources.yml": lambda p: engine.read_datasources(p),
    "channels.yml": lambda p: channels.load(p),
    "access.yml": lambda p: access.load(p.parent),
    "theme.yml": lambda p: theme.load(p),
    "board.yml": lambda p: region.load(p.parent),
    "r.yml": lambda p: schema.load_report(p),
    "snippets/sources.yml": lambda p: schema.shared_sources(schema.sn.shared(p.parents[1])),
    "import.yml": lambda p: import_cmd._document(p, p.read_text("utf-8")),
}


@pytest.mark.parametrize("wrong", ["a colon", "an alias", "a tag", "no integer"])
@pytest.mark.parametrize("name", FILES)
def test_the_error_of_each_file(tmp_path, name, wrong):
    value, path = VALUES[wrong], tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"id: r\nurl: {value}\n", "utf-8")
    with pytest.raises(ValueError) as e:
        FILES[name](path)
    quiet(whole(e.value))
    assert path.name in str(e.value)


@pytest.mark.parametrize("text", [
    f"providers: {PASSWORD}\n",
    f"providers: [corp]\nallow: {{emails: {PASSWORD}, domains: [1]}}\n",
    f"providers: [corp]\nallow: [{PASSWORD}]\n",
    f"embed: [{{issuer: a, audience: b, keys: k, origins: ['https://ana:{PASSWORD}@x'], domains: [a.com]}}]\n",
])
def test_a_rule_that_does_not_fit(tmp_path, text):
    (tmp_path / "access.yml").write_text(text, "utf-8")
    with pytest.raises(access.AccessError) as e:
        access.load(tmp_path)
    quiet(whole(e.value))


@pytest.mark.parametrize(("name", "text", "said"), [
    ("channels.yml", "channels: {ops: {type: slack, webhook:https://hooks.example/%s}}", "webhook…"),
    ("channels.yml", "channels: {ops: {type: slack, password=%s: 1}}", "password…"),
    ("datasources.yml", "crm: {api: 'https://x.example', auth: {type: bearer, token:%s}}", "token…"),
    ("access.yml", "providers: [corp]\nembed: [{issuer: a, audience: b, keys:%s, domains: [a.com]}]", "keys…"),
])
def test_a_value_stuck_to_its_key(tmp_path, capsys, name, text, said):
    """No space after the colon, in braces: YAML makes one key of both."""
    (tmp_path / name).write_text(text % PASSWORD, "utf-8")
    assert cli.main(["validate", str(tmp_path), "--format", "github"]) == 1
    out = "".join(capsys.readouterr())
    quiet(out)
    assert said in out


@pytest.mark.parametrize("name", ["datasources.yml", "channels.yml", "access.yml", "theme.yml", "board.yml", "r.yml", "snippets/sources.yml"])
@pytest.mark.parametrize("fmt", ["text", "github"])
@pytest.mark.parametrize("command", ["validate", "check", "test", "alert"])
def test_the_commands(tmp_path, capsys, name, fmt, command):
    if command == "alert" and fmt == "github":
        pytest.skip("alert has no --format")
    (tmp_path / "ok.yml").write_text("id: ok\ntitle: O\nsql: select 1 a\nresult_columns: [{name: a}]\n", "utf-8")
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"id: r\nurl: {VALUES['a colon']}\n", "utf-8")
    more = ["--state", str(tmp_path / "state.json")] if command == "alert" else ["--format", fmt]
    code = cli.main([command, str(tmp_path), *more])
    out = "".join(capsys.readouterr())
    quiet(out)
    if command == "validate":
        assert code == 1
        assert "mapping values are not allowed here, line 2" in out


def test_a_name_of_the_files_own_is_whole(tmp_path):
    (tmp_path / "access.yml").write_text("providers: [corp]\nrights: {Sales team: 1, finance.eu: 1}\n", "utf-8")
    with pytest.raises(access.AccessError) as e:
        access.load(tmp_path)
    assert "rights.Sales team" in str(e.value) and "rights.finance.eu" in str(e.value)


@pytest.fixture
def logs_anew():
    """The log set up by the test alone: its handlers hold the standard error of the test that made them."""
    log = logging.getLogger("yamlboard")
    held, state, propagate, level = log.handlers[:], getattr(log, "_yamlboard_setup", False), log.propagate, log.level
    log.handlers[:], log._yamlboard_setup = [], False
    yield
    for h in log.handlers:
        h.close()
    log.handlers[:], log._yamlboard_setup, log.propagate = held, state, propagate
    log.setLevel(level)


@pytest.mark.parametrize("name", ["datasources.yml", "access.yml", "theme.yml", "board.yml", "r.yml", "snippets/sources.yml", "channels.yml"])
def test_the_board(tmp_path, monkeypatch, caplog, capfd, logs_anew, name):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from yamlboard import board

    (tmp_path / "ok.yml").write_text("id: ok\ntitle: O\nsql: select 1 a\nresult_columns: [{name: a}]\n", "utf-8")
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"id: r\nurl: {VALUES['a colon']}\n", "utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    st.cache_resource.clear()
    board._access.clear()
    logs = tmp_path / "logs"
    monkeypatch.setenv("YAMLBOARD_LOG_DIR", str(logs))
    with caplog.at_level(logging.DEBUG):
        at = AppTest.from_file(str(APP), default_timeout=60).run()
    shown = [str(getattr(x, "value", "")) for kind in ("error", "warning", "exception", "markdown", "caption", "info") for x in getattr(at, kind)]
    if name in ("datasources.yml", "r.yml", "snippets/sources.yml"):
        assert any("mapping values are not allowed here, line 2" in s for s in shown), shown
    quiet("\n".join(shown) + json.dumps([str(x.proto) for x in at.exception]))
    quiet(caplog.text + "".join(capfd.readouterr()))
    files = [f for f in logs.rglob("*") if f.is_file()]
    assert files
    for file in files:
        quiet(file.read_text("utf-8"))
