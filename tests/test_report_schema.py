import json
import os
import re
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from yamlboard import report_schema
from yamlboard.cli import main
from yamlboard.schema import ChoicesDef, ExploreDef, Report, ReportError, parse_report

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED = ROOT / "docs" / "schema" / "report.json"
REPORTS = sorted(
    f for pattern in ("*.yml", "*.yaml") for f in (ROOT / "examples").rglob(pattern)
    for d in yaml.safe_load_all(f.read_text(encoding="utf-8"))      # examples/kubernetes: several documents in a file
    if isinstance(d, dict) and "sql" in d
)


def test_the_published_schema_is_the_models():
    assert PUBLISHED.read_text(encoding="utf-8") == report_schema.dumps(), \
        "run: yamlboard schema -o docs/schema/report.json"


def test_the_schema_is_a_valid_json_schema():
    jsonschema.Draft202012Validator.check_schema(report_schema.build())


def test_the_loader_keys_are_not_offered():
    props = report_schema.build()["properties"]
    assert not {"folder", "path", "filename"} & set(props)
    assert {"id", "title", "sql", "result_columns"} <= set(props)


@pytest.mark.parametrize("file", REPORTS, ids=lambda f: str(f.relative_to(ROOT)))
def test_every_example_report_passes_the_schema(file):
    validator = jsonschema.Draft202012Validator(report_schema.build())
    errors = [f"{list(e.path)}: {e.message}" for e in validator.iter_errors(yaml.safe_load(file.read_text("utf-8")))]
    assert not errors


@pytest.mark.parametrize("doc, where", [
    ({"id": "a", "title": "A", "sql": "select 1", "result_columns": [{"name": "x", "type": "date-time"}]}, "type"),
    ({"id": "a", "title": "A", "sql": "select 1"}, "valid under any"),
    ({"id": "a", "sql": "select 1", "result_columns": []}, "title"),
    ({"id": "a", "title": "A", "sql": "select 1", "result_columns": [{"name": "x", "measures": ["total"]}]}, "measures"),
])
def test_a_wrong_file_is_refused(doc, where):
    errors = list(jsonschema.Draft202012Validator(report_schema.build()).iter_errors(doc))
    assert errors and where in " ".join(str(e.path) + e.message for e in errors)


def test_the_command_prints_the_schema(capsys):
    assert main(["schema"]) == 0
    assert json.loads(capsys.readouterr().out)["$id"] == report_schema.SCHEMA_URL


def test_the_command_prints_utf8_whatever_the_console(tmp_path):
    """A redirect on Windows takes the locale's encoding, cp1252."""
    code = "from yamlboard import report_schema as r; r.dumps = lambda: 'é→\\n'; from yamlboard.cli import main; main(['schema'])"
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
                         capture_output=True, check=True).stdout
    assert out == "é→\n".encode()


def test_an_older_pydantic_writes_the_same_refs():
    old = {"a": {"allOf": [{"$ref": "#/$defs/A"}], "default": 1}, "b": [{"allOf": [{"x": 1}, {"y": 2}]}]}
    assert report_schema._plain_refs(old) == {"a": {"$ref": "#/$defs/A", "default": 1}, "b": old["b"]}


