"""The report editor's forms on a report's YAML (``report_editor`` draws them): what each one writes, and which of
them a mistake is shown in. The YAML is a mapping here, ``yaml_edit.rewrite`` writes it. No Streamlit.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from yamlboard import charts, discover, settings, yaml_text
from yamlboard import query as q
from yamlboard.charts import chart_name, measure_label
from yamlboard.i18n import mark, tr, trn
from yamlboard.names import ACCESS_FILES, BOARD_FILE, THEME_FILE
from yamlboard.schema import (
    CHANNELS_FILE,
    DATASOURCES_FILE,
    AggregationDef,
    FieldType,
    Report,
    ReportError,
    parse_report,
)
from yamlboard.snippets import Snippet

FIELDS, CHART, SETTINGS, SQL, YAML = TABS = (mark("Fields"), mark("Chart"), mark("Settings"), "SQL", "YAML")
TITLE = "title"  # not a tab: above them
# What reads the fields: left out to draw the other forms, or to test the SQL, while one of these is wrong.
_ON_FIELDS = ("view", "slice", "options", "map", "graph", "gantt", "tests", "alerts", "translations")
Doc = dict[str, Any]


def load(text: str) -> Doc | None:
    """The YAML's mapping; None: it is not one."""
    try:
        doc = yaml_text.load(text)
    except yaml.YAMLError:
        return None
    return doc if isinstance(doc, dict) else None


def key_of(doc: Mapping[str, Any], *names: str) -> str:
    """The key the file uses among those that mean the same, else the first, today's."""
    return next((n for n in names if n in doc), names[0])


def fields_key(doc: Mapping[str, Any]) -> str:
    return key_of(doc, "result_columns", "fields")


def parameters_key(doc: Mapping[str, Any]) -> str:
    return key_of(doc, "parameters", "customParameters")


def without_view(doc: Doc | None, shared: Mapping[str, Snippet]) -> Report | None:
    """The report without what it draws from its fields: its query, its fields and its parameters. None: one of
    those is wrong."""
    if doc is None:
        return None
    try:
        return parse_report(discover.to_yaml({k: v for k, v in doc.items() if k not in _ON_FIELDS}), "report", shared)
    except ReportError:
        return None


# --- what the forms write ---------------------------------------------------------------------------------------------

def with_fields(items: Sequence[Mapping[str, Any]], before: Mapping[str, Any], after: Mapping[str, Any],
                declared: Mapping[str, AggregationDef] | None = None) -> list[Doc]:
    """The fields with the cells changed from ``before`` to ``after`` (``page_parts.field_edits``), as
    ``discover.with_fields`` writes them; a cell not touched leaves what the file says (``grains: all``), and a new
    type offers its own measures, those the report declares (``declared``) included."""
    out = []
    for item in items:
        name = item.get(key_of(item, "name", "mapping"))
        changed = {k for k, v in after.get(name, {}).items() if v != before.get(name, {}).get(k)}
        if changed & {"groupable_rows", "groupable_columns"}:  # one key, `groupable`, may hold both
            changed |= {"groupable_rows", "groupable_columns", "groupable"}
        if changed:
            gone = changed | {alias for k in changed for alias in discover._FIELD_KEYS.get(k, ())}
            entry = discover._field_entry(item, after[name], declared or {})
            item = ({k: entry.get(k, v) if k in changed else v for k, v in item.items() if k not in gone or k in entry}
                    | {k: v for k, v in entry.items() if k in changed})
        out.append(dict(item))
    return out


def _put(item: Doc, names: Sequence[str], value: Any) -> None:
    """``value`` under the key the file uses among ``names``; None or "" takes it out."""
    key = key_of(item, *names)
    if value is None or value == "":
        item.pop(key, None)
    else:
        item[key] = value


def _rows(frame: pd.DataFrame) -> list[tuple[Any, Doc]]:
    """The table's rows with their place in the file, an empty cell as None."""
    return [(i, {k: None if not isinstance(v, list) and pd.isna(v) else v for k, v in r.items()})
            for i, r in zip(frame.index, frame.to_dict("records"), strict=True)]


