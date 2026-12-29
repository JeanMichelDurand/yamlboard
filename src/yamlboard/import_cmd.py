"""Draft reports from another tool's saved SQL: Metabase's questions and Redash's queries, read from files.

A variable becomes a declared parameter bound as ``:name``. A query whose meaning a bound value would change
(an optional ``[[ ]]`` clause, a field filter, a piece of SQL in a variable) gets no report: it is listed with
its reason. Columns come from what the file says of the result, from the database (``--run``), else from the
names of the SELECT list.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from yamlboard import discover
from yamlboard.query import coerce
from yamlboard.schema import FieldType, Report, load_reports, sql_binds

SOURCES = ("metabase", "redash")
_RESERVED = {"datasources", "access", "channels"}  # top-level files of a reports folder that are not reports
_TOKEN = re.compile(r"""(?P<comment>--[^\n]*|/\*.*?\*/)|(?P<str>'(?:[^']|'')*')|(?P<quoted>"[^"]*"|`[^`]*`)
    |(?P<var>\{\{.*?\}\})|(?P<space>\s+)|(?P<word>\w+)|(?P<op><>|!=|<=|>=|\|\||::|.)""", re.DOTALL | re.VERBOSE)


class ImportFileError(ValueError):
    """A file that holds none of the tool's queries."""


class Unconvertible(ValueError):
    """Why a query gets no report."""


@dataclass
class Variable:
    """What a tool says of a variable. ``quoted``: how its SQL may write it, ``'{{x}}'`` (True), ``{{x}}``
    (False) or either (None). ``in_only``: it took several values, so only ``IN ({{x}})`` keeps its meaning."""

    type: FieldType
    label: str
    default: Any = None
    quoted: bool | None = False
    in_only: bool = False
    note: str = ""
    in_list_unknown: bool = False  # Metabase: the variable does not say whether it takes several values


@dataclass
class Query:
    key: str  # what the listing calls it
    number: str
    title: str
    description: str
    database: str
    sql: str
    variables: dict[str, Variable]
    columns: list[tuple[str, FieldType]] = field(default_factory=list)


@dataclass
class Draft:
    """``reports``: the definitions by id; ``notes``: what to review, by id; ``skipped``: why a query has none."""

    reports: dict[str, dict[str, Any]] = field(default_factory=dict)
    notes: dict[str, list[str]] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)


# --- reading the files ------------------------------------------------------

def read(paths: list[str]) -> list[Any]:
    """The JSON or YAML documents of ``paths``; a folder (Metabase's serialization) gives its YAML and JSON files."""
    out = []
    for given in map(Path, paths):
        files = sorted(p for p in given.rglob("*") if p.suffix in (".yaml", ".yml", ".json")) if given.is_dir() \
            else [given]
        for path in files:
            try:
                text = path.read_text(encoding="utf-8-sig")
                out.append(json.loads(text) if path.suffix == ".json" else yaml.safe_load(text))
            except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as e:
                raise ImportFileError(f"{path}: cannot be read as JSON or YAML: {e}") from e
    return out


def _items(documents: list[Any]) -> list[Mapping[str, Any]]:
    """Each document's objects: one, a list, or a page of an API's list (``results`` or ``data``)."""
    out: list[Any] = []
    for doc in documents:
        if isinstance(doc, Mapping):
            page = doc.get("results", doc.get("data"))
            doc = page if isinstance(page, list) else [doc]
        out += doc if isinstance(doc, list) else []
    return [item for item in out if isinstance(item, Mapping)]


# Metabase's `base_type`, by its last part.
_METABASE_TYPES = {"Integer": FieldType.INTEGER, "BigInteger": FieldType.INTEGER, "Float": FieldType.NUMBER,
                   "Decimal": FieldType.NUMBER, "Number": FieldType.NUMBER, "Boolean": FieldType.BOOLEAN,
                   "Date": FieldType.DATE, "DateTime": FieldType.TIMESTAMP,
                   "DateTimeWithTZ": FieldType.TIMESTAMP, "DateTimeWithLocalTZ": FieldType.TIMESTAMP,
                   "DateTimeWithZoneOffset": FieldType.TIMESTAMP, "DateTimeWithZoneID": FieldType.TIMESTAMP,
                   "Instant": FieldType.TIMESTAMP}
