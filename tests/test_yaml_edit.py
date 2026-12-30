"""Editing a YAML text in place (yaml_edit.py): what is not changed stays as written."""

import copy
import difflib
import random
from pathlib import Path

import pytest
import yaml

from yamlboard import yaml_edit

ROOT = Path(__file__).parent.parent
TEXT = """\
# The team's tickets
id: tickets   # never change it
title: "Tickets"

owner: ana   # a key yamlboard does not read
sql: |
  select day, cat  # not a YAML comment
  from t
result_columns:
  # when it was opened
  - name: day
    type: date        # UTC
    grains: [day, month]
  - {name: cat, label: 'Category', filterable: true}   # five of them

  - name: hours
    type: integer
# what it opens on
view:
  rows: [day]   # one only
  grains: {day: month}
"""


def changed(edit, text=TEXT):
    """The lines taken out and put in by ``edit`` on the loaded text, and the comments lost."""
    doc = yaml.safe_load(text)
    edit(doc)
    out = yaml_edit.rewrite(text, doc)
    assert yaml_edit.same(yaml.safe_load(out), doc)
    diff = [d for d in difflib.ndiff(text.splitlines(), out.splitlines()) if d[0] in "+-"]
    return diff, yaml_edit.lost_comments(text, out)


def test_only_the_lines_changed_are_touched():
    assert yaml_edit.rewrite(TEXT, yaml.safe_load(TEXT)) == TEXT
    assert changed(lambda d: d.update(title="All: tickets")) == (['- title: "Tickets"', "+ title: 'All: tickets'"], [])
    assert changed(lambda d: d["result_columns"][0].update(type="timestamp")) == (
        ["-     type: date        # UTC", "+     type: timestamp        # UTC"], [])
    assert changed(lambda d: d["result_columns"][0].update(label="Day")) == (["+     label: Day"], [])
    assert changed(lambda d: d["result_columns"][0].pop("type")) == (["-     type: date        # UTC"], ["# UTC"])
    assert changed(lambda d: d["view"].update(rows=["cat"]))[1] == []
    assert changed(lambda d: d["view"]["grains"].update(day="year")) == (
        ["-   grains: {day: month}", "+   grains: {day: year}"], [])
    diff, lost = changed(lambda d: (d["result_columns"][1].pop("filterable"), d["result_columns"][1].update(type="string")))
    assert diff == ["-   - {name: cat, label: 'Category', filterable: true}   # five of them",
                    "+   - {name: cat, label: 'Category', type: string}   # five of them"] and not lost


def test_items_come_and_go():
    assert changed(lambda d: d["result_columns"].pop(2))[0] == ["-   - name: hours", "-     type: integer"]
    assert changed(lambda d: d["result_columns"].pop(1)) == (
        ["-   - {name: cat, label: 'Category', filterable: true}   # five of them"], ["# five of them"])
    diff, lost = changed(lambda d: d["result_columns"].append({"name": "who", "filterable": True}))
    assert diff == ["+   - name: who", "+     filterable: true"] and not lost
    diff, lost = changed(lambda d: d["result_columns"][2].update(name="minutes"))
    assert diff == ["-   - name: hours", "+   - name: minutes"] and not lost
    assert changed(lambda d: d["result_columns"].reverse())[1]  # written again: its comments are told


def test_sections_and_texts():
    assert changed(lambda d: d.update(sql="select 1 as day,\n\t2 as cat\n")) [1] == []
    assert changed(lambda d: d.update(parameters=[{"name": "p", "type": "date"}]))[0] == [
        "+ parameters:", "+ - name: p", "+   type: date"]
    assert changed(lambda d: d.pop("view"))[1] == ["# one only"]
    assert changed(lambda d: d.update(title="é", description="two\nlines"))[1] == []
    assert yaml_edit.rewrite("a:\nb: 1", {"a": "x", "b": 1, "c": [1]}) == "a: x\nb: 1\nc: [1]\n"
    assert yaml_edit.rewrite("a: {}\n", {"a": {"b": True}}) .count("\n") == 2
    assert yaml_edit.rewrite("", {"a": 1}) == "a: 1\n"


def test_an_anchor_is_followed_or_refused():
    text = "a: &x {n: 1}  # shared\nb: *x\nc: 2\n"
    assert yaml_edit.rewrite(text, {"a": {"n": 1}, "b": {"n": 1}, "c": 3}).startswith("a: &x {n: 1}  # shared\nb: *x")
    out = yaml_edit.rewrite(text, {"a": {"n": 1}, "b": {"n": 5}, "c": 2})   # b alone, not the shared mapping
    assert yaml.safe_load(out) == {"a": {"n": 1}, "b": {"n": 5}, "c": 2}
    with pytest.raises(yaml_edit.CannotEdit):
        yaml_edit.rewrite(text, {"a": {"n": 5}, "b": {"n": 1}, "c": 2})


def test_comments_are_the_yaml_s():
    assert yaml_edit.comments(TEXT) == [
        "# The team's tickets", "# never change it", "# a key yamlboard does not read", "# when it was opened", "# UTC",
        "# five of them", "# what it opens on", "# one only"]
    assert yaml_edit.comments('a: "#fff" # c\nb: x#y\n') == ["# c"]


# Not a CI workflow, nor Kubernetes' own file, which holds several documents.
FILES = sorted(p for p in (ROOT / "examples").rglob("*.y*ml") if "workflows" not in p.parts and p.name != "board.yaml")


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT / "examples")))
def test_random_edits_of_the_examples(path):
    """The text loads as asked whatever is changed; ``rewrite`` checks it, or refuses."""
    text = path.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    if not isinstance(doc, dict):
        pytest.skip("not a mapping")
    rnd = random.Random(7)
    values = [True, 3, 1.5, None, "plain", "a: b # c", "two\nlines\n", " led\n\n  by\n", "- x", [], ["a", 1], {"k": [1]}, {}]
    for _ in range(25):
        new = copy.deepcopy(doc)
        for _ in range(rnd.randint(1, 3)):
            node = new
            while True:
                keys = list(node) if isinstance(node, dict) else list(range(len(node)))
                inner = [k for k in keys if isinstance(node[k], dict | list) and node[k]]
                if not inner or rnd.random() < 0.3:
                    break
                node = node[rnd.choice(inner)]
            if isinstance(node, dict):
                key = rnd.choice([*node, "added"])
                if key in node and rnd.random() < 0.3:
                    del node[key]
                else:
                    node[key] = copy.deepcopy(rnd.choice(values))
            elif rnd.random() < 0.5:
                node.pop(rnd.randrange(len(node)))
            else:
                node.append(copy.deepcopy(rnd.choice(values)))
        try:
            out = yaml_edit.rewrite(text, new)
        except yaml_edit.CannotEdit:
            assert any(isinstance(t, yaml.AnchorToken) for t in yaml.scan(text))   # one block for two places: by hand only
            continue
        assert yaml_edit.same(yaml.safe_load(out) or {}, new)
