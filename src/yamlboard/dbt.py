"""Draft reports from a dbt project's ``manifest.json``: one per model that has a table and documented columns.

The manifest is read as a file, so neither dbt nor the database is needed. A report selects the model's
documented columns from its relation; the model's own SQL stays in the dbt project. A column's type is its
``data_type`` (a string without one: the manifest says no more), and its permissions follow the type
(``discover.draft_field``), so review them before publishing.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from yamlboard import discover
from yamlboard.dialects import DIALECTS, Dialect
from yamlboard.schema import FieldType

# A manifest's ``metadata.adapter_type`` where it differs from the dialect's own name.
_ADAPTERS = {"postgres": "postgresql", "redshift": "postgresql", "spark": "databricks", "sqlserver": "mssql",
             "synapse": "mssql", "fabric": "mssql", "clickhouse": "clickhousedb"}

# A ``data_type`` by its first word, its size left out (``varchar(20)``, ``timestamp with time zone``).
_TYPES = {
    FieldType.INTEGER: ("int", "integer", "bigint", "smallint", "tinyint", "mediumint", "hugeint", "ubigint",
                        "uinteger", "usmallint", "utinyint", "int2", "int4", "int8", "int16", "int32", "int64",
                        "byteint", "long", "short", "serial", "bigserial"),
    FieldType.NUMBER: ("number", "numeric", "decimal", "bignumeric", "float", "float4", "float8", "float64",
                       "double", "real", "money", "smallmoney"),
    FieldType.BOOLEAN: ("bool", "boolean", "bit"),
    FieldType.DATE: ("date",),
    FieldType.TIMESTAMP: ("timestamp", "timestamptz", "timestamp_ntz", "timestamp_ltz", "timestamp_tz", "datetime",
                          "datetime2", "datetimeoffset", "smalldatetime"),
}
_BY_WORD = {word: ftype for ftype, words in _TYPES.items() for word in words}
_COMPLEX = re.compile(r"\[|<|^\s*(array|struct|map|record|variant|object|json|jsonb|super)\b", re.IGNORECASE)
# Top-level files the reports folder reads as settings, not reports (``schema.load_reports``).
_RESERVED = {"datasources", "access", "channels"}


class ManifestError(ValueError):
    """A file that is not a dbt manifest, or a selection it cannot answer."""


@dataclass
class Draft:
    """``reports``: the report definitions by id. ``skipped``: why a model has none. ``untyped``: by report id,
    the columns drafted as strings for want of a ``data_type``."""

    reports: dict[str, dict[str, Any]] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    untyped: dict[str, list[str]] = field(default_factory=dict)


def load(path: str | Path) -> dict[str, Any]:
    try:
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ManifestError(f"{path}: cannot be read as JSON: {e}") from e
    if not isinstance(manifest, dict) or not isinstance(manifest.get("nodes"), dict):
        raise ManifestError(f"{path}: not a dbt manifest.json (no `nodes`); dbt writes it in target/")
    return manifest


def field_type(data_type: str | None) -> FieldType:
    text = (data_type or "").strip().lower()
    if _COMPLEX.search(text):
        return FieldType.STRING
    word = re.match(r"[a-z0-9_]*", text).group()
    ftype = _BY_WORD.get(word, FieldType.STRING)
    # Snowflake's integers are NUMBER(38,0).
    if ftype is FieldType.NUMBER and re.fullmatch(r"(number|numeric|decimal)\s*\(\s*\d+\s*(,\s*0\s*)?\)", text):
        return FieldType.INTEGER
    return ftype


def draft(manifest: Mapping[str, Any], datasource: str = "default", select: Iterable[str] = ()) -> Draft:
    """Draft a report per model. ``select``: only these models, by name or unique id."""
    models = {key: node for key, node in manifest["nodes"].items() if node.get("resource_type") == "model"}
    # Counted over every model, not the selection: a model's file name does not depend on ``--select``.
    names = Counter(discover._slug(m["name"]) for m in models.values())
    wanted = set(select)
    if wanted:
        unknown = wanted - set(models) - {m["name"] for m in models.values()}
        if unknown:
            raise ManifestError(f"no such model: {', '.join(sorted(unknown))}")
        models = {k: m for k, m in models.items() if k in wanted or m["name"] in wanted}
    adapter = (manifest.get("metadata") or {}).get("adapter_type") or ""
    dialect = DIALECTS.get(_ADAPTERS.get(adapter, adapter), Dialect())

    out = Draft()
    for key, model in sorted(models.items()):
        relation = model.get("relation_name")  # quoted by dbt as the database wants it
        columns = _columns(model)
        if not relation:
            out.skipped[key] = "no table of its own (ephemeral)"
            continue
        if not columns:
            out.skipped[key] = "no documented column"
            continue
        name = model["name"]
        # Two packages' models, or two versions of one, share a name: the unique id tells them apart.
        report_id = discover._slug(name if names[discover._slug(name)] == 1 else key.removeprefix("model."))
        if report_id in _RESERVED:
            report_id += "-report"
        description = (model.get("description") or "").strip()
        fields = []
        for column, info in columns:
            data_type = info.get("data_type")
            drafted = discover.draft_field(column, field_type(data_type))
            if _COMPLEX.search(data_type or ""):  # an array or a struct: shown, not filtered, grouped or counted
                drafted = {k: drafted[k] for k in ("name", "type", "label")} | {"measures": []}
            fields.append(drafted)
        selected = ",\n".join(f"  {dialect.quote(c) if info.get('quote') else dialect.ref(c)}" for c, info in columns)
        report: dict[str, Any] = {
            "id": report_id,
            "title": discover._label(name),
            "description": " ".join(description.split("\n\n")[0].split()),
            "datasource": datasource,
            "sql": f"SELECT\n{selected}\nFROM {relation}\n",
            "result_columns": fields,
        }
        if readme := _readme(description, columns):
            report["readme"] = readme
        out.reports[report_id] = discover.with_opening(report)
        if untyped := [c for c, info in columns if not info.get("data_type")]:
            out.untyped[report_id] = untyped
    return out


def _columns(model: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """The documented columns a SELECT can name: not a struct's member (``address.city``, which the struct's own
    column carries), nor a name with a ``:``, which the report's SQL would read as a parameter."""
    out: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for key, info in (model.get("columns") or {}).items():
        name = info.get("name") or key
        if ":" not in name and ("." not in name or info.get("quote")):
            out.setdefault(name.lower(), (name, info))
    return list(out.values())


def _readme(description: str, columns: list[tuple[str, Mapping[str, Any]]]) -> str:
    """*About this report*: the model's description and its columns'. A report's fields have none of their own."""
    parts = [f"<p>{html.escape(p.strip())}</p>" for p in description.split("\n\n") if p.strip()]
    described = [(name, info["description"].strip()) for name, info in columns
                 if (info.get("description") or "").strip()]
    if described:
        items = "\n".join(f"<li><b>{html.escape(n)}</b>: {html.escape(d)}</li>" for n, d in described)
        parts.append(f"<ul>\n{items}\n</ul>")
    return "\n".join(parts) + "\n" if parts else ""