_METABASE_VARIABLES = {"text": FieldType.STRING, "number": FieldType.NUMBER, "date": FieldType.DATE,
                       "boolean": FieldType.BOOLEAN}
_METABASE_UNCONVERTIBLE = {"dimension": "is a field filter: Metabase writes its SQL condition itself",
                           "card": "inserts another question's SQL", "snippet": "inserts a snippet",
                           "temporal-unit": "is a time grouping: Metabase writes its SQL itself",
                           "table": "stands for a table's name"}


def _metabase(card: Mapping[str, Any]) -> Query:
    """A card as ``GET /api/card`` or a serialization file gives it: the older ``native`` query, or ``stages``."""
    number = str(card.get("id") or card.get("entity_id") or card.get("name"))
    query = card.get("dataset_query") or {}
    out = Query(f"question {number} ({card.get('name')})", number, str(card.get("name") or number),
                str(card.get("description") or ""), str(query.get("database") or card.get("database_id") or ""),
                "", {})
    if card.get("archived"):
        raise Unconvertible("archived")
    stages = query.get("stages")
    if stages is not None:
        if len(stages) != 1 or stages[0].get("lib/type") != "mbql.stage/native":
            raise Unconvertible("made in the query builder (not SQL)")
        sql, tags = stages[0].get("native"), stages[0].get("template-tags")
    elif query.get("type") == "native":
        native = query.get("native") or {}
        sql, tags = native.get("query"), native.get("template-tags")
    else:
        raise Unconvertible("made in the query builder (not SQL)")
    if not isinstance(sql, str):
        raise Unconvertible("its native query is not SQL")
    out.sql = sql
    if isinstance(tags, list):
        tags = {t["name"]: t for t in tags}
    for name, tag in (tags or {}).items():
        kind = str(tag.get("type"))
        if kind in _METABASE_UNCONVERTIBLE:
            out.variables[name] = Variable(FieldType.STRING, name, note="!" + _METABASE_UNCONVERTIBLE[kind])
        else:
            out.variables[name] = Variable(_METABASE_VARIABLES.get(kind, FieldType.STRING),
                                           str(tag.get("display-name") or name), tag.get("default"),
                                           in_list_unknown=True)
    out.columns = [(str(c["name"]), _METABASE_TYPES.get(str(c.get("base_type")).rpartition("/")[2], FieldType.STRING))
                   for c in card.get("result_metadata") or [] if c.get("name")]
    return out


_REDASH_TYPES = {"integer": FieldType.INTEGER, "float": FieldType.NUMBER, "boolean": FieldType.BOOLEAN,
                 "date": FieldType.DATE, "datetime": FieldType.TIMESTAMP, "string": FieldType.STRING}
_REDASH_PARAMETERS = {"text": FieldType.STRING, "text-pattern": FieldType.STRING, "enum": FieldType.STRING,
                      "query": FieldType.STRING, "number": FieldType.NUMBER, "date": FieldType.DATE,
                      "datetime-local": FieldType.TIMESTAMP, "datetime-with-seconds": FieldType.TIMESTAMP,
                      "date-range": FieldType.DATE, "datetime-range": FieldType.TIMESTAMP,
                      "datetime-range-with-seconds": FieldType.TIMESTAMP}


