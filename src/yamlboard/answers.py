"""What ``validate``, ``check`` and ``test`` answer with ``--format json``: each problem with its file, its line, the key it
is about and what that key takes, for a program or an AI assistant that corrects the file.

The document is a contract: ``SCHEMA`` describes it, published as ``docs/schema/answer.json`` (written by ``python -m
yamlboard.answers FILE``). A new key may come within a ``VERSION``; one that changes or goes away takes the next.

It holds no value of the data and no secret. A database's own words are kept only where they are about the statement
(``engine._without_data``), and a message about a value the file writes, a filter's or a colour's, does not quote it.

The line is that of the YAML node the key leads to, found again in the text of the file; when the key is not there (it is
missing, or an older key stands for it), that of the closest mapping or list that holds it.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import AliasChoices

from yamlboard import report_schema, schema, strict, yaml_text
from yamlboard.engine import redact
from yamlboard.said import Said, hushed

VERSION = 1
SCHEMA_URL = "https://jeanmicheldurand.github.io/yamlboard/docs/schema/answer.json"
# The keys that hold values of the data, or lead to them.
_VALUES = {"filters", "values", "colors", "share", "accepted_values", "sees", "reader", "default", "value", "alerts", "parameters"}
# The keys whose text, or list of texts, is a name and not a value.
_NAMES = {"id", "name", "field", "datasource", "start", "end", "param", "other", "rows", "columns", "by", "date", "notify", "report"}
_UNION = re.compile(r"\[.*\]$|^function-|^constrained-|^str-enum")  # what pydantic adds to a path for a choice of types


def _nullable(kind: str, description: str) -> dict[str, Any]:
    return {"type": [kind, "null"], "description": description}


SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": SCHEMA_URL,
    "title": "yamlboard answer",
    "description": "What `yamlboard validate`, `check` and `test` print with `--format json`.",
    "type": "object",
    "required": ["version", "command", "ok", "problems", "passed"],
    "properties": {
        "version": {"const": VERSION, "description": "Changes when a key changes or goes away; a new key may come without it"},
        "command": {"enum": ["validate", "check", "test"]},
        "ok": {"type": "boolean", "description": "No problem of level `error`: the command exits 0"},
        "problems": {"type": "array", "description": "The errors, then the warnings", "items": {
            "type": "object",
            "required": ["level", "file", "line", "key", "report", "message", "allowed"],
            "properties": {
                "level": {"enum": ["error", "warning"]},
                "file": _nullable("string", "The file to correct, its path as the command was given the folder"),
                "line": {"type": ["integer", "null"], "minimum": 1, "description":
                         "The line of `key`, or of the closest key that is in the file"},
                "key": _nullable("string", "The path of the key from the top of the file, list positions from 0: "
                                           "`result_columns.2.type`"),
                "report": _nullable("string", "The `id` of the report the file holds"),
                "message": {"type": "string", "description": "What is wrong, in English; its words may change"},
                "allowed": {"type": ["array", "null"], "items": {"type": "string"}, "description":
                            "What may stand there: the names, the keys or the words. null: not a choice among a few"},
            }}},
        "passed": {"type": "array", "description": "What was found right: a report, a file or a data test", "items": {
            "type": "object",
            "required": ["file", "report", "key", "test"],
            "properties": {
                "file": _nullable("string", "The file"),
                "report": _nullable("string", "The `id` of the report"),
                "key": _nullable("string", "The place of the data test in the file"),
                "test": _nullable("string", "The data test, as `yamlboard test` names it"),
            }}},
    },
}


def _older_names() -> dict[str, tuple[str, ...]]:
    """The other names each key of a report may be written with."""
    out: dict[str, tuple[str, ...]] = {}
    for model in (schema.Report, *report_schema._MODELS.values()):
        for name, info in model.model_fields.items():
            if isinstance(info.validation_alias, AliasChoices):
                names = tuple(dict.fromkeys([*map(str, info.validation_alias.choices), name]))
                out |= {n: tuple(dict.fromkeys([*out.get(n, ()), *names])) for n in names}
    return out | {"ranges": ("customParametersFormType",), "rules": ("customParametersValidators",)}


_OLDER = _older_names()


class Text:
    """The text of a file, to find a key's line in it."""

    def __init__(self, text: str | None):
        self.root: yaml.Node | None = None
        if text is not None:
            try:
                self.root = yaml.compose(text.replace("\t", " "), yaml.SafeLoader)  # a dashboard's JSON may be indented with tabs
            except yaml.YAMLError:
                pass

    @classmethod
    def of(cls, file: str) -> Text:
        try:
            return cls(Path(file).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            return cls(None)

    @property
    def report(self) -> str | None:
        """The ``id`` of the report the file holds."""
        if self.root is None or _child(self.root, "sql") is None or (found := _child(self.root, "id")) is None:
            return None
        return found[1].value if isinstance(found[1], yaml.ScalarNode) else None

    def names(self) -> set[str]:
        """The names the file gives and uses, which a message may quote."""
        out, todo, seen = set(), [self.root], set()
        while todo:
            node = todo.pop()
            if node is None or id(node) in seen:
                continue
            seen.add(id(node))
            if isinstance(node, yaml.SequenceNode):
                todo += node.value
            for k, v in node.value if isinstance(node, yaml.MappingNode) else ():
                if isinstance(k, yaml.ScalarNode):
                    if k.value == "colors":  # its keys are values
                        continue
                    if yaml_text.key(k.value) == k.value:  # else a value stands in it, for want of a space
                        out.add(k.value)
                    if k.value in _NAMES:
                        out |= {x.value for x in (v.value if isinstance(v, yaml.SequenceNode) else [v]) if isinstance(x, yaml.ScalarNode)}
                todo.append(v)
        return out

    def find(self, path: Sequence[Any]) -> tuple[int | None, list[str]]:
        """The line of ``path``, and the path as the file writes it."""
        if self.root is None:
            return None, [str(k) for k in path if not _UNION.search(str(k))]
        node, line, out = self.root, self.root.start_mark.line + 1, []
        path = self._as_written(path)
        for i, step in enumerate(path):
            tag = i and path[i - 1] == "paging" and (kind := _child(node, "type")) and kind[1].value == step
            found = None if tag else _child(node, step)
            if found is None:
                if tag or _UNION.search(str(step)):
                    continue
                return line, out + [str(k) for k in path[i:] if not _UNION.search(str(k))]
            place, node, name = found[0], found[1], found[2]
            line = place.start_mark.line + 1
            out.append(name)
        return line, out

    def _as_written(self, path: Sequence[Any]) -> Sequence[Any]:
        """``path`` in a file of the older format, whose view is two sections and whose ranges are among other forms."""
        def there(key: str) -> bool:
            return _child(self.root, key, older=False) is not None

        if path and path[0] == "view" and not there("view"):
            if path[1:2] == ("chart",) and there("options"):
                return ("options", "chart", "type")
            if there("slice"):
                return ("slice", *path[1:])
        if path and path[0] == "ranges" and not there("ranges"):
            return path[:1]
        return path


def _child(node: yaml.Node | None, step: Any, older: bool = True) -> tuple[yaml.Node, yaml.Node, str] | None:
    """What stands at ``step`` of ``node``: the node whose line is its own, its value, and its name in the file."""
    if isinstance(node, yaml.SequenceNode):
        inside = isinstance(step, int) and 0 <= step < len(node.value)
        return (node.value[step], node.value[step], str(step)) if inside else None
    if not isinstance(node, yaml.MappingNode):
        return None
    for name in dict.fromkeys([str(step), *(_OLDER.get(str(step), ()) if older else ())]):
        for k, v in reversed(node.value):  # of a key written twice, the last one counts
            if isinstance(k, yaml.ScalarNode) and k.value == name:
                return k, v, name
    for k, v in reversed(node.value):
        if k.tag == "tag:yaml.org,2002:merge":
            for one in v.value if isinstance(v, yaml.SequenceNode) else [v]:
                if (found := _child(one, step, older)) is not None:
                    return found
    return None


def _keys(path: Sequence[Any]) -> list[str] | None:
    """The keys of a report that may stand beside the last one of ``path``."""
    whole = report_schema.build()
    shapes = [whole]
    for step in path[:-1]:
        inside = []
        for s in (x for shape in shapes for x in strict._shapes(shape, whole["$defs"])):
            if isinstance(step, int):
                inside += [s["items"]] if "items" in s else []
            elif step in s.get("properties", {}):
                inside.append(s["properties"][step])
            elif isinstance(s.get("additionalProperties"), dict):
                inside.append(s["additionalProperties"])
        shapes = inside or shapes  # none: pydantic's name of a choice
    found = {k: v for shape in shapes for s in strict._shapes(shape, whole["$defs"]) for k, v in s.get("properties", {}).items()}
    return [k for k, v in found.items() if not (isinstance(v, dict) and v.get("doNotSuggest"))] or None


def _quiet(said: Said, text: Text, file: str | None) -> str:
    """The sentence without a value it quotes: one of a file that holds settings, or of a key that holds values."""
    message = said.bare
    held = "link" not in said.path and any(k in _VALUES for k in said.path)  # a link's `filters` holds names
    if held:
        message = re.sub(r": .* is after .*", ": the first value is after the last one", message, flags=re.DOTALL)
        message = re.sub(r"(?<![\w'\"])-?\d[\w.:+-]*(?= is not )", "…", message)
    settings = file is not None and text.report is None and not said.path and said.line is None and not file.endswith(".json")
    return hushed(message, text.names()) if held or settings else message


def _problem(level: str, file: str | None, said: Said, text: Text) -> dict[str, Any]:
    line, key = said.line, None
    if said.path:
        found, names = text.find(said.path)
        line = line or found
        if "colors" in names:
            names = names[:names.index("colors") + 1]  # what follows is a value
        key = yaml_text.where(names)
    message, report = _quiet(said, text, file), text.report
    for prefix in (f"{file}: ", f"report {report!r}: "):
        message = message.removeprefix(prefix)
    if line is None and file and file.endswith(".json") and (at := re.search(r"\bline (\d+) column \d+", message)):
        line = int(at[1])
    allowed = said.allowed
    if allowed is None and message == "Extra inputs are not permitted":
        message, allowed = f"unknown key {yaml_text.key(said.path[-1])}", _keys(said.path if report is not None else ("sources", *said.path))
    return {"level": level, "file": file and Path(file).as_posix(), "line": line, "key": key, "report": report,
            "message": redact(message), "allowed": None if allowed is None else [*allowed]}


def document(command: str, errors: Iterable[tuple[str | None, str]], warnings: Iterable[tuple[str | None, str]],
             passed: Iterable[Mapping[str, str | None]], texts: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The answer. ``texts``: the text of a file that is not on the disk as it was checked."""
    known = {file: Text(text) for file, text in (texts or {}).items()}
    problems = []
    for level, items in (("error", errors), ("warning", warnings)):
        for file, message in items:
            text = known.setdefault(file, Text.of(file)) if file else Text(None)
            said = message if isinstance(message, Said) else Said(message)
            problems += [_problem(level, file, one, text) for one in said.parts or (said,)]
    return {"version": VERSION, "command": command, "ok": not any(p["level"] == "error" for p in problems), "problems": problems,
            "passed": [{**p, "file": Path(p["file"]).as_posix() if p["file"] else None} for p in passed]}


def dumps(document: Mapping[str, Any]) -> str:
    """In ASCII, which any console can print."""
    return json.dumps(document, indent=2)


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(SCHEMA, indent=2) + "\n", encoding="utf-8")
