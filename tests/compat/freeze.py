"""Freeze what a released version accepts and offers, for ``tests/test_compatibility.py`` to hold later ones to.

``uv run python -m tests.compat.freeze``, run on the commit of a release, writes in ``tests/compat/``:

- ``<version>/``: the example files that are new or changed since the versions already there, and ``offers.json``, what
  that version makes of each of these reports: its parameters, what a reader may do with each field, and the columns of
  its default view, run on DuckDB where the report needs nothing else;
- ``contract.json``: every key of the files (its older names, types, default and limits) and every option of the
  commands. One file, the last release's: it holds what the ones before accepted.

An older version is frozen by its own code: put its ``src`` first in PYTHONPATH and name its ``examples`` folder. That is
how 1.0.0 to 1.9.0 were written.
"""

from __future__ import annotations

import argparse
import importlib
import json
import shutil
import sys
from datetime import date
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).parent
ROOTS = ("reports", "rls", "sources", "api", "project-activity", "timesheets", "work", "dbt-runs",
         "warehouse-costs", "usage", "dba/postgresql", "dba/oracle")  # each a reports folder of examples/
# The files' models. A version without one of them did not read that file.
MODELS = (("schema", "Report"), ("access", "Access"), ("rest", "ApiSource"), ("senders.mail", "Email"),
          ("senders.slack", "Slack"), ("senders.teams", "Teams"), ("theme", "Theme"), ("region", "Board"))
LIMITS = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength", "minItems", "maxItems",
          "pattern", "multipleOf")


def versions() -> list[str]:
    return sorted((p.name for p in HERE.iterdir() if (p / "offers.json").is_file()), key=lambda v: [*map(int, v.split("."))])


def overlay(version: str, to: Path) -> Path:
    """The examples of ``version`` in ``to``: each frozen version's files over those before it."""
    for v in versions():
        shutil.copytree(HERE / v, to, dirs_exist_ok=True, ignore=shutil.ignore_patterns("offers.json"))
        if v == version:
            break
    return to


# --- the keys of the files and the options of the commands ----------------------------------------------------------

# An older pydantic words the same rule otherwise: no type beside a constant, 0.0 for a limit written 0, and nothing of an
# enumeration that only names the keys of a mapping.

def _key_names(annotation: Any) -> dict[str, list[str]]:
    """The enumerations that name the keys of a mapping, in the annotation of a field."""
    from enum import Enum
    from typing import get_args, get_origin

    args = get_args(annotation)
    out = {args[0].__name__: sorted(str(e.value) for e in args[0])} if get_origin(annotation) is dict and isinstance(
        args[0], type) and issubclass(args[0], Enum) else {}
    for a in args:
        out |= _key_names(a)
    return out


def _types(node: dict[str, Any], at: str = "") -> set[str]:
    out = {f"{at}{node['type']}"} if "type" in node else set()
    if "$ref" in node:
        out.add(at + node["$ref"].rsplit("/", 1)[-1])
    if "const" in node:
        out.add(f"{at}={node['const']}")
        if isinstance(node["const"], str):
            out.add(f"{at}string")
    for sub in (*node.get("anyOf", ()), *node.get("oneOf", ()), *node.get("allOf", ())):
        out |= _types(sub, at)
    for inner in ("items", "additionalProperties"):
        if isinstance(node.get(inner), dict):
            out |= _types(node[inner], f"{at}{inner}:")
    return out


def _limits(node: Any) -> list[str]:
    if isinstance(node, list):
        return [x for n in node for x in _limits(n)]
    if not isinstance(node, dict):
        return []
    here = [f"{k}={int(v) if isinstance(v := node[k], float) and v.is_integer() else v}" for k in LIMITS if k in node]
    return sorted(here + [x for k in ("anyOf", "oneOf", "allOf", "items", "additionalProperties") for x in _limits(node.get(k))])


def older_names() -> dict[str, dict[str, Any]]:
    """What a report may also be written with: ``keys``, the other names of each key, by model; and the other spellings
    of a value, by kind of value."""
    from enum import Enum

    from pydantic import AliasChoices

    from yamlboard import schema

    out: dict[str, dict[str, Any]] = {"keys": {}}
    for name, thing in vars(schema).items():
        if isinstance(thing, type) and hasattr(thing, "model_fields"):
            found = {k: sorted(map(str, f.validation_alias.choices)) for k, f in thing.model_fields.items()
                     if isinstance(f.validation_alias, AliasChoices)}
            out["keys"] |= {f"{name}.{k}": v for k, v in found.items()}
        elif name.endswith("_ALIASES") and isinstance(thing, dict):
            out[name] = {k: v.value if isinstance(v, Enum) else v for k, v in thing.items()}
    return out


def keys() -> dict[str, Any]:
    """``{model: {definition: {key: {types, default, required, limits}}}}``, a list of values for an enumeration."""
    out: dict[str, Any] = {}
    for module, name in MODELS:
        try:
            model = getattr(importlib.import_module(f"yamlboard.{module}"), name)
        except ModuleNotFoundError:
            continue
        schema = model.model_json_schema()
        out[name] = {k: v for f in model.model_fields.values() for k, v in _key_names(f.annotation).items()}
        for title, node in {name: schema, **schema.get("$defs", {})}.items():
            if "enum" in node:
                out[name][title] = sorted(map(str, node["enum"]))
                continue
            required = node.get("required", ())
            out[name][title] = {
                key: {"types": sorted(_types(v)), **({"required": True} if key in required else {"default": v.get("default")}),
                      **({"limits": found} if (found := _limits(v)) else {})}
                for key, v in node.get("properties", {}).items()}
    return out