def _redash(item: Mapping[str, Any], results: Mapping[Any, list]) -> Query:
    """A query as ``GET /api/queries`` or ``GET /api/queries/<id>`` gives it."""
    number = str(item.get("id"))
    out = Query(f"query {number} ({item.get('name')})", number, str(item.get("name") or number),
                str(item.get("description") or ""), str(item.get("data_source_id") or ""), str(item["query"]), {})
    if item.get("is_archived"):
        raise Unconvertible("archived")
    for p in (item.get("options") or {}).get("parameters") or []:
        name, kind, value = str(p.get("name")), str(p.get("type")), p.get("value")
        if kind not in _REDASH_PARAMETERS:
            out.variables[name] = Variable(FieldType.STRING, name, note=f"!has the unknown type {kind!r}")
            continue
        label = str(p.get("title") or name)
        note = {"enum": "had a list of choices: any value is accepted now",
                "query": "took its choices from another query: any value is accepted now",
                "text-pattern": "had a pattern to match: add it back under `rules`"}.get(kind, "")
        quoted = None if kind == "number" else True
        multi = isinstance(p.get("multiValuesOptions"), Mapping)
        if multi:
            options = p["multiValuesOptions"]
            quoted = False  # the quotes are the option's, around each value
            if options.get("prefix", "") != options.get("suffix", "") or options.get("prefix", "") not in ("", "'", '"'):
                out.variables[name] = Variable(FieldType.STRING, label,
                                               note="!wraps its values in text of its own")
                continue
            note = "took several values, takes one now"
        if isinstance(value, list):
            value = value[0] if len(value) == 1 else None
        if kind.endswith(("-range", "-range-with-seconds")):
            for end in ("start", "end"):
                side = value.get(end) if isinstance(value, Mapping) else None
                out.variables[f"{name}.{end}"] = Variable(_REDASH_PARAMETERS[kind], f"{label}, {end}", side, True)
            continue
        out.variables[name] = Variable(_REDASH_PARAMETERS[kind], label, value, quoted, multi, note)
    out.columns = [(str(c["name"]), _REDASH_TYPES.get(str(c.get("type")), FieldType.STRING))
                   for c in results.get(item.get("latest_query_data_id"), [])]
    return out


def queries(source: str, documents: list[Any]) -> list[Query | tuple[str, str]]:
    """Each saved query of the documents, or (its name, why it is not read)."""
    items = _items(documents)
    if source == "metabase":
        found = [i for i in items if "dataset_query" in i]
        build: Callable[[Mapping[str, Any]], Query] = _metabase
    else:
        results = {r["id"]: (r.get("data") or {}).get("columns") or []
                   for i in items if isinstance(r := i.get("query_result"), Mapping)}
        found = [i for i in items if isinstance(i.get("query"), str)]
        build = lambda item: _redash(item, results)
    if not found:
        what = "a question (`dataset_query`)" if source == "metabase" else "a query (`query`)"
        raise ImportFileError(f"no {source} query in these files: none holds {what}")
    out: list[Query | tuple[str, str]] = []
    for item in found:
        try:
            out.append(build(item))
        except (KeyError, TypeError, AttributeError) as e:
            out.append((f"{item.get('id')} ({item.get('name')})", f"not in the shape expected ({type(e).__name__}: {e})"))
        except Unconvertible as e:
            out.append((f"{item.get('id') or item.get('entity_id')} ({item.get('name')})", str(e)))
    return out


# --- the SQL ----------------------------------------------------------------

def _tokens(sql: str) -> list[tuple[str, str]]:
    return [(m.lastgroup, m.group()) for m in _TOKEN.finditer(sql)]