def parameter_frame(report: Report) -> pd.DataFrame:
    rows = [{"name": p.name, "label": p.label, "type": p.type.value, "required": p.required,
             "default": None if p.default is None else str(p.default)} for p in report.parameters]
    return pd.DataFrame(rows, columns=["name", "label", "type", "required", "default"]).astype(
        {"name": "string", "label": "string", "type": "string", "required": "boolean", "default": "string"})


def with_parameters(items: Sequence[Mapping[str, Any]], before: pd.DataFrame, after: pd.DataFrame) -> list[Doc]:
    """The parameters as the table has them; a cell not touched leaves what the file says."""
    was, out = dict(_rows(before)), []
    for i, row in _rows(after):
        old = was.get(i, {})
        if not old and not row["name"]:
            continue  # a line added and left empty
        item = dict(items[i]) if old else {}
        for names in (("name", "mapping"), ("type",), ("label",), ("required",), ("default",)):
            value = row[names[0]]
            if value == old.get(names[0]):
                continue
            if names[0] == "default" and value is not None:
                value = _typed(row["type"], value)
            _put(item, names, None if names[0] == "required" and not value else value)
        out.append(item)
    return out


def _typed(ftype: str | None, text: str) -> Any:
    """A default as YAML writes it: 5, not "5", for a number."""
    try:
        kind = FieldType(ftype or "string")
        return q.coerce(kind, text) if kind.numeric or kind is FieldType.BOOLEAN else text
    except (TypeError, ValueError):
        return text


def carried(doc: Mapping[str, Any], kind: str, now: Mapping[str, str | None]) -> Doc:
    """``doc`` with the ``translations`` of its ``kind`` (``fields``, ``parameters``) under their names of ``now``, by the old
    one; None: it is gone, and its texts with it. A shape the schema refuses is left for it to report."""
    langs = doc.get("translations")
    if not now or not isinstance(langs, dict):
        return dict(doc)

    def moved(texts: Any) -> Any:
        if not isinstance(texts, dict) or not isinstance(texts.get(kind), dict) or not set(now) & set(texts[kind]):
            return texts
        kept = {now.get(n, n): x for n, x in texts[kind].items() if now.get(n, n) is not None}
        return {k: kept if k == kind else v for k, v in texts.items() if k != kind or kept}

    return {**doc, "translations": {lang: moved(texts) for lang, texts in langs.items()}}


def renamed_parameters(before: pd.DataFrame, after: pd.DataFrame) -> dict[str, str | None]:
    """The parameters whose name the table changed, by the old one; None: the line was taken out."""
    now = {i: row["name"] for i, row in _rows(after)}
    return {row["name"]: now.get(i) for i, row in _rows(before) if now.get(i) != row["name"]}


def range_frame(report: Report) -> pd.DataFrame:
    return pd.DataFrame([{"start": r.start, "end": r.end, "field": r.field} for r in report.ranges],
                        columns=["start", "end", "field"]).astype("string")


def with_ranges(doc: Mapping[str, Any], before: pd.DataFrame, after: pd.DataFrame) -> Doc:
    """``doc`` with the periods as the table has them, under the key the file uses: ``customParametersFormType``, the
    older one, lists other things too, which stay."""
    key = key_of(doc, "ranges", "customParametersFormType")
    items, others = list(doc.get(key) or []), []
    if key != "ranges":  # the rows are those `schema` reads
        others = [r for r in items if str(r.get("type", "")).upper() != "DATE_RANGE"]
        items = [r for r in items if r not in others]
    was, out = dict(_rows(before)), []
    for i, row in _rows(after):
        if not any(row.values()):
            continue
        item = dict(items[i]) if i in was else {} if key == "ranges" else {"type": "DATE_RANGE"}
        for names in (("start", "paramsId"), ("end", "optionalParamsId"), ("field",)):
            if row[names[0]] != was.get(i, {}).get(names[0]):
                _put(item, names, row[names[0]])
        out.append(item)
    out += others
    return {**doc, key: out} if out else {k: v for k, v in doc.items() if k != key}


