"""The JSON Schema of a report YAML file, for editors (completion, hover text, errors as you type).

Built from the ``Report`` model, so it cannot drift from what ``yamlboard validate`` reads: a test compares it with
the copy published at ``docs/schema/report.json`` and runs every example report through it. The schema describes the
canonical English keys; the legacy French keys still load and the schema does not flag them (unknown keys pass,
as ``validate`` ignores them).
"""

from __future__ import annotations

import json
from typing import Any

from yamlboard import schema

SCHEMA_URL = "https://jeanmicheldurand.github.io/yamlboard/docs/schema/report.json"
_INTERNAL = ("folder", "path", "filename")  # set by the loader, never written in a file

# The enums whose files may also write an alias or another case: ``schema._normalise`` lower-cases and maps them.
_ALIASES = {
    "FieldType": schema._TYPE_ALIASES,
    "Grain": schema._GRAIN_ALIASES,
    "Aggregation": schema._AGG_ALIASES,
    "ChartType": schema._CHART_ALIASES,
    "Rule": schema._RULE_ALIASES,
    "MapMode": (),
}


def _spellings(values: list[str]) -> list[str]:
    """Each value as written, capitalised and upper case: a YAML file may use any of them."""
    return sorted({s for v in values for s in (v, v.capitalize(), v.upper())})


def _widen_enums(defs: dict[str, Any]) -> None:
    for name, aliases in _ALIASES.items():
        node = defs[name]
        node["enum"] = _spellings([*node["enum"], *aliases])


def _either(node: dict[str, Any], key: str, legacy: str) -> None:
    """``key`` is required, or its legacy name."""
    node["required"] = [k for k in node["required"] if k != key]
    node["anyOf"] = [{"required": [key]}, {"required": [legacy]}]
    node["properties"][legacy] = {"type": "string", "description": f"The legacy name of `{key}`"}


def _plain_refs(node: Any) -> Any:
    """``node`` with each one-item ``allOf`` replaced by the item, in its place: how pydantic 2.6.0 writes
    a ``$ref`` with a description beside it. The published copy is the same whichever version builds it."""
    if isinstance(node, list):
        return [_plain_refs(v) for v in node]
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "allOf" and isinstance(value, list) and len(value) == 1:
            out.update(_plain_refs(value[0]))
        else:
            out[key] = _plain_refs(value)
    return out


def build() -> dict[str, Any]:
    """The schema as a dict: the ``Report`` model's, widened to what a file may write."""
    out = _plain_refs(schema.Report.model_json_schema(mode="validation", by_alias=True))
    for key in _INTERNAL:
        out["properties"].pop(key, None)
    defs = out["$defs"]
    _widen_enums(defs)
    axes = defs["View"]["properties"]["axes"]
    axes["propertyNames"] = {"$ref": "#/$defs/AxisSide"}  # the keys' enum, which pydantic 2.6 leaves out
    defs["View"]["properties"]["axes"] = dict(sorted(axes.items()))
    grains = defs["FieldDef"]["properties"]["grains"]
    grains["anyOf"] = [{"const": "all"}, {"const": "ALL"}, {k: grains.pop(k) for k in ("type", "items") if k in grains}]
    defs["FieldDef"]["properties"]["groupable"] = {
        "type": "boolean", "description": "Shortcut: sets both `groupable_rows` and `groupable_columns`"}
    _either(defs["FieldDef"], "name", "mapping")  # the legacy key still names the column
    out["required"] = [k for k in out["required"] if k != "result_columns"]
    out["anyOf"] = [{"required": ["result_columns"]}, {"required": ["fields"]}]  # `fields` is the older name
    out["properties"]["fields"] = {**out["properties"]["result_columns"], "title": "Fields",
                                   "description": "The older name of `result_columns`"}
    test = defs["DataTest"]  # one kind per item; not_null, unique and accepted_values may not be empty
    test["oneOf"] = [{"required": [k]} for k in schema.DATA_TEST_KINDS]
    for key in ("not_null", "unique"):
        test["properties"][key]["minItems"] = 1
    test["properties"]["accepted_values"]["minProperties"] = 1
    test["properties"]["accepted_values"]["additionalProperties"]["minItems"] = 1
    cache = out["properties"]["cache"]  # a duration text or a number of seconds: the model reads both (`cache_seconds`)
    cache["anyOf"] = [{"type": "string", "pattern": r"^\s*(\d+\s*[smhd]?|[Oo][Ff][Ff]|[Ff][Aa][Ll][Ss][Ee]|[Nn][Oo])\s*$"},
                      {"type": "integer", "minimum": 0}, {"const": False}, {"type": "null"}]
    out = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": SCHEMA_URL, **out}
    out["title"] = "yamlboard report"
    out["description"] = "A report file of the yamlboard board: its SQL and what readers may do with the result."
    return out


def dumps() -> str:
    return json.dumps(build(), indent=2, ensure_ascii=False) + "\n"
