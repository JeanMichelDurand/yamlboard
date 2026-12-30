"""A JSON text changed in place (json_edit.py)."""

import copy
import difflib
import json
import random

import pytest

from tests.conftest import EXAMPLES
from yamlboard.json_edit import rewrite

TEXT = (EXAMPLES / "dashboards" / "overview.json").read_text("utf-8")


def changed(edit):
    """The lines taken out and put in by ``edit``."""
    doc = json.loads(TEXT)
    edit(doc)
    out = rewrite(TEXT, doc)
    assert json.loads(out) == doc
    return [line for line in difflib.ndiff(TEXT.splitlines(), out.splitlines()) if line[0] in "+-"]


def test_nothing_changed():
    assert rewrite(TEXT, json.loads(TEXT)) == TEXT


@pytest.mark.parametrize(("edit", "lines"), [
    (lambda d: d.update(name="New"), 2), (lambda d: d["grid"].update(columns=3), 2), (lambda d: d["cells"].pop(1), 1),
    (lambda d: d["cells"].insert(0, {"report": "x"}), 1), (lambda d: d["cells"][1]["view"].update(chart="pie"), 2),
    (lambda d: d["cells"].insert(0, d["cells"].pop(1)), 2), (lambda d: d["cells"][1].update(width=2), 2),
    (lambda d: d.pop("description"), 1), (lambda d: d.update(settings={"period": "last_month"}), 5)])
def test_only_the_lines_that_change(edit, lines):
    assert len(changed(edit)) == lines


def test_types_are_kept_apart():
    assert rewrite('{"a": 1, "b": [1]}', {"a": True, "b": [1.0]}) == '{"a": true, "b": [1.0]}'


@pytest.mark.parametrize("text", ['{}', '{"a": {}, "b": []}', '{"a":1,"a":2}', '\n{ "a" : [ 1 ,2 ] , "é":"\\u00e9\\"" }\r\n', '{\n\t"a": [\n\t\t1\n\t]\n}'])
def test_any_text_loads_as_what_was_asked(text):
    for doc in ({}, {"a": 3}, {"a": [1, 2, 3], "é": "é"}, {"b": {"c": [{}]}, "a": {}}):
        assert json.loads(rewrite(text, doc)) == doc


def test_any_change_loads_as_what_was_asked():
    rng = random.Random(7)

    def shaken(v):
        if isinstance(v, dict):
            v = {k: shaken(x) for k, x in v.items() if rng.random() > .1}
            return v | ({f"n{rng.randrange(9)}": rng.choice([1, "x", [1], {"a": None}])} if rng.random() < .2 else {})
        if isinstance(v, list):
            v = [shaken(x) for x in v if rng.random() > .15]
            rng.shuffle(v)
            return v + ([rng.choice([{"report": "z"}, 2, "y"])] if rng.random() < .3 else [])
        return v if rng.random() > .1 else rng.choice([None, True, 1.5, "ü"])

    text, doc = TEXT, json.loads(TEXT)
    for _ in range(400):
        doc = shaken(copy.deepcopy(doc)) or json.loads(TEXT)
        text = rewrite(text, doc)
        assert json.loads(text) == doc
