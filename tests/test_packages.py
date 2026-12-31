"""packaging/make_packages.py: the conda recipe and the winget manifests of a release, from its files."""

import hashlib
import importlib.util
import json
import re
from pathlib import Path

import jsonschema
import pytest
import yaml

from yamlboard import report_schema

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_packages", ROOT / "packaging" / "make_packages.py")
packages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packages)


@pytest.fixture
def release(tmp_path, monkeypatch):
    project = packages.winget.project()
    monkeypatch.setattr(packages.winget, "project", lambda: project | {"version": "9.8.7"})   # the release's tag is checked out
    files = tmp_path / "release"
    files.mkdir()
    (files / "yamlboard-9.8.7.tar.gz").write_bytes(b"not really an sdist")
    (files / "yamlboard-windows-x86_64.exe").write_bytes(b"MZ not really an executable")
    return files


def make(release, *more) -> Path:
    out = release.parent / "out"
    assert packages.main(["--version", "9.8.7", "--files", str(release), "--out", str(out), *more]) == 0
    return out


def test_the_recipe_and_the_manifests_have_the_release_s_version_and_sha256(release, capsys):
    out = make(release)
    text = (out / "conda" / "recipe.yaml").read_text("utf-8")
    recipe = yaml.safe_load(text)
    sdist, exe = (hashlib.sha256((release / n).read_bytes()).hexdigest() for n in ("yamlboard-9.8.7.tar.gz", "yamlboard-windows-x86_64.exe"))
    assert recipe["context"]["version"] == "9.8.7" and recipe["source"]["sha256"] == sdist
    assert not re.search(r"@[A-Z_0-9]+@", text)   # nothing left to fill in
    [installer] = (out / "winget").rglob("9.8.7/*.installer.yaml")
    assert yaml.safe_load(installer.read_text("utf-8"))["Installers"][0]["InstallerSha256"] == exe.upper()
    said = capsys.readouterr()
    assert sdist in said.out and exe in said.out


def test_the_recipe_has_the_dependencies_and_the_command_of_pyproject(release):
    recipe = yaml.safe_load((make(release, "--only", "conda") / "conda" / "recipe.yaml").read_text("utf-8"))
    run = recipe["requirements"]["run"]
    given = packages.dependencies()
    assert len(given) >= 11 and "duckdb>=1.5" in given
    assert len(run) == len(given) + 1 and "python-duckdb >=1.5" in run and not any(r.startswith("duckdb ") for r in run)
    pyproject = (ROOT / "pyproject.toml").read_text("utf-8")
    assert recipe["build"]["python"]["entry_points"] == [re.search(r'^yamlboard = "(.*)"$', pyproject, re.MULTILINE).expand(r"yamlboard = \1")]
    assert not (release.parent / "out" / "winget").exists()


@pytest.mark.parametrize("requirement", ["streamlit[auth]>=1", "tomli>=2; python_version < '3.11'"])
def test_a_dependency_that_conda_says_otherwise_stops_it(requirement):
    with pytest.raises(SystemExit, match="write by hand"):
        packages.conda_requirement(requirement)


def test_a_missing_file_and_a_wrong_version_say_so(release, capsys):
    (release / "yamlboard-9.8.7.tar.gz").unlink()
    with pytest.raises(SystemExit, match="is not there"):
        make(release)
    with pytest.raises(SystemExit):
        packages.main(["--version", "v9.8.7", "--files", str(release)])
    assert "write it as 1.16.0" in capsys.readouterr().err


def test_another_version_s_checkout_writes_nothing(release, monkeypatch):
    project = packages.winget.project()
    monkeypatch.setattr(packages.winget, "project", lambda: project | {"version": "9.8.6"})
    with pytest.raises(SystemExit, match="git checkout v9.8.7 first"):
        make(release)
    assert not (release.parent / "out").exists()


def test_the_schemastore_entry_names_our_schema_and_only_our_files():
    entry = json.loads((ROOT / "packaging" / "schemastore" / "catalog-entry.json").read_text("utf-8"))
    assert entry["url"] == report_schema.SCHEMA_URL == report_schema.build()["$id"]
    assert all(m.startswith("*.yamlboard.") for m in entry["fileMatch"])
    # What SchemaStore's own check refuses in a name or a description (its cli.js, 2026-12-30)
    for text in (entry["name"], entry["description"]):
        assert "schema" not in text.lower() and "\n" not in text and text[-1] not in ",. \t-"
    # the properties of an entry in their schema-catalog.json
    jsonschema.validate(entry, {"type": "object", "additionalProperties": False, "required": ["name", "url", "description"],
                                "properties": {k: {"type": "string"} for k in ("name", "url", "description")}
                                | {"fileMatch": {"type": "array", "uniqueItems": True}}})
