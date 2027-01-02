"""The JSON Schema of a report YAML file, for editors (completion, hover text, errors as you type).

Built from the ``Report`` model, then widened and narrowed to what its validators read, so that the schema and
``yamlboard validate`` agree on each key's value: ``tests/test_report_schema.py`` runs the same values through both,
key by key, and compares the copy published at ``docs/schema/report.json``. Left to ``validate``: what compares two
keys (a measure on a text field, a name that is not a field). The older keys load, and are checked, but an editor
does not offer them; unknown keys pass, as ``validate`` ignores them. ``doNotSuggest`` and ``patternErrorMessage`` are the
YAML Language Server's own keywords, which other validators ignore.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

from pydantic import AliasChoices

from yamlboard import rest, schema, times
from yamlboard.i18n import LANGUAGES
from yamlboard.query import OPS

SCHEMA_URL = "https://jeanmicheldurand.github.io/yamlboard/docs/schema/report.json"
_INTERNAL = ("folder", "path", "filename", "first_day", "time_zone")  # set by the loader, never written in a file

# The enums whose files may also write an alias or another case: ``schema._normalise`` lower-cases and maps them.
_ALIASES = {
    "FieldType": schema._TYPE_ALIASES,
    "Grain": schema._GRAIN_ALIASES,
    "Aggregation": schema._AGG_ALIASES,
    "ChartType": schema._CHART_ALIASES,
    "Rule": schema._RULE_ALIASES,
    "MapMode": {},
    "AxisSide": {},
    "Empty": {},
    "Units": {},
}
_MODELS = {m.__name__: m for m in (schema.FieldDef, schema.Parameter, schema.ParamRange, schema.ParamRule,
                                   schema.MeasureDef)}  # those with an older name for a key
# The keys whose validator reads an empty value (``grains:`` and nothing after it) as the default.
_EMPTY_IS_DEFAULT = {"FieldDef": ("grains", "measures", "colors"), "MeasureDef": ("axis",), "AxisDef": ("units",),
                     "View": ("grains", "empty", "axes"), "SourceDef": ("types",)}


def _any_case(word: str) -> str:
    """A pattern for ``word`` in any case: JSON Schema's have no flag for it."""
    return "".join(f"[{c.upper()}{c}]" if c.isalpha() else c for c in word)


# What pydantic reads as a boolean. An editor reads YAML 1.2, where ``yes`` and ``off`` are texts; PyYAML reads 1.1,
# where they are booleans.
_BOOLEAN = {"type": ["boolean", "string", "integer"], "minimum": 0, "maximum": 1, "pattern":
            f"^({'|'.join(map(_any_case, ('true', 'false', 'yes', 'no', 'on', 'off', 't', 'f', 'y', 'n', '1', '0')))})$",
            "patternErrorMessage": "Write true or false"}
_NUMBER = r"^\s*[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?\s*$"
_COLOR = r"^\s*#([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})\s*$"
_COLOR_ERROR = 'Write a colour as "#rrggbb" or "#rgb", in quotes'
# ``cache_seconds``: a duration of ``MAX_CACHE``, a day, at most.
_CACHE = (r"^\s*(0*([0-7]?\d{1,4}|8[0-5]\d{3}|86[0-3]\d\d|86400)\s*s?|0*(\d{1,3}|1[0-3]\d\d|14[0-3]\d|1440)\s*m"
          r"|0*(1?\d|2[0-4])\s*h|0*[01]\s*d|" + "|".join(map(_any_case, ("off", "false", "no"))) + r")\s*$")


def _words(values: list[str], aliases: Iterable[str] = ()) -> list[dict[str, Any]]:
    """What ``schema._normalise`` reads as one of ``values``: the values, which an editor offers, then any case of
    them and of their aliases, spaces around."""
    words = sorted({*values, *aliases}, key=lambda w: (-len(w), w))
    return [{"enum": list(values)}, {"type": "string", "pattern": rf"^\s*({'|'.join(map(_any_case, words))})\s*$"}]


def _widen_enums(defs: dict[str, Any]) -> None:
    for name, aliases in _ALIASES.items():
        _retype(defs[name], anyOf=_words(defs[name]["enum"], aliases))


def _retype(node: dict[str, Any], **keys: Any) -> None:
    """``node`` with ``keys`` for its type, its description and default kept."""
    kept = {k: v for k, v in node.items() if k in ("default", "description", "title")}
    node.clear()
    node.update({**keys, **kept})


