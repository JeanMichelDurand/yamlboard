"""The docs' reference pages, written from the schema: every key of a report file and of ``access.yml``, its type,
default and meaning, as the pydantic models declare them (``Field(description=...)``).

Pure: no Streamlit. ``python -m yamlboard.reference docs/reference/report-yaml.md`` rewrites the page;
``tests/test_reference.py`` fails when the page and the schema disagree, or a key has no description.
"""

from __future__ import annotations

import sys
import types
import typing
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import AliasChoices, BaseModel
from pydantic_core import PydanticUndefined

from yamlboard import access, query, schema

# The models, in the order of the page: a report, its parts, then access.yml. Title and anchor of each section.
MODELS: tuple[tuple[type[BaseModel], str, str], ...] = (
    (schema.Report, "Report", "report"),
    (schema.SourceDef, "sources.NAME", "sources"),
    (schema.Parameter, "parameters[]", "parameters"),
    (schema.ParamRange, "ranges[]", "ranges"),
    (schema.ParamRule, "rules[]", "rules"),
    (schema.DataTest, "tests[]", "tests"),
    (schema.RowCount, "tests[].row_count", "rowcount"),
    (schema.FieldDef, "result_columns[]", "result_columns"),
    (schema.Alert, "alerts[]", "alerts"),
    (schema.Condition, "alerts[].when", "alertswhen"),
    (schema.Change, "alerts[].when.change", "alertschange"),
    (schema.View, "view", "view"),
    (schema.MeasureDef, "view.measures[]", "viewmeasures"),
    (schema.ViewFilter, "view.filters[]", "viewfilters"),
    (schema.AxisDef, "view.axes.primary, view.axes.secondary", "viewaxes"),
    (schema.ShareDef, "view.share", "viewshare"),
    (schema.MapDef, "map", "map"),
    (schema.GraphDef, "graph", "graph"),
    (schema.GanttDef, "gantt", "gantt"),
    (access.Access, "access.yml", "accessyml"),
    (access.Who, "Who: allow and each right", "who"),
    (access.ReaderRule, "reader rules (reader.NAME[])", "reader-rules"),
)
# Set by the loader, never read from the file.
INTERNAL = {(schema.Report, "folder"), (schema.Report, "path"), (schema.Report, "filename")}

# The value lists, with their anchors (explicit, attr_list: a slug of `parameters[]` is not obvious).
ENUMS: tuple[tuple[type[Enum], str, str], ...] = (
    (schema.FieldType, "Types", "types"),
    (schema.Grain, "Grains", "grains"),
    (schema.Aggregation, "Aggregations", "aggregations"),
    (schema.ChartType, "Charts", "charts"),
    (schema.Rule, "Rules", "rule-values"),
    (schema.MapMode, "Map modes", "map-modes"),
    (schema.Empty, "Empty cells", "empty-cells"),
    (schema.AxisSide, "Axis sides", "axis-sides"),
    (schema.Units, "Units", "units"),
)
_ENUM_LINKS = {e: f"one of [{title.lower()}](#{anchor})" for e, title, anchor in ENUMS}
_MODEL_LINKS = {m: f"[{title}](#{anchor})" for m, title, anchor in MODELS}


def keys(model: type[BaseModel]) -> list[tuple[str, tuple[str, ...], Any]]:
    """Each key of a model the file can hold: its canonical name, the older names still read, its FieldInfo."""
    out = []
    for name, info in model.model_fields.items():
        if (model, name) in INTERNAL:
            continue
        alias = info.validation_alias
        if isinstance(alias, AliasChoices):
            names = tuple(c for c in alias.choices if isinstance(c, str))
        else:  # no alias, or one name (access.yml's `reader` is the field `reader_rules`)
            names = (alias if isinstance(alias, str) else name,)
        out.append((names[0], names[1:], info))
    return out


def _type(t: Any) -> str:
    if typing.get_origin(t) is typing.Annotated:  # a strict number
        t = typing.get_args(t)[0]
    origin, args = typing.get_origin(t), typing.get_args(t)
    if origin in (typing.Union, types.UnionType):
        return " or ".join(_type(a) for a in args if a is not type(None))
    if origin is tuple:
        return f"list of {_type(args[0])}"
    if origin is dict:
        return f"mapping of {_type(args[0])} to {_type(args[1])}"
    if t in _MODEL_LINKS:
        return _MODEL_LINKS[t]
    if t in _ENUM_LINKS:
        return _ENUM_LINKS[t]
    return {str: "text", bool: "boolean", int: "integer", float: "number", Any: "any"}.get(t, getattr(t, "__name__", str(t)))


def _default(info: Any) -> str:
    d = info.default
    if d is PydanticUndefined:
        return "required"
    if d is None or d in ((), {}, ""):
        return "none"
    if isinstance(d, bool):
        return f"`{str(d).lower()}`"
    if isinstance(d, Enum):
        return f"`{d.value}`"
    if isinstance(d, schema.MeasureDef) and d == schema.MeasureDef():
        return "the row count"
    if isinstance(d, BaseModel):
        return "its keys' defaults"
    if isinstance(d, tuple) and d == (schema.MeasureDef(),):
        return "the row count"
    return f"`{d}`"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _table(model: type[BaseModel]) -> list[str]:
    rows = ["| Key | Type | Default | Meaning |", "|---|---|---|---|"]
    for name, older, info in keys(model):
        meaning = info.description or ""
        if older:
            meaning += f" (also read as {', '.join(f'`{o}`' for o in older)})"
        rows.append(f"| `{name}` | {_cell(_type(info.annotation))} | {_default(info)} | {_cell(meaning)} |")
    return rows


def _doc(model: type[BaseModel]) -> str:
    """The first paragraph of the model's docstring, on one line."""
    text = (model.__doc__ or "").strip().split("\n\n")[0]
    return " ".join(line.strip() for line in text.splitlines())


def render() -> str:
    lines = [
        "---",
        'title: "Report YAML and access.yml reference"',
        ('description: "Every key of a yamlboard report file and of access.yml, with its type, default and meaning, '
         'generated from the schema."'),
        "---",
        "",
        ("<!-- Generated by `python -m yamlboard.reference docs/reference/report-yaml.md` from schema.py and access.py:"
         " edit the descriptions there, not here. tests/test_reference.py checks the two agree. -->"),
        "",
        "# Report YAML and access.yml reference",
        "",
        ("Every key a report file and `access.yml` can hold. Keys not listed are ignored in a report, and refused in "
         "its `sources` and `alerts` and in `access.yml`. The older French key names a report may use are listed with each key."),
        "",
    ]
    for model, title, anchor in MODELS:
        lines += [f"## {title} {{#{anchor}}}", ""]
        doc = _doc(model)
        if doc:
            lines += [doc.replace("``", "`"), ""]
        lines += [*_table(model), ""]
    lines += ["## Values", ""]
    for enum, title, anchor in ENUMS:
        lines += [f"### {title} {{#{anchor}}}", "", ", ".join(f"`{m.value}`" for m in enum), ""]
    lines += ["### Filter operators {#filter-operators}", "", ", ".join(f"`{op}`" for op in query.OPS), ""]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m yamlboard.reference PAGE.md", file=sys.stderr)
        return 2
    Path(argv[0]).write_text(render(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