def test_the_command_writes_a_file(tmp_path):
    out = tmp_path / "s.json"
    assert main(["schema", "-o", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == report_schema.dumps()


@pytest.mark.parametrize("cache", ["10m", "90s", "2h", "1d", "off", "OFF", 600, 0, False, None])
def test_a_cache_duration_the_model_reads_passes_the_schema(cache):
    doc = {"id": "a", "title": "A", "sql": "select 1 as x", "cache": cache, "result_columns": [{"name": "x"}]}
    assert not list(jsonschema.Draft202012Validator(report_schema.build()).iter_errors(doc))
    parse_report(yaml.safe_dump(doc), "r")  # the model reads it too


@pytest.mark.parametrize("cache", ["soon", "10 minutes", "-5", True, 1.5])
def test_a_cache_the_model_refuses_fails_the_schema(cache):
    doc = {"id": "a", "title": "A", "sql": "select 1 as x", "cache": cache, "result_columns": [{"name": "x"}]}
    assert list(jsonschema.Draft202012Validator(report_schema.build()).iter_errors(doc))


# --- the schema and the loader agree -----------------------------------------------------------------------------

VALUES = [None, True, False, 0, 1, 2, 7, -1, 1.5, 86401, "", "x", "a", "yes", "Off", "TRUE", "1", "2", "7", "auto", "all",
          "All", "date", "Date", "int", "count", "Average", "distinctCount", " dateTime ", "HEURES", "Stacked_Column", "pie", "line", "Column", "stacked_bar", " points ", "zero", "Zero",
          "primary", "Secondary", "percent", "max", "day_between", "mois", "LR", "lr", "red", "#abc", " #A1B2C3 ",
          "#abcd", "10m", "1440m", "1441m", "24h", "25h", "1d", "2d", "86400", "86401", "1.5", "1e3", "ninechars",
          "https://t/{z}/{x}/{y}", "https://t/{z}/{x}", "ftp://t/{z}/{x}/{y}", [], ["a"], [1], [None], ["count"],
          ["Mois"], [["a"]], [{}], [{"field": "a"}], [{"uniqueName": "a"}], [{"field": None, "uniqueName": "a"}],
          [{"field": 1}], [{"name": "a"}], [{"mapping": "a"}], [{"mapping": 1}], [{"paramsId": "a", "optionalParamsId": "a"}],
          [{"type": "DATE_RANGE"}], [{"type": "OTHER"}], [{"paramsId": "a", "type": "max", "value": 1}], {}, {"a": "#abc"},
          {"a": "red"}, {"a": "month"}, {"a": None}, {"primary": {}}, {"Secondary": {"units": None}}, {"left": {}},
          {"rows": ["a"]}, {"rows": None}, {"rows": 1}, {"rows": [1]}, {"measures": [{"uniqueName": "*"}]}, {"chart": None},
          {"chart": "pie"}, {"chart": {"type": "Pie"}}, {"chart": {"type": "x"}}, {"chart": {"type": None}},
          {"a": []}, {"a": ["x", 1]}, {"a": [None]}, {"min": 1}, {"min": None}, {"max": "3"}, {"min": -1}, " ",
          {"lat": "a", "lon": "a"}, {"source": "a", "target": "a"}]

BASE = {"id": "r", "title": "R", "sql": "select 1 as a", "result_columns": [{"name": "a"}]}


def _asking(request):
    return {**BASE, "sources": {"a": {"datasource": "d", "request": request}}}


# Where a definition sits in a report, as a function of the node under test, and that node when nothing is wrong.
PLACES = {
    "Report": (lambda n: n, BASE),
    "SourceDef": (lambda n: {**BASE, "sources": {"a": n}}, {"datasource": "d", "sql": "select 1"}),
    "VersionDef": (lambda n: {**BASE, "version": n}, {"sql": "select 1 as v"}),
    "Request": (lambda n: _asking(n), {}),
    "Column": (lambda n: _asking({"fields": {"a": n}}), {"path": "a"}),
    "OffsetPaging": (lambda n: _asking({"paging": n}), {"type": "offset"}),
    "PagePaging": (lambda n: _asking({"paging": n}), {"type": "page"}),
    "NextLinkPaging": (lambda n: _asking({"paging": n}), {"type": "next_link", "path": "a"}),
    "LinkHeaderPaging": (lambda n: _asking({"paging": n}), {"type": "link_header"}),
    "CursorPaging": (lambda n: _asking({"paging": n}), {"type": "cursor", "cursor": "a"}),
    "FieldDef": (lambda n: {**BASE, "result_columns": [n]}, {"name": "a"}),
    "LinkDef": (lambda n: {**BASE, "result_columns": [{"name": "a", "link": n}]}, {"report": "b", "filters": {"x": "a"}}),
    "ExploreDef": (lambda n: {**BASE, "explore": n}, {"time": "a", "key": "a", "longest": "7d"}),
    "Parameter": (lambda n: {**BASE, "parameters": [n]}, {"name": "a"}),
    "ChoicesDef": (lambda n: {**BASE, "result_columns": [{"name": "a", "filterable": True, "choices": n}]}, {}),
    "ParamRange": (lambda n: {**BASE, "ranges": [n]}, {"start": "a", "end": "a"}),
    "ParamRule": (lambda n: {**BASE, "rules": [n]}, {"param": "a", "rule": "max", "value": 1}),
    "View": (lambda n: {**BASE, "view": n}, {}),
    "MeasureDef": (lambda n: {**BASE, "view": {"measures": [n]}}, {}),
    "ViewFilter": (lambda n: {**BASE, "view": {"filters": [n]}}, {"field": "a"}),
    "AxisDef": (lambda n: {**BASE, "view": {"axes": {"primary": n}}}, {}),
    "ShareDef": (lambda n: {**BASE, "result_columns": ["a"], "view": {"columns": ["a"], "share": n}}, {"values": ["x"]}),
    "KpiDef": (lambda n: {**BASE, "view": {"kpi": n}}, {}),
    "MapDef": (lambda n: {**BASE, "map": n}, {"lat": "a", "lon": "a"}),
    "DataTest": (lambda n: {**BASE, "tests": [n]}, {"not_null": ["a"]}),
    "AsReader": (lambda n: {**BASE, "tests": [{"row_count": {"max": 0}, "reader": n}]}, {"email": "a@example.com"}),
    "RowCount": (lambda n: {**BASE, "tests": [{"row_count": n}]}, {"min": 1}),
    "GraphDef": (lambda n: {**BASE, "graph": n}, {"source": "a", "target": "a"}),
    "GanttDef": (lambda n: {**BASE, "gantt": n}, {"start": "a", "end": "a", "label": "a"}),
    "AggregationDef": (lambda n: {**BASE, "result_columns": [{"name": "a", "type": "number"}], "aggregations": {"f": n}},
                       {"function": "f", "fields": ["a"]}),
    "Translation": (lambda n: {**BASE, "translations": {"fr": n}}, {}),
    "FieldTexts": (lambda n: {**BASE, "translations": {"fr": {"fields": {"a": n}}}}, {}),
    "LinkTexts": (lambda n: {**BASE, "translations": {"fr": {"view": {"share": n}}}}, {}),
    "ParameterTexts": (lambda n: {**BASE, "translations": {"fr": {"parameters": {"a": n}}}}, {}),
    "AggregationTexts": (lambda n: {**BASE, "translations": {"fr": {"aggregations": {"a": n}}}}, {}),
    "ViewTexts": (lambda n: {**BASE, "translations": {"fr": {"view": n}}}, {}),
    "Alert": (lambda n: {**BASE, "alerts": [n]}, {"name": "a", "when": {"above": 1}, "notify": ["a"]}),
    "Condition": (lambda n: {**BASE, "alerts": [{"name": "a", "when": n, "notify": ["a"]}]}, {"above": 1}),
    "Change": (lambda n: {**BASE, "alerts": [{"name": "a", "when": {"change": n}, "notify": ["a"]}]}, {"above": 1}),
}
SCHEMA = report_schema.build()
OBJECTS = {"Report": SCHEMA, **{k: v for k, v in SCHEMA["$defs"].items() if "properties" in v}}


COMPARES = re.compile(r"grains need a|need a numeric field|the axis's min|a log scale's bounds|is above max"
                      r"|takes only one condition|outside: |choices\S*: (?:only with a|'.*' is not|say which|the field is not|a parameter's list)"
                      r"|`size` is needed with|`hidden_rows` needs|`into: body` needs|paging: two values of the same"
                      r"|go with `graphql`|optional: |paging sets|needs `method: POST`|`influx_sql`|influx_sql: |is not in the query"
                      r"|`flux`|flux: |Flux has no empty value"
                      r"|goes with `cypher`|does not go with `(cypher|aql)`|`cypher`|params: |aql: |database: ")


def _loader_refuses(doc) -> list[str]:
    """The loader's errors on a value, without those of a validator that compares keys (``COMPARES``, and the
    report's own ``_consistent``), which the schema leaves to ``yamlboard validate``."""
    try:
        Report.model_validate(doc)
    except ValidationError as e:
        return [f"{err['loc']}: {err['msg']}" for err in e.errors() if not COMPARES.search(err["msg"])
                and (err["loc"] or err["type"] != "value_error" or "expected a mapping" in err["msg"]
                     or "is not an aggregation (" in err["msg"])]
    return []


def _tolerated(key, value) -> bool:
    """What the loader reads and the schema flags on purpose: an odd way to write nothing or a number, and a right
    that is a list or a mapping, which the loader turns into a text no reader holds. Or a `choices` from before 1.18, when the key
    was ignored: still read, and said by `validate`."""
    if key == "run":  # the same
        return value not in ("on_open", "on_request")
    if key == "multiple":  # the same
        return value is not True
    if key == "explore":  # the same, before 1.19
        return not isinstance(value, dict) or not set(value) & set(ExploreDef.model_fields)
    if key == "choices":
        return not isinstance(value, dict) or not set(value) & set(ChoicesDef.model_fields)
    if key in ("rights", "right"):
        return isinstance(value, list) and bool(value) and isinstance(value[0], list | dict)
    empty = value is not None and not (value.strip() if isinstance(value, str) else value)
    nothing = {"grains", "availableGroupingDateType", "measures", "axes", "axis", "units", "empty", "slice", "options",
               "customParametersFormType", "customParametersValidators"}
    return key in nothing and empty or key in ("min", "max", "decimals") and isinstance(value, bool)


@pytest.mark.parametrize(("params", "influx", "others"), [
    ({"a__b": ":a"}, False, True), ({"1a": ":a"}, False, True), ({"a": [1]}, False, True), ({"a": ":a"}, True, True)])
def test_the_values_of_a_query(params, influx, others):
    """InfluxDB's names and values are narrower than Neo4j's and ArangoDB's: an editor says so."""
    for key, reads in (("influx_sql", influx), ("flux", influx), ("cypher", others), ("aql", others)):
        doc = {"id": "a", "title": "A", "sql": "select * from s", "result_columns": [{"name": "a"}],
               "sources": {"s": {"datasource": "d", "request": {key: "x", "params": params}}}}
        assert jsonschema.Draft202012Validator(SCHEMA).is_valid(doc) == reads, key


def test_every_definition_has_a_place():
    assert set(PLACES) == set(OBJECTS)


@pytest.mark.parametrize("name", PLACES)
def test_the_schema_and_the_loader_agree_on_every_key(name):
    """Each key of each definition, older names included, given every value: both read it, or both refuse it."""
    place, node = PLACES[name]
    check = jsonschema.Draft202012Validator(SCHEMA)
    model_keys = {"op"}  # an unknown operator is found when the filter is checked against its field
    wrong = []
    for key, prop in OBJECTS[name]["properties"].items():
        older = prop.get("description", "").removeprefix("The older name of `").rstrip("`")
        rest = {k: v for k, v in node.items() if k != older} if prop.get("doNotSuggest") else node
        if name == "DataTest" and key != "name":  # one kind per test
            rest = {}
        if name in ("FieldDef", "Parameter") and key == "local_time":  # as `grains`, a key of some types: the loader says so
            rest = {**rest, "type": "timestamp"}
        if name == "FieldDef" and key == "currency":
            rest = {**rest, "type": "number"}
        for value in VALUES:
            doc = place({**rest, key: value})
            schema_errors, loader_errors = [e.message for e in check.iter_errors(doc)], _loader_refuses(doc)
            if bool(schema_errors) != bool(loader_errors) and not _tolerated(key, value) and key not in model_keys:
                wrong.append(f"{key}: {value!r}: schema {schema_errors or 'passes'}, loader {loader_errors or 'passes'}")
    for key in node if name != "VersionDef" else ():  # a required key left out; a `version` without `sql` is no version, as before 1.18
        doc = place({k: v for k, v in node.items() if k != key})
        assert list(check.iter_errors(doc)) and _loader_refuses(doc), key
    assert not wrong, "\n".join(wrong)


NEWER = {"customParametersFormType": ("ranges", []), "customParametersValidators": ("rules", []), "slice": ("view", {}),
         "options": ("view", {})}


@pytest.mark.parametrize("name", PLACES)
def test_an_older_key_beside_its_newer_one_is_not_read(name):
    """A file half moved to the newer keys: the loader ignores what is left of the older ones."""
    place, node = PLACES[name]
    for key, prop in OBJECTS[name]["properties"].items():
        if prop.get("doNotSuggest"):
            newer = prop["description"].removeprefix("The older name of `").rstrip("`")
            newer, value = NEWER.get(key) or (newer, OBJECTS[name]["properties"][newer].get("default"))
            doc = place({newer: value, **node, key: [["not", "a", "value"]]})
            assert not _loader_refuses(doc), key
            assert not [e.message for e in jsonschema.Draft202012Validator(SCHEMA).iter_errors(doc)], key


FILTERED = {**BASE, "result_columns": [{"name": "a", "filterable": True}]}


@pytest.mark.parametrize(("op", "values", "reads"), [
    ("in", ["x"], True), ("in", "x", True), ("not_contains", "x", True), ("is_null", None, True), ("equals", "x", False),
    ("IN", "x", False)])
def test_a_filters_operator(op, values, reads):
    doc = {**FILTERED, "view": {"filters": [{"field": "a", "op": op, "values": values}]}}
    assert jsonschema.Draft202012Validator(SCHEMA).is_valid(doc) == reads
    if reads:
        Report.model_validate(doc)
    else:
        with pytest.raises(ValidationError, match="unknown filter operator"):
            Report.model_validate(doc)


def test_a_rule_on_no_parameter_fails_its_file_only():
    """It raised a KeyError, which stopped every report of the folder."""
    doc = {**BASE, "rules": [{"param": "", "rule": "max", "value": 1}]}
    with pytest.raises(ReportError, match="unknown parameter ''"):
        parse_report(yaml.safe_dump(doc), "r")


def test_the_legacy_report_passes_both():
    text = (Path(__file__).parent / "fixtures" / "legacy_report.yml").read_text(encoding="utf-8")
    assert not list(jsonschema.Draft202012Validator(SCHEMA).iter_errors(yaml.safe_load(text)))
    parse_report(text)


def test_an_editor_is_offered_no_older_name():
    for name, node in OBJECTS.items():
        offered = {k for k, p in node["properties"].items() if not p.get("doNotSuggest")}
        for rule in node.get("allOf", ()):  # the language server offers what a `then` names, too
            offered |= {k for k, p in rule.get("then", {}).get("properties", {}).items() if not p.get("doNotSuggest")}
        assert not offered & {"mapping", "filtrage", "paramsId", "uniqueName", "slice", "options", "right", "fields",
                              "actif"} - ({"fields"} if name in ("Request", "AggregationDef", "Translation") else set()), name