def convert_sql(sql: str, variables: Mapping[str, Variable]) -> tuple[str, dict[str, str]]:
    """``sql`` with each variable bound as ``:name``, and the parameters' names by the variables'.
    ``Unconvertible`` when a bound value would not mean what the variable's text did."""
    tokens = _tokens(sql)
    if "[[" in "".join(" " if kind == "comment" else text for kind, text in tokens):
        raise Unconvertible("has an optional [[ ]] clause")
    code = [i for i, (kind, _) in enumerate(tokens) if kind not in ("space", "comment")]
    if any(tokens[i][1] in ("'", '"', "`") for i in code) or "\\'" in sql:
        raise Unconvertible("its quotes cannot be followed (a quote escaped as \\'?)")
    words = [tokens[i][1].lower() for i in code]
    if not words or next((w for w in words if w != "("), "") not in ("select", "with"):
        raise Unconvertible("is not a SELECT")
    if ";" in words[:-1]:
        raise Unconvertible("holds several statements")
    names: dict[str, str] = {}

    def parameter(variable: str) -> str:
        if variable not in names:
            name = re.sub(r"\W+", "_", variable).strip("_") or "value"
            if not (name[0].isalpha() or name[0] == "_") or name.lower().startswith("reader_"):
                name = f"p_{name}"  # reader_ is the signed-in reader's own values
            while name in names.values():
                name += "_"
            names[variable] = name
        return names[variable]

    out = [text.replace("{{", "{").replace("}}", "}") if kind == "comment" else text for kind, text in tokens]
    for at, i in enumerate(code):
        kind, text = tokens[i]
        quoted = kind == "str" and "{{" in text
        if kind == "quoted" and "{{" in text:
            raise Unconvertible(f"writes a variable inside quoted text {text}: a name, or text of a longer one")
        if not quoted and kind != "var":
            continue
        inner = re.fullmatch(r"'?\{\{\s*([^{}]*?)\s*\}\}'?", text)
        if not inner:
            raise Unconvertible(f"writes a variable as part of the longer text {text}")
        variable = inner[1]
        known = variables.get(variable)
        if known is None:
            raise Unconvertible(f"{{{{{variable}}}}} is not declared: a section, a snippet or a reference")
        if known.note.startswith("!"):
            raise Unconvertible(f"{{{{{variable}}}}} {known.note[1:]}")
        if known.quoted is True and not quoted:
            raise Unconvertible(f"{{{{{variable}}}}} is put in the SQL as it is, without quotes: "
                                "it may be a number, a list or SQL")
        if known.quoted is False and quoted:
            raise Unconvertible(f"{{{{{variable}}}}} is written inside quotes")
        before = words[at - 1] if at else ""
        after = words[at + 1] if at + 1 < len(words) else ""
        if known.in_only and not (before == "(" and after == ")" and at > 1 and words[at - 2] == "in"):
            raise Unconvertible(f"{{{{{variable}}}}} took several values and is not used as IN ({{{{{variable}}}}})")
        for j in (i - 1, i + 1):
            if 0 <= j < len(tokens) and (tokens[j][0] in ("word", "var", "str", "quoted")
                                         or tokens[j][1] in (".", "[", "]", "$", "@", "#")):
                raise Unconvertible(f"{{{{{variable}}}}} is glued to {tokens[j][1]!r}: it is part of a name")
        clause = next((words[k - 1] for k in range(at - 1, 0, -1) if words[k] == "by"), "")
        if before in ("top", "as", "interval", "from", "join") or before == "by" or (
                before == "," and clause in ("order", "group")):
            raise Unconvertible(f"{{{{{variable}}}}} follows {before.upper()!r}, where a bound value means something "
                                "else")
        value = f":{parameter(variable)}"
        if before in ("date", "timestamp") and quoted:  # DATE '{{x}}' is a literal's syntax: a bind needs a cast
            out[code[at - 1]] = ""
            value = f"cast({value} as {before})"
        elif after == "::":
            following = words[at + 2] if at + 2 < len(words) else ""
            further = words[at + 3] if at + 3 < len(words) else ""
            if not following.isalpha() or further in ("(", "[", "precision", "varying", "with", "without"):
                raise Unconvertible(f"{{{{{variable}}}}} has a `::` cast: write it as cast(... as type)")
            out[code[at + 1]] = out[code[at + 2]] = ""
            value = f"cast({value} as {following})"
        out[i] = value
    converted = "".join(out).strip()
    converted = converted.removesuffix(";").rstrip()
    if extra := sql_binds(converted) - set(names.values()):
        raise Unconvertible(f":{', :'.join(sorted(extra))} in its SQL would be read as a parameter")
    return converted + "\n", names