def _custom_aggregations(out: dict[str, Any]) -> None:
    """``aggregations``, and where a measure names one. A report that declares none has the standard names only, so an
    editor still marks a misspelt one; one that does is left to ``validate``."""
    defs, props = out["$defs"], out["properties"]
    standard = [a.value for a in schema.Aggregation]
    props["aggregations"]["propertyNames"] = {"pattern": f"^{schema._AGGREGATION_NAME.pattern}$",
                                              "not": {"enum": [*standard, *schema._AGG_ALIASES]}}
    entry = defs["AggregationDef"]["properties"]
    entry["function"] |= {"pattern": f"^{schema._FUNCTION.pattern}$", "patternErrorMessage": "Write name or schema.name"}
    _retype(entry["returns"], anyOf=_words(["number", "integer"], [
        k for k, v in schema._TYPE_ALIASES.items() if v in ("number", "integer")]))
    defs["AggregationDef"]["anyOf"] = [
        {"properties": {k: {"minItems": 1}}, "required": [k]} for k in ("fields", "types")]
    any_name = {"type": "string", "pattern": r"^\s*[A-Za-z][A-Za-z0-9_]{0,29}\s*$"}
    either = {"anyOf": [{"$ref": "#/$defs/Aggregation"}, any_name]}
    defs["FieldDef"]["properties"]["measures"]["items"] = either
    _retype(defs["MeasureDef"]["properties"]["aggregation"], **either)
    only = {"$ref": "#/$defs/Aggregation"}
    fields = {"items": {"properties": {"measures": {"items": only}}}}
    measure = {"properties": {"aggregation": only}}
    out.setdefault("allOf", []).append({
        "if": {"not": {"required": ["aggregations"]}},
        "then": {"properties": {
            "result_columns": fields, "fields": {**fields, "doNotSuggest": True},
            "view": {"properties": {"measures": {"items": measure}}},
            "slice": {"properties": {"measures": {"items": measure}}, "doNotSuggest": True},
            "alerts": {"items": {"properties": {"measure": measure}}}}}})


def _booleans(node: dict[str, Any]) -> None:
    for prop in node["properties"].values():
        if prop.get("type") == "boolean":
            _retype(prop, **_BOOLEAN)


def _or_null(prop: dict[str, Any]) -> None:
    _retype(prop, anyOf=[{k: v for k, v in prop.items() if k not in ("default", "description", "title")},
                         {"type": "null"}])


def _older(node: dict[str, Any], old: str, values: dict[str, Any], newer: Iterable[str], description: str) -> None:
    """``old``, a key an editor does not offer. Its ``values`` are checked only when no key of ``newer`` is there:
    the loader reads the first one present and ignores the others."""
    node["properties"][old] = {"description": description, "doNotSuggest": True}
    node.setdefault("allOf", []).append({"if": {"not": {"anyOf": [{"required": [k]} for k in newer]}},
                                         "then": {"properties": {old: {**values, "doNotSuggest": True}}}})


def _values(prop: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in prop.items() if k not in ("default", "description", "title")}


def _older_names(node: dict[str, Any], model: type[schema._Model]) -> None:
    """Every other name the model reads a key by, and ``required`` satisfied by any of them."""
    for field, info in model.model_fields.items():
        if not isinstance(info.validation_alias, AliasChoices):
            continue
        key, *others = dict.fromkeys([*info.validation_alias.choices, field])
        newer = [key, "groupable"] if key.startswith("groupable_") else [key]  # the shortcut sets the newer name
        for other in others:
            _older(node, other, _values(node["properties"][key]), tuple(newer), f"The older name of `{key}`")
            newer.append(other)
        if key in node.get("required", ()):
            node["required"] = [k for k in node["required"] if k != key]
            node.setdefault("allOf", []).append({"anyOf": [{"required": [k]} for k in (key, *others)]})