def with_view(doc: Mapping[str, Any], view: Mapping[str, Any]) -> Doc:
    """``doc`` opening on ``view``; the older keys that said it go."""
    return {k: v for k, v in doc.items() if k not in ("slice", "options")} | {"view": dict(view)}


def opening(report: Report) -> Doc:
    """What the forms pick of the view the report opens on."""
    v, ms = report.view, q.view_measures(report)
    return {"chart": v.chart, "measures": [m.alias for m in ms], "row": v.rows[0] if v.rows else None,
            "column": v.columns[0] if v.columns else None, "split_first": v.split_first}


def with_opening(doc: Mapping[str, Any], report: Report, was: Mapping[str, Any], now: Mapping[str, Any],
                 offered: Mapping[str, q.Measure]) -> Doc:
    """``doc`` opening on what ``now`` picked, where it is not what it ``was`` (``opening``): the rest of its view stays as
    written. ``report``: ``doc`` as it was read, for a file that says its view with the older keys;
    ``offered``: the measures by alias."""
    old = doc.get("view")
    older = "slice" in doc or "options" in doc or not isinstance(old, dict)
    view = settings.view_of({}, report) if older else dict(old)
    if now["chart"] != was["chart"]:
        view["chart"] = now["chart"].value
    for key, name in (("rows", "row"), ("columns", "column")):
        if now[name] != was[name]:
            _put(view, (key,), [now[name]] if now[name] else None)
    if now["measures"] != was["measures"]:
        named = was["measures"] if older else [q.Measure(m.field, m.aggregation).alias for m in report.view.measures]
        written = dict(zip(named, view.get("measures") or [], strict=False))
        view["measures"] = [written.get(a) or ({"field": "*"} if offered[a].field == "*" else
                            {"field": offered[a].field, "aggregation": offered[a].aggregation.value}) for a in now["measures"]]
    if now["split_first"] != was["split_first"]:
        _put(view, ("split_first",), now["split_first"] or None)
    return with_view(doc, view)


def suggested_view(doc: Mapping[str, Any]) -> Doc | None:
    """An opening view the report's fields allow, as for a new report."""
    try:
        return discover.with_opening({"result_columns": [{"type": "string", **f} for f in doc[fields_key(doc)]]}).get("view")
    except (KeyError, TypeError, AttributeError, StopIteration):
        return None


# --- the SQL against the rest -----------------------------------------------------------------------------------------

def parameter_gaps(problems: Sequence[str]) -> tuple[list[str], list[str]]:
    """The parameters the SQL uses and the report does not declare, and those declared for nothing, as the checks
    name them: they read the snippets and the sources too."""
    def named(pattern: str) -> list[str]:
        return [n.strip() for p in problems if (m := re.search(pattern, p)) for n in m[1].split(",")]
    return named(r"uses undeclared parameters: (.*)"), named(r"parameters never used in sql: (.*)")


def match_parameters(doc: Mapping[str, Any], missing: Sequence[str], unused: Sequence[str]) -> Doc:
    """``doc`` declaring ``missing``, as text to fill in, without ``unused`` nor the periods and rules on them."""
    key = parameters_key(doc)
    items = [p for p in doc.get(key) or [] if p.get(key_of(p, "name", "mapping")) not in unused]
    items += [{"name": n, "type": "string", "label": discover._label(n), "required": True} for n in missing]
    out = {**carried(doc, "parameters", dict.fromkeys(unused)), key: items}
    for k in ("ranges", "rules", "customParametersFormType", "customParametersValidators"):
        if out.get(k):
            out[k] = [r for r in out[k] if not set(unused) & {v for v in r.values() if isinstance(v, str)}]
    return {k: v for k, v in out.items() if v != [] or doc.get(k) == []}


def field_gaps(report: Report, columns: Sequence[str]) -> tuple[list[str], list[str]]:
    """The SQL's columns that are no field yet, and the fields that are no longer a column. Case does not count."""
    have, now = {f.name.lower() for f in report.fields}, {c.lower() for c in columns}
    return [c for c in columns if c.lower() not in have], [f.name for f in report.fields if f.name.lower() not in now]