def select_names(sql: str) -> list[str]:
    """The names of the columns of the outer SELECT, or [] when one cannot be told (``*``, an unnamed one)."""
    words = [(kind, text) for kind, text in _tokens(sql) if kind not in ("space", "comment")]
    depth, items, item = 0, [], None
    for kind, text in words:
        depth += {"(": 1, ")": -1}.get(text, 0)
        low = text.lower()
        if item is None:
            if depth == 0 and low == "select":
                item = []
            continue
        if depth == 0 and low in ("from", "union", "intersect", "except", ";", "where", "order", "limit"):
            break
        if depth == 0 and text == ",":
            items.append(item)
            item = []
        elif not (not item and not items and low in ("distinct", "all")):
            item.append((kind, text))
    items.append(item or [])
    names = []
    for item in items:
        texts = [t for _, t in item]
        dotted = all((t == ".") if i % 2 else (k in ("word", "quoted")) for i, (k, t) in enumerate(item))
        named = len(item) > 2 and texts[-2].lower() == "as" and item[-1][0] in ("word", "quoted", "str")
        # `sum(x) total`: a word after a closing parenthesis is the column's name.
        named = named or (len(item) > 2 and texts[-2] == ")" and item[-1][0] in ("word", "quoted") and
                          texts[-1].lower() not in ("end", "over", "null", "desc", "asc"))
        if not item or not (named or (dotted and len(item) % 2 and not texts[-1].isdigit())):
            return []
        names.append(texts[-1].strip("\"'`"))
    return names


# --- the report -------------------------------------------------------------

def _report(query: Query, datasource: str, run: Callable[[str, str, dict], list] | None) -> tuple[dict, list[str]]:
    sql, names = convert_sql(query.sql, query.variables)
    parameters, notes = [], []
    for variable, name in names.items():
        known = query.variables[variable]
        ftype = known.type
        uses = re.findall(rf"(?i)\b(?:limit|offset)\s+:{name}\b", sql)
        if ftype is FieldType.NUMBER and uses:
            ftype = FieldType.INTEGER
        parameter: dict[str, Any] = {"name": name, "type": ftype.value, "label": known.label, "required": True}
        default = known.default
        if isinstance(default, list):
            default = default[0] if len(default) == 1 else None
        if default not in (None, ""):
            try:
                value = coerce(ftype, default)
                parameter["default"] = value.isoformat(sep="T") if ftype is FieldType.TIMESTAMP else \
                    value.isoformat() if ftype is FieldType.DATE else value
            except (TypeError, ValueError):
                notes.append(f"{name}: the default {default!r} is not kept (not a fixed {ftype.value})")
        elif known.default not in (None, "", []):
            notes.append(f"{name}: its default of several values is not kept")
        if known.note:
            notes.append(f"{name}: {known.note}")
        if known.in_list_unknown and re.search(rf"(?i)\bin\s*\(\s*:{name}\b", sql):
            notes.append(f"{name}: in IN (...): if it took several values, it takes one now")
        if name != variable:
            notes.append(f"{variable} is named {name}")
        if "default" not in parameter:
            notes.append(f"{name}: no default, so `check` and `test` need -p {name}=VALUE")
        parameters.append(parameter)

    columns = query.columns
    if not columns and run:
        try:
            columns = run(datasource, sql, {p["name"]: p.get("default") for p in parameters})
        except Exception as e:  # noqa: BLE001 — any driver's error: the other queries still run
            notes.append(f"not run on the database: {str(e).splitlines()[0]}")
    if not columns:
        columns = [(n, FieldType.STRING) for n in select_names(sql)]
        if columns:
            notes.append("columns read from the SELECT list, all as text: set their types (or use --run)")
    if not columns:
        raise Unconvertible("its columns cannot be told from the SQL: give --run and the database")
    if len({n.lower() for n, _ in columns}) != len(columns):
        raise Unconvertible("two of its columns have one name")

    report: dict[str, Any] = {"id": "", "title": query.title, "description": " ".join(query.description.split()),
                              "datasource": datasource}
    if parameters:
        report["parameters"] = parameters
    for name in names.values():  # a Redash range: its two ends are entered as one period
        other = f"{name[:-len('_start')]}_end"
        if name.endswith("_start") and other in names.values():
            report.setdefault("ranges", []).append({"start": name, "end": other})
    report["sql"] = sql
    report["result_columns"] = [discover.draft_field(n, t) for n, t in columns]
    return discover.with_opening(report), notes