def _older_sections(out: dict[str, Any]) -> None:
    """The older sections ``Report._from_legacy`` maps to ``ranges``, ``rules`` and ``view``."""
    props, view = out["properties"], out["$defs"]["View"]["properties"]
    kind = {"properties": {"type": {"type": "string", "pattern": f"^{_any_case('date_range')}$"}}, "required": ["type"]}
    _older(out, "customParametersFormType", {"type": ["array", "null"], "items": {
        "if": {"anyOf": [{"not": {"type": "object"}}, kind]}, "then": {"$ref": "#/$defs/ParamRange"}}},
        ["ranges"], "The older name of `ranges`")
    _older(out, "customParametersValidators", {**_values(props["rules"]), "type": ["array", "null"]},
           ["rules"], "The older name of `rules`")
    _older(out, "slice", {"type": ["object", "null"], "properties": {
        k: {"anyOf": [_values(view[k]), {"type": "null"}]} for k in ("rows", "columns", "measures")}},
        ["view"], "The older place of the view's rows, columns and measures")
    chart = {"anyOf": [{"$ref": "#/$defs/ChartType"}, {"type": "null"}]}
    _older(out, "options", {"type": ["object", "null"], "properties": {
        "chart": {"type": ["object", "null"], "properties": {"type": chart}}}},
        ["view"], "The older place of the view's chart, as `chart.type`")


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


def _api_requests(defs: dict[str, Any]) -> None:
    """``sources.NAME.request``: what its validators read, and either it or ``sql``."""
    defs["SourceDef"]["oneOf"] = [{"properties": {k: {"type": t}}, "required": [k]}
                                  for k, t in (("sql", "string"), ("request", "object"))]
    request, one = defs["Request"]["properties"], ["string", "number", "boolean"]
    request["path"] |= {"pattern": r"^(/([^?#\\\s]|\\:)*)?$",
                        "patternErrorMessage": "Write a path that starts with /; what follows a ? goes in `query`"}
    request["query"]["additionalProperties"] = {"type": [*one, "array"], "items": {"type": one}}
    request["variables"]["additionalProperties"] = True  # left out by pydantic 2.6, as the type of a `const`
    request["params"]["additionalProperties"] = True
    defs["Request"] |= {  # InfluxDB takes less than Neo4j and ArangoDB do
        "if": {"anyOf": [{"properties": {k: {"type": "string"}}, "required": [k]} for k in ("influx_sql", "flux")]},
        "then": {"properties": {"params": {"additionalProperties": {"type": [*one, "null"]},
                                           "propertyNames": {"pattern": "^(?!.*__)[A-Za-z_][A-Za-z0-9_]*$"}}}}}
    request["dates"]["additionalProperties"] = {"type": "string", "pattern": f"^{rest.RELATIVE}$",
                                                "patternErrorMessage": "Write today, today-180d or today-180d 00:00"}
    path = {"type": "string", "minLength": 1}
    _retype(request["fields"], anyOf=[
        {"type": "array", "items": path, "minItems": 1, "uniqueItems": True},
        {"type": "object", "minProperties": 1, "additionalProperties": {"anyOf": [path, {"$ref": "#/$defs/Column"}]}},
        {"type": "null"}])
    for paging in ("Offset", "Page", "NextLink", "LinkHeader", "Cursor"):
        kind = defs[f"{paging}Paging"]["properties"]["type"]
        _retype(kind, type="string", const=kind.get("const") or kind["enum"][0])


def _as_reader(node: dict[str, Any]) -> None:
    """``tests[].reader``: an account, or its ``values``."""
    props = node["properties"]
    for key, pattern, error in (("email", schema.READER_EMAIL, "Write an email address"),
                                ("domain", schema.READER_DOMAIN, "Write a domain, such as example.com")):
        _retype(props[key], type=["string", "null"], pattern=f"^{pattern}$", patternErrorMessage=error)
    account = {"anyOf": [*({"properties": {k: {"type": "string"}}, "required": [k]} for k in ("email", "domain")),
                         *({"properties": {k: {"type": "array", "minItems": 1}}, "required": [k]}
                           for k in ("groups", "roles"))]}
    node["oneOf"] = [account, {"properties": {"values": {"type": "object", "minProperties": 1}}, "required": ["values"]}]