def options() -> dict[str, Any]:
    """``{command: {option: {nargs, default, required, choices}}}``, from the parser ``cli.main`` builds."""
    from yamlboard import cli

    class Built(Exception):
        pass

    def stop(self, *_a, **_k):
        raise Built(self)

    real, argparse.ArgumentParser.parse_known_args = argparse.ArgumentParser.parse_known_args, stop
    try:
        cli.main(["validate", "x"])
    except Built as e:
        parser = e.args[0]
    finally:
        argparse.ArgumentParser.parse_known_args = real
    commands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices
    return {command: {name: {"nargs": a.nargs, "default": a.default,
                             "required": a.required and a.nargs != "*",  # Python 3.10 says so of a `*`, which may be empty
                             "choices": None if a.choices is None else list(a.choices)}
                      for a in p._actions if a.dest not in ("help", "gallery") for name in (a.option_strings or [a.dest])}
            for command, p in commands.items()}  # lite --gallery: its default depends on the folder it runs in


# --- the reports --------------------------------------------------------------------------------------------------------

def offer(report: Any, url: Any) -> dict[str, Any]:
    """What ``report`` asks a reader and lets them do, and the columns of its default view: run when it needs only an
    in-memory DuckDB, else null, as for a report on files that are not there (the usage pack's logs)."""
    from pandas.errors import DatabaseError
    from sqlalchemy.exc import DBAPIError

    from yamlboard import query as q
    from yamlboard.engine import dialect_of, engine_for, run

    out: dict[str, Any] = {
        "parameters": {p.name: [p.type.value, p.required] for p in report.parameters},
        "fields": {f.name: {"type": f.type.value, "visible": f.visible, "filterable": f.filterable,
                            "rows": f.groupable_rows, "columns": f.groupable_columns,
                            "grains": [g.value for g in f.grains], "measures": [a.value for a in f.measures]}
                   for f in report.fields},
        "view": None}
    sources = getattr(report, "sources", ())
    if all(u == "duckdb:///:memory:" for u in (url.values() if sources else [url])):
        given = {p.name: date.today().isoformat() for p in report.parameters if p.required and p.default is None}
        reader = getattr(report, "reader_values", ())
        values = q.coerce_parameters(report, given, *([{n: () for n in reader}] if reader else []))
        if sources:
            from yamlboard.sources import engine_at

            engine = engine_at(q.place(report, url, values))
        else:
            engine = engine_for(url)
        try:
            out["view"] = [str(c) for c in run(engine, q.default_view(report, dialect_of(engine), values)).columns]
        except (DBAPIError, DatabaseError) as e:  # by pandas' version
            if "No files found" not in str(e):
                raise
    return out


def workspace(root: Path) -> Any:
    from yamlboard.engine import Workspace

    return Workspace.open(root)


def _dump(value: Any, depth: int) -> str:
    """JSON with the first ``depth`` levels of mappings one key a line, and what is under them on that line."""
    if not depth or not isinstance(value, dict) or not value:
        return json.dumps(value)
    return "{\n" + ",\n".join(f"{json.dumps(k)}: {_dump(v, depth - 1)}" for k, v in value.items()) + "\n}"


def freeze(examples: Path) -> None:
    from yamlboard import __version__

    out = HERE / __version__
    if out.exists():
        raise SystemExit(f"{out} exists: a frozen version is not written again")
    before: dict[Path, bytes] = {}
    for v in versions():
        before.update({p.relative_to(HERE / v): p.read_bytes() for p in (HERE / v).rglob("*") if p.is_file()})
    new = []
    for root in ROOTS:
        for path in sorted((examples / root).rglob("*")):
            name = path.relative_to(examples)
            if path.is_file() and path.suffix in (".yml", ".json", ".sql") and before.get(name) != path.read_bytes():
                (out / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, out / name)
                new.append(name)
    ids = {(next(r for r in ROOTS if name.is_relative_to(r)), (yaml.safe_load((examples / name).read_text(encoding="utf-8")) or {}).get("id"))
           for name in new if name.suffix == ".yml"}
    offers = {}
    for root in ROOTS if new else ():
        if not (examples / root).is_dir():
            continue
        ws = workspace(examples / root)
        if ws.errors:
            raise SystemExit(f"{root}: {ws.errors}")
        for report in ws.reports.values():
            if (root, report.id) in ids:
                offers[f"{root}/{report.id}"] = offer(report, ws.url(report))
    if new:
        (out / "offers.json").write_text(_dump(offers, 3) + "\n", encoding="utf-8")
    (HERE / "contract.json").write_text(f'{{"version": "{__version__}",\n"keys": {_dump(keys(), 3)},\n'
                                        f'"older_names": {_dump(older_names(), 2)},\n'
                                        f'"options": {_dump(options(), 2)}}}\n', encoding="utf-8")
    print(f"{__version__}: {len(new)} files, {len(offers)} reports")


if __name__ == "__main__":
    freeze(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[1] / "examples")