def draft(source: str, documents: list[Any], datasource: str = "default",
          databases: Mapping[str, str] | None = None,
          run: Callable[[str, str, dict], list] | None = None) -> Draft:
    """A report per saved query of ``source``. ``databases``: the datasource of the queries of one of its databases,
    by its id or name. ``run(datasource, sql, values)``: the result's columns and types, from the database."""
    databases = databases or {}
    out = Draft()
    found = queries(source, documents)
    titles = [discover._slug(q.title) for q in found if isinstance(q, Query)]
    elsewhere = {q.database for q in found if isinstance(q, Query) and q.database not in databases}
    for query in found:
        if isinstance(query, tuple):
            out.skipped[query[0]] = query[1]
            continue
        report_id = discover._slug(query.title)
        if titles.count(report_id) > 1:
            report_id += f"-{discover._slug(query.number)}"
        if report_id in _RESERVED:
            report_id += "-report"
        while report_id in out.reports:
            report_id += "-again"
        try:
            report, notes = _report(query, databases.get(query.database, datasource), run)
            report["id"] = report_id
            Report.model_validate(report)
        except Unconvertible as e:
            out.skipped[query.key] = str(e)
            continue
        except ValidationError as e:
            out.skipped[query.key] = f"does not make a valid report: {e.errors()[0]['msg']}"
            continue
        if len(elsewhere - {""}) > 1 and query.database and query.database not in databases:
            notes.append(f"was on {source}'s database {query.database}, drafted on {datasource!r}: "
                         f"see --database {query.database}=NAME")
        out.reports[report_id] = report
        out.notes[report_id] = notes
    return out


# --- the command ------------------------------------------------------------

def database_runner(folder: Path) -> Callable[[str, str, dict], list]:
    """``draft``'s ``run`` on the databases of ``folder``'s datasources.yml: a query's first rows, read for their
    columns and types."""
    from yamlboard import engine as engines
    from yamlboard.rest import ApiSource

    datasources = engines.load_datasources(folder / "datasources.yml")

    def run(name: str, sql: str, values: dict) -> list:
        url = datasources.get(name)
        if url is None or isinstance(url, ApiSource):
            raise ValueError(f"no database named {name!r} in {folder / 'datasources.yml'}")
        frame = discover.preview(engines.engine_for(url), sql, values)
        return [(str(c), discover.infer_type(frame[c])) for c in frame.columns]

    return run


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("source", choices=SOURCES)
    parser.add_argument("files", nargs="+", help="JSON files of the tool's API, or Metabase's serialization folder")
    parser.add_argument("--out", default=".", help="the reports folder to write into (default: here); none is "
                                                   "overwritten")
    parser.add_argument("--datasource", default="default", help="the datasources.yml name the reports read")
    parser.add_argument("--database", action="append", default=[], metavar="ID=NAME",
                        help="the datasource of the queries of one of the tool's databases; repeat it")
    parser.add_argument("--run", action="store_true",
                        help="run each query on its database, to type its columns (datasources.yml of --out)")


def command(args: argparse.Namespace) -> int:
    """Write a report file per query that converts; a file or a report already there is kept."""
    out = Path(args.out)
    try:
        databases = dict(pair.split("=", 1) for pair in args.database)
    except ValueError:
        print("yamlboard: --database takes ID=NAME", file=sys.stderr)
        return 2
    try:
        run = database_runner(out) if args.run else None
        drafted = draft(args.source, read(args.files), args.datasource, databases, run)
        out.mkdir(parents=True, exist_ok=True)
        there = load_reports(out)[0]
        for report_id, report in drafted.reports.items():
            path = out / f"{report_id}.yml"
            if path.exists() or report_id in there:
                print(f"kept   {there[report_id].path if report_id in there else path}  (already there)")
                continue
            with open(path, "x", encoding="utf-8") as f:
                f.write("# A draft imported by `yamlboard import`: review it before publishing.\n"
                        + discover.to_yaml(report))
            print(f"wrote  {path}")
            for note in drafted.notes[report_id]:
                print(f"         {note}")
    except (OSError, ValueError) as e:
        print(f"yamlboard: {e}", file=sys.stderr)
        return 1
    if drafted.skipped:
        print(f"\nNot converted ({len(drafted.skipped)}):")
        for name, why in drafted.skipped.items():
            print(f"  {name}: {why}")
    print(f"\n{len(drafted.reports)} drafted, {len(drafted.skipped)} not converted. "
          f"Then: yamlboard check {args.out}")
    return 0 if drafted.reports else 1