def match_fields(doc: Mapping[str, Any], result: pd.DataFrame, new: Sequence[str], gone: Sequence[str]) -> Doc:
    """``doc`` with a field drafted for each ``new`` column of ``result``, without those ``gone``. One column in the place of
    another, of the same type, is the same one renamed: it keeps its translations."""
    key = fields_key(doc)
    items = doc.get(key) or []
    names = [f.get(key_of(f, "name", "mapping")) for f in items]
    kept = [f for f, n in zip(items, names, strict=True) if n not in gone]
    drafted = [discover.draft_field(c, discover.infer_type(result[c])) for c in new]
    now: dict[str, str | None] = dict.fromkeys(gone)
    if len(new) == len(gone) == 1:
        at = names.index(gone[0])
        if list(result.columns).index(new[0]) == at and items[at].get("type", "string") == drafted[0]["type"]:
            now[gone[0]] = new[0]
    return {**carried(doc, "fields", now), key: kept + drafted}


def runs_differently(before: Report | None, after: Report) -> bool:
    """The change can break the query: it is run before saving."""
    def query(r: Report) -> Any:
        return (r.model_dump(mode="json", include={"sql", "sources", "datasource", "parameters", "ranges"}),
                [(f.name, f.type, f.exclude) for f in r.fields])
    return before is None or query(before) != query(after)


# --- mistakes ---------------------------------------------------------------------------------------------------------

def problems_of(error: ReportError) -> list[str]:
    """One sentence a mistake, as ``parse_report`` found them."""
    text = str(error).removeprefix("report: ").removeprefix("report: ")
    if text.startswith("invalid YAML"):
        return [text]
    return [p.removeprefix("Value error, ") for p in text.split("; ")]


def tab_of(problem: str, fields_changed: bool = False) -> str:
    """The tab that holds what causes ``problem``. A field the view needs, no longer allowed there, is the Fields
    tab's when that is what changed."""
    if re.match(r"title\b", problem):
        return TITLE
    if problem.startswith("view"):
        return FIELDS if fields_changed else CHART
    if "undeclared parameters" in problem or "never used in sql" in problem or re.match(r"sql|snippets|sources", problem):
        return SQL
    if re.match(r"description|parameter|customParam|ranges|rules", problem) or "duplicate parameter" in problem:
        return SETTINGS
    if re.match(r"result_columns|fields|duplicate field", problem):
        return FIELDS
    return YAML


def view_words(report: Report) -> str:
    """The view the report opens on, in one line."""
    v, title = report.view, lambda n: report.field_map[n].title if n in report.field_map else n
    parts = [f"**{chart_name(v.chart)}**" if v.charted else tr("**No chart**"),
             charts._and([measure_label(report, m) for m in q.view_measures(report)])]
    parts += [tr("by {field}", field=title(v.rows[0]))] if v.rows and not v.chart.cards else []
    split = v.columns and not v.chart.cards and not v.chart.one_dimension and (len(q.view_measures(report)) < 2 or v.split_first)
    parts += [tr("split by {field}", field=title(v.columns[0]))] if split else []
    parts += [trn("{n} filter", "{n} filters", len(v.filters))] if v.filters else []
    return " · ".join(parts)


def new_file(folder: Path, title: str, taken: set[str]) -> tuple[str, str]:
    """An id for a new report, and its file's name: neither is in use."""
    base = discover._slug(title)
    names = (base if n == 1 else f"{base}-{n}" for n in range(1, 10_000))
    # datasources.yml, access.yml, channels.yml, theme.yml and board.yml are never read as reports (schema.load_reports)
    reserved = {Path(f).stem for f in (DATASOURCES_FILE, *ACCESS_FILES, CHANNELS_FILE, THEME_FILE, BOARD_FILE)}
    rid = next(n for n in names if n not in taken and n not in reserved
               and not any((folder / f"{n}{ext}").exists() for ext in (".yml", ".yaml")))
    return rid, f"{rid}.yml"

