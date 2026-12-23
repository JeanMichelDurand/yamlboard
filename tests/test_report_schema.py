import json
from pathlib import Path

import jsonschema
import pytest
import yaml

from yamlboard import report_schema
from yamlboard.cli import main
from yamlboard.schema import parse_report

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED = ROOT / "docs" / "schema" / "report.json"
REPORTS = sorted(
    f for pattern in ("*.yml", "*.yaml") for f in (ROOT / "examples").rglob(pattern)
    if isinstance(d := yaml.safe_load(f.read_text(encoding="utf-8")), dict) and "sql" in d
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