def build() -> dict[str, Any]:
    """The schema as a dict: the ``Report`` model's, made to agree with its validators."""
    out = _plain_refs(schema.Report.model_json_schema(mode="validation", by_alias=True))
    for key in _INTERNAL:
        out["properties"].pop(key, None)
    defs, props = out["$defs"], out["properties"]
    _widen_enums(defs)
    for node in (out, *(d for d in defs.values() if "properties" in d)):
        _booleans(node)

    field, view, axis = (defs[n]["properties"] for n in ("FieldDef", "View", "AxisDef"))
    _retype(field["grains"], anyOf=[*_words(["all"]), {"type": "array", "items": {"$ref": "#/$defs/Grain"}}])
    field["groupable"] = {**_BOOLEAN, "description": "Shortcut: sets both `groupable_rows` and `groupable_columns`"}
    field["colors"]["additionalProperties"] = {"type": "string", "pattern": _COLOR, "patternErrorMessage": _COLOR_ERROR}
    _retype(defs["MeasureDef"]["properties"]["chart"],
            anyOf=[*_words([c.value for c in schema.SERIES_CHARTS]), {"type": "null"}])
    for key in ("min", "max"):
        _retype(axis[key], type=["number", "string", "null"], pattern=_NUMBER,
                 patternErrorMessage="Write a number")
    _retype(axis["decimals"], type=["integer", "string", "null"], minimum=0, maximum=schema.MAX_DECIMALS,
            pattern=rf"^\s*[0-{schema.MAX_DECIMALS}]\s*$")
    name = {"type": "object", "anyOf": [{"properties": {"field": {"type": "string"}}, "required": ["field"]},
                                        {"properties": {"uniqueName": {"type": "string"}, "field": False},
                                         "required": ["uniqueName"]}]}
    for key in ("rows", "columns"):
        view[key]["items"] = {"anyOf": [{"type": "string"}, name]}
    _retype(view["color"], type=["string", "null"], pattern=_COLOR, patternErrorMessage=_COLOR_ERROR)
    view["axes"]["propertyNames"] = {"$ref": "#/$defs/AxisSide"}  # the keys' enum, which pydantic 2.6 leaves out
    condition = defs["ViewFilter"]["properties"]
    condition["op"]["enum"] = list(OPS)
    _retype(condition["values"])  # a list, or one value alone
    defs["MapDef"]["properties"]["tiles"]["pattern"] = (
        r"^https?://(?=[\s\S]*\{z\})(?=[\s\S]*\{x\})(?=[\s\S]*\{y\})")
    defs["MapDef"]["properties"]["tiles"]["patternErrorMessage"] = "Write an http(s) URL with {z}, {x} and {y}"
    _retype(defs["GraphDef"]["properties"]["direction"], enum=["LR", "TB"])
    _retype(defs["GraphDef"]["properties"]["wrap"],
            anyOf=[{"type": "integer", "minimum": 2}, {"const": "auto"}, {"type": "null"}])
    props["rights"]["items"] = {"type": ["string", "number", "boolean", "null"]}  # each is read as text
    _retype(props["cache"], anyOf=[{"type": "string", "pattern": _CACHE,
                                    "patternErrorMessage": "Write a duration of a day at most (90s, 10m, 2h) or off"},
                                   {"type": "integer", "minimum": 0, "maximum": schema.MAX_CACHE}, {"const": False},
                                   {"type": "null"}])
    _retype(props["version"], anyOf=[{"$ref": "#/$defs/VersionDef"}, {"not": {"type": "object", "required": ["sql"]}}])  # what is not one has never meant anything
    _retype(defs["SourceDef"]["properties"]["version"], anyOf=[
        {"$ref": "#/$defs/VersionDef"}, {"type": "string", "pattern": r"^\s*(" + "|".join(map(_any_case, ("off", "false", "no"))) + r")\s*$"},
        {"const": False}, {"type": "null"}])
    _retype(defs["VersionDef"]["properties"]["sql"], type="string", pattern=r"\S")
    explored = defs["ExploreDef"]["properties"]
    span = {"type": "string", "pattern": r"^\s*0*[1-9]\d{0,8}\s*[mhd]\s*$", "patternErrorMessage": "Write the length of a period (15m, 24h, 7d)"}
    _retype(explored["longest"], **span)
    _retype(explored["longest_for"], type="object", additionalProperties=span)
    _retype(explored["opens_on"], enum=list(times.PERIODS))
    _retype(explored["timeout"], anyOf=[
        {"type": "string", "pattern": _CACHE, "not": {"pattern": r"^\s*(0+\s*[a-z]?|[oO]\S*|[fF]\S*|[nN]\S*)\s*$"},
         "patternErrorMessage": "Write a duration from a second to a day (10s, 1m)"}, {"type": "integer", "minimum": 1, "maximum": schema.MAX_CACHE}])
    _retype(defs["VersionDef"]["properties"]["every"], anyOf=[
        {"type": "string", "pattern": _CACHE, "not": {"pattern": r"^\s*(0+\s*[a-z]?|[oO]\S*|[fF]\S*|[nN]\S*)\s*$"},
         "patternErrorMessage": "Write a duration from a second to a day (10s, 5m, 1h)"},
        {"type": "integer", "minimum": 1, "maximum": schema.MAX_CACHE}, {"type": "null"}])
    _or_null(props["sources"])
    props["sources"]["anyOf"][0]["propertyNames"] = {"pattern": f"^{schema._SOURCE_NAME.pattern}$"}
    props["sources"]["anyOf"].insert(1, {"const": schema.SHARED})
    _api_requests(defs)
    test, count = defs["DataTest"], defs["RowCount"]  # one kind per item, and it says something
    test["oneOf"] = [{"required": [k]} for k in schema.DATA_TEST_KINDS]
    for key in ("not_null", "unique"):
        test["properties"][key]["minItems"] = 1
    accepted = test["properties"]["accepted_values"]
    accepted["minProperties"] = 1
    accepted["additionalProperties"] |= {"minItems": 1, "items": {"not": {"type": "null"}}}
    sees = test["properties"]["sees"]
    sees["minProperties"] = 1
    sees["additionalProperties"] |= {"minItems": 1}
    _as_reader(defs["AsReader"])
    _retype(test["properties"]["row_count"], **{"$ref": "#/$defs/RowCount"})
    _retype(test["properties"]["expression"], type="string", pattern=r"\S")
    for key in ("min", "max"):
        _retype(count["properties"][key], type=["integer", "string", "null"], minimum=0, pattern=r"^\s*\d+\s*$")
    count["anyOf"] = [{"properties": {k: {"not": {"type": "null"}}}, "required": [k]} for k in ("min", "max")]
    alert = defs["Alert"]["properties"]
    alert["parameters"]["additionalProperties"] = True  # left out by pydantic 2.6
    for prop in defs["Change"]["properties"].values():
        prop["anyOf"][0]["minimum"] = 0  # 0.0 from pydantic 2.6
    _retype(alert["period"], anyOf=[{"type": "string", "enum": list(schema.ALERT_PERIODS)}, {"type": "null"}])
    _retype(alert["notify"], anyOf=[{"type": "string"},
                                    {"type": "array", "items": {"type": "string"}, "minItems": 1}])
    _retype(alert["remind"], anyOf=[{"type": "string", "pattern": schema._REMIND.pattern,
                                     "patternErrorMessage": "Write a duration (30m, 12h, 1d)"}, {"type": "null"}])
    given = [{"properties": {k: {"not": {"type": "null"}}}, "required": [k]}
             for k in ("above", "below", "outside", "change")]
    yes = {"anyOf": [{"const": True}, {"const": 1},
                     {"type": "string", "pattern": f"^({'|'.join(map(_any_case, ('true', 'yes', 'on', 't', 'y', '1')))})$"}]}
    defs["Condition"]["anyOf"] = [*given, {"properties": {"no_data": yes}, "required": ["no_data"]}]
    defs["Change"]["anyOf"] = [{"properties": {k: {"not": {"type": "null"}}}, "required": [k]}
                               for k in ("above", "below")]
    props["translations"]["propertyNames"] = {"enum": list(LANGUAGES)}
    _custom_aggregations(out)
    for model, keys in _EMPTY_IS_DEFAULT.items():
        for key in keys:
            _or_null(defs[model]["properties"][key])
    for model, cls in _MODELS.items():
        _older_names(defs[model], cls)
    _older_names(out, schema.Report)
    _older_sections(out)
    out = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": SCHEMA_URL, **out}
    out["title"] = "yamlboard report"
    out["description"] = "A report file of the yamlboard board: its SQL and what readers may do with the result."
    return _sorted(out)


def _sorted(node: Any) -> Any:
    """``node`` with each schema's own keywords in order, whichever pydantic wrote them; properties keep theirs."""
    if isinstance(node, list):
        return [_sorted(v) for v in node]
    if not isinstance(node, dict):
        return node
    return {k: {n: _sorted(p) for n, p in v.items()} if k in ("properties", "$defs") else v if k == "default"
            else _sorted(v) for k, v in sorted(node.items())}


def dumps() -> str:
    return json.dumps(build(), indent=2, ensure_ascii=False) + "\n"
