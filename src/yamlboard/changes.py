"""``yamlboard changes``: what a branch changes in the reports, said for the person who reviews it (docs/design/changes-comment.md).

Both sides are read from Git's objects, never from the files of the checkout: a link in a pull request could point at any file of the
machine, and its text would end in a comment. No database is opened and no ``${VAR}`` is read. What the branch holds is text from
anyone: it goes in code spans and blocks (``code``, ``block``), and a file that does not load is told by its name and line only.
"""

from __future__ import annotations

import ast
import contextlib
import difflib
import json
import re
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any

from yamlboard import dashboards, one_statement, yaml_text
from yamlboard.dashboards import Dashboard
from yamlboard.history import HistoryError, git
from yamlboard.names import ACCESS_FILES, BOARD_FILES, CHANNELS_FILE, DATASOURCES_FILE, THEME_FILES
from yamlboard.propose import LONG, choices_of, dashboard_changes, queries
from yamlboard.region import RegionError
from yamlboard.schema import Report, load_reports
from yamlboard.snippets import MOST_TEXT

MARK = "<!-- yamlboard:changes -->"  # first in the text: the comment to bring up to date (``comment``)
MOST = 60_000  # characters: GitHub takes 65,536 in a comment
DASHBOARDS = "dashboards"
NAMED = 20  # reports changed through a snippet: beyond, a number
LINE = 300  # characters of one line of SQL
FILE = 1_000_000  # bytes: a larger one is not read, and said so
LINES = 2_000  # of SQL, compared line by line
LEVELS = 100  # of a JSON file
BUDGET = 60  # seconds to look at the files: 1 MB of dense YAML takes 7 (Python 3.13, one machine, 2026-12-30)
FAILED = f"{MARK}\n**The reports could not be compared**: the job's log says why. Review the files themselves.\n"
_READ = (".yml", ".yaml", ".json", ".sql")
_UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff]")
_CI = re.compile(r"(\.github/(workflows|actions)/.*|\.gitlab-ci\.ya?ml|\.gitlab/.*|(.*/)?action\.ya?ml)")
_SETTINGS = {**dict.fromkeys(ACCESS_FILES, "who may open the board and see each report"), DATASOURCES_FILE: "the databases it reads",
             CHANNELS_FILE: "where alerts and emails go",
             **dict.fromkeys(BOARD_FILES, "how numbers and dates are written, and what a week and a day are: **totals can change**")}


class ChangesError(Exception):
    """The two sides cannot be compared; the message says what to do."""


# --- text that is only text -------------------------------------------------------------------------------------------

def _seen(text: str) -> str:
    """A character that does not show, or that turns the text around it, as its number."""
    return _UNSEEN.sub(lambda m: f"\\u{ord(m[0]):04x}", text)


def code(value: Any, most: int = 80) -> str:
    """A value in a code span, on one line: no command, mention, link or HTML is read there."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = _seen(re.sub(r"[ \t\n]+", " ", text).strip(" ")).replace("`", "'")
    return f"`{text if len(text) <= most else text[:most - 1] + '…'}`" if text else "(empty)"


def block(lines: Iterable[str]) -> str:
    """Lines of a diff in a block that none of them can close, and none starting with a ``/``, which GitLab could take for a command."""
    out = []
    for line in lines:
        line = _seen(line.expandtabs(4))
        line = line if len(line) <= LINE else line[:LINE] + "…"
        out.append(f" ·{line}" if line.lstrip().startswith("/") else line)
    longest = max((len(m) for line in out for m in re.findall("~+", line)), default=0)
    fence = "~" * max(3, longest + 1)
    return "\n".join([f"{fence}diff", *out, fence])


# --- the two sides ----------------------------------------------------------------------------------------------------

@dataclass
class Side:
    """The reports folder as a commit has it."""

    texts: dict[str, str] = field(default_factory=dict)  # by path in the folder
    reports: dict[str, Report] = field(default_factory=dict)
    dashboards: dict[str, Dashboard] = field(default_factory=dict)  # by path in the folder
    unread: dict[str, str] = field(default_factory=dict)  # files that do not load: why, without their words
    versions: dict[str, str] = field(default_factory=dict)  # by path in the folder: what Git calls this text
    docs: dict[str, dict[Any, Any]] = field(default_factory=dict)

    def doc(self, path: str) -> dict[Any, Any]:
        """A report's file as its author wrote it: its own keys only, snippets not expanded."""
        if path not in self.docs:
            found = yaml_text.load(self.texts.get(path, ""))
            self.docs[path] = found if isinstance(found, dict) else {}
        return self.docs[path]


def _names(root: Path, *args: str) -> list[str]:
    return [n for n in git(root, *args).decode("utf-8", "surrogateescape").split("\0") if n]


def _files(root: Path, commit: str, prefix: str, side: Side) -> dict[str, bytes]:
    """The files under ``prefix`` in ``commit`` that say something of the reports. One that is not read is in ``side.unread``."""
    found = []
    for entry in _names(root, "ls-tree", "-r", "-z", "-l", "--full-tree", commit, "--", *([prefix] if prefix else [])):
        about, _, name = entry.partition("\t")
        mode, kind, sha, size = about.split()
        rel = name.removeprefix(prefix)
        if kind != "blob" or PurePosixPath(rel).suffix not in _READ or {"", ".", ".."} & set(rel.split("/")):
            continue
        side.versions[rel] = f"{mode[:3]} {sha}"
        why = ("it is a link to another file" if not mode.startswith("100") else f"it is over {FILE:,} bytes" if int(size) > FILE else
               "its name holds a \\" if "\\" in rel else None)
        if why is None:
            found.append((rel, sha))
        elif not any(part.startswith(".") for part in rel.split("/")):  # no report is read from a hidden one
            side.unread[rel] = why
    out, at = git(root, "cat-file", "--batch", given="".join(f"{sha}\n" for _, sha in found).encode()) if found else b"", 0
    files = {}
    for rel, _ in found:
        end = out.index(b"\n", at)
        size = int(out[at:end].rpartition(b" ")[2])
        files[rel] = out[end + 1:end + 1 + size]
        at = end + size + 2
    return files


def _too_much(rel: str, text: str) -> str | None:
    """Why a file is not to be loaded: what nobody has reviewed yet may be made to take hours."""
    if rel.endswith((".yml", ".yaml")):
        return yaml_text.too_much(text, FILE)
    if rel.endswith(".json"):
        try:
            level, deep = [json.loads(text)], 0
        except RecursionError:
            return "it has too many levels"
        except ValueError:
            return None  # said by what loads it
        while level:
            level, deep = [v for x in level if isinstance(x, (dict, list)) for v in (x.values() if isinstance(x, dict) else x)], deep + 1
            if deep > LEVELS:
                return f"it has over {LEVELS} levels"
    return None


def _in_time(until: float) -> None:
    if time.monotonic() > until:
        raise ChangesError(f"the reports take more than {BUDGET} seconds to read and compare")


def _side(root: Path, commit: str, prefix: str, until: float) -> Side:
    side, in_time = Side(), partial(_in_time, until)
    with tempfile.TemporaryDirectory(prefix="yamlboard-changes-") as folder:
        here = Path(folder)
        for rel, data in _files(root, commit, prefix, side).items():
            with contextlib.suppress(UnicodeDecodeError):
                side.texts[rel] = text = data.decode("utf-8-sig").replace("\r\n", "\n")
                if why := _too_much(rel, text):
                    side.unread[rel] = why
                    continue
            in_time()
            path = here / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        try:
            reports, errors = load_reports(here, in_time, MOST_TEXT)
        except RegionError:  # a board.yml that does not load: the reports are compared without it
            for name in BOARD_FILES:
                if (here / name).exists():
                    (here / name).unlink()
                    side.unread[name] = _why(side.texts.get(name), "settings")
            reports, errors = load_reports(here, in_time, MOST_TEXT)
        in_time()
        side.reports = {k: r.model_copy(update={"path": Path(r.path).relative_to(here).as_posix()}) for k, r in reports.items()}
        for path, error in errors.items():
            rel = Path(path).relative_to(here).as_posix()
            if error.startswith(f"{path}: duplicate report id "):
                first = side.reports[ast.literal_eval(error.removeprefix(f"{path}: duplicate report id "))]
                side.unread[rel] = f"its `id` is already that of {code(first.path, 200)}, and a report has its own"
            elif f"{MOST_TEXT:,} characters of SQL" in error:
                side.unread[rel] = f"its snippets make over {MOST_TEXT:,} characters of SQL"
            else:
                side.unread[rel] = _why(side.texts.get(rel))
        found, errors = dashboards.load_dir(here / DASHBOARDS)
        side.dashboards = {f"{DASHBOARDS}/{d.file}": d for d in found}
        side.unread |= {Path(p).relative_to(here).as_posix(): "it is not a dashboard that yamlboard accepts" for p in errors}
    return side


def _why(text: str | None, what: str = "a report") -> str:
    """Why a file does not load, in none of its words."""
    if text is None:
        return "it is not UTF-8 text"
    try:
        yaml_text.load(text)
    except yaml_text.BadYaml as e:  # a reason of its own and the line: it quotes nothing
        return f"its YAML has a mistake: {e}"
    return "it is not a report that yamlboard accepts" if what == "a report" else f"they are not {what} that yamlboard accepts"


# --- what changes -----------------------------------------------------------------------------------------------------

@dataclass
class Part:
    """One report's changes: what to look at first, what else, and its SQL's diff, which goes first when the text is too long."""

    title: str
    first: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    sql: str = ""


def _differences(old: Any, new: Any, name: str = "") -> list[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        return [line for k in dict.fromkeys([*old, *new]) if old.get(k) != new.get(k)
                for line in _differences(old.get(k), new.get(k), f"{name}.{k}" if name else str(k))]
    return [f"{code(name)}: {'none' if old in (None, [], '') else code(old)} → {'none' if new in (None, [], '') else code(new)}"]


def _listed(names: Iterable[str]) -> str:
    return ", ".join(code(n) for n in names)


def _items(what: str, old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """Fields or parameters, by name."""
    out = [f"{what} {how}: {_listed(names)}" for how, names in (("added", [n for n in new if n not in old]),
                                                                ("taken out", [n for n in old if n not in new])) if names]
    for n in new:
        if n in old and (found := _differences(old[n], new[n])):
            out.append(f"{what[:-1]} {code(n)}: {'; '.join(found)}")
    return out


def _report(old: Report, new: Report, was: Side, now: Side) -> Part | None:
    """What differs in a report; None: nothing."""
    # The board's settings, which each report carries: told once, by their file's name
    docs = was.doc(old.path), now.doc(new.path)
    board = {"path", "folder", "first_day", "time_zone"} | {k for k in ("numbers", "dates", "money") if all(d.get(k) is None for d in docs)}
    before, after = (r.model_dump(mode="json", exclude=board) for r in (old, new))
    same_file = was.texts.get(old.path) == now.texts.get(new.path)
    part = Part(code(new.id))
    if old.path != new.path:
        part.lines.append(f"file: {code(old.path)} → {code(new.path)}")
    if before == after:
        if not same_file:
            keys = [k for k in dict.fromkeys([*docs[0], *docs[1]]) if docs[0].get(k) != docs[1].get(k)]
            part.lines.append(f"written in another way, or keys that yamlboard does not read: {_listed(keys[:NAMED])}" if keys else
                              "only its comments or its layout")
        return part if part.lines else None
    if old.rights and not new.rights:
        part.first.append(f"**every reader will see it**: its `rights` ({_listed(old.rights)}) are taken out")
    elif old.rights != new.rights:
        part.first.append(f"**who may read it** changes: `rights` {_listed(old.rights) or 'none'} → {_listed(new.rights)}")
    if gone := [v for v in old.reader_values if v not in new.reader_values]:
        part.first.append(f"**row-level security**: it no longer uses {_listed(f':reader_{v}' for v in gone)}")
    if (old.datasource, old.sources) != (new.datasource, new.sources):
        names = [sorted({s.datasource for s in r.sources.values()} or {r.datasource}) for r in (old, new)]
        part.first.append(f"**what it reads** changes: {_listed(names[0])} → {_listed(names[1])}" if names[0] != names[1] else
                          "**what it reads** changes: its `sources`")
    if listed := [x.name for x in new.searched if choices_of(old).get((type(x).__name__, x.name)) != x.choices]:
        part.first.append(f"**what people can read** changes: the list they choose {_listed(listed)} from, by its `choices`")
    if old.alerts != new.alerts:
        part.first.append("**its alerts**, or who gets them, change")
    if _queries(old) != _queries(new):
        part.first += [_SEVERAL] * _several(new) + [_RETURN] * _returns(new)
    if same_file:
        part.lines.append("through a snippet or the shared sources: its own file is the same")
        return part
    for what, key in (("parameters", "parameters"), ("fields", "fields")):
        part.lines += _items(what, *({i["name"]: i for i in side[key]} for side in (before, after)))
    told = {"rights", "datasource", "sources", "alerts", "parameters", "fields", "sql"}
    part.lines += _differences(*({k: v for k, v in side.items() if k not in told} for side in (before, after)))
    texts = [_lines(d) for d in docs]
    if texts[0] == texts[1] and docs[0].get("sql") != docs[1].get("sql"):
        part.lines.append("its SQL: only the line breaks at its end")
    if texts[0] != texts[1] and max(map(len, texts)) > LINES:
        part.lines.append(f"**its SQL**, not shown here: it is over {LINES:,} lines")
    elif texts[0] != texts[1]:
        part.sql = block(line for line in list(difflib.unified_diff(*texts, lineterm="", n=2))[2:])
    elif old.sql.rstrip("\n") != new.sql.rstrip("\n"):
        part.lines.append("its SQL, through a snippet")
    return part


def _queries(r: Report) -> list[str]:
    return [sql for sql, _ in queries(r)]


_SEVERAL = "**it is not one query**: it holds several statements, or closes a parenthesis that it did not open. `yamlboard check` refuses it"


def _several(r: Report) -> bool:
    """Whatever their databases are, which nothing here says."""
    asked = queries(r)
    return sum(len(sql) for sql, _ in asked) <= LONG and any(
        all((p := one_statement.problem(sql, d)) is not None and p.certain for d in (("duckdb",) if name is None else one_statement.READINGS))
        for sql, name in asked)


_RETURN = ("**a carriage return in its SQL** (`\\u000d` below): PostgreSQL and DuckDB end a `--` comment there, so what follows it on the "
           "line applies")


def _returns(r: Report) -> bool:
    return any(re.search(r"\r(?!\n)", sql) for sql in _queries(r))


def _lines(doc: Mapping[Any, Any]) -> list[str]:
    """The lines of a query. Python's own ``splitlines`` also cuts at characters that end a ``--`` comment in no database: what follows one
    would be read as a condition that applies. A lone carriage return ends one in some only: ``_RETURN`` says it."""
    return str(doc.get("sql") or "").rstrip("\n").split("\n")


def _new(r: Report, side: Side) -> Part:
    part = Part(f"{code(r.id)}, new", lines=[f"file: {code(r.path)}", f"title: {code(r.title)}", f"fields: {_listed(f.name for f in r.fields[:30])}"])
    part.first.append(f"a new report, for {'the holders of ' + _listed(r.rights) if r.rights else '**every reader**'}, on "
                      f"{_listed(sorted({s.datasource for s in r.sources.values()} or {r.datasource}))}")
    if r.alerts:
        part.first.append("**it has alerts**")
    if r.searched:
        part.first.append(f"it has lists to choose from, which show what they read: {_listed(x.name for x in r.searched)}")
    part.first += [_SEVERAL] * _several(r) + [_RETURN] * _returns(r)
    lines = _lines(side.doc(r.path))
    if len(lines) > LINES:
        part.lines.append(f"**its SQL** is over {LINES:,} lines: only the first {LINES:,} are shown here")
    part.sql = block(f"+{line}" for line in lines[:LINES])
    return part


def _drawn(d: Dashboard) -> list[Any]:
    """Its charts with what their view files say."""
    return [(c.report, c.title, c.width, c.height, c.view, bool(c.error)) for c in d.cells]


def _dashboards(was: Side, now: Side) -> list[str]:
    out = []
    for path, d in now.dashboards.items():
        old = was.dashboards.get(path)
        texts = [json.loads(side.texts[path]) if x else None for side, x in ((was, old), (now, d))]
        said = dashboard_changes(*texts) if texts[0] != texts[1] else [] if _drawn(old) == _drawn(d) else ["its charts, through a view file"]
        # a chart left on a report that is gone, by this change of either
        lost = {c.report for c in d.cells if c.report in was.reports and c.report not in now.reports
                and was.reports[c.report].path not in now.unread}
        if lost:
            said.append(f"**charts of a report that is gone**: {_listed(sorted(lost))}")
        if said:
            out.append(f"{code(path, 200)}: {'; '.join(said)}")
    return out + [f"{code(path, 200)}: taken out" for path in was.dashboards if path not in now.dashboards and path not in now.unread]


def _compared(was: Side, now: Side, others: list[str], until: float) -> str:
    """The whole text. ``others``: files changed outside of the reports, or beside them, which say more than their diff."""
    parts, through = [], []
    for id, new in now.reports.items():
        _in_time(until)
        old = was.reports.get(id)
        part = _new(new, now) if old is None else _report(old, new, was, now)
        if part and part.lines and part.lines[-1].startswith("through a snippet") and not part.first:
            through.append(id)
        elif part:
            parts.append(part)
    unread = {rel: why for rel, why in now.unread.items() if was.versions.get(rel) != now.versions.get(rel) or rel not in was.unread}
    broken = {rel: why for rel, why in was.unread.items() if rel not in now.unread and was.versions.get(rel) != now.versions.get(rel)}
    gone = [r for id, r in was.reports.items() if id not in now.reports and r.path not in now.unread]
    first = [*others, *(f"{p.title}: {line}" for p in parts for line in p.first)]
    out = []
    if first:
        out.append("**Look at these first**\n\n" + "\n".join(f"- {line}" for line in first))
    if unread or broken:
        out.append("**Not compared**\n\n" + "\n".join(
            [f"- {code(rel, 200)}: {why}" for rel, why in unread.items()] +
            [f"- {code(rel, 200)}, before this change: {why}" for rel, why in broken.items()]))
    if gone:
        out.append(f"**Reports taken out{', or moved to a file that is not compared' if unread else ''}**: {_listed(r.id for r in gone[:NAMED])}" + _more(len(gone)))
    if through:
        out.append(f"**Reports that change through a snippet or the shared sources**: {_listed(through[:NAMED])}" + _more(len(through)))
    if boards := _dashboards(was, now):
        out.append("**Dashboards**\n\n" + "\n".join(f"- {line}" for line in boards[:5 * NAMED]) + (
            f"\n- and {len(boards) - 5 * NAMED} more" if len(boards) > 5 * NAMED else ""))
    if not out and not parts:
        return ""
    return _within(out, parts)


def _more(n: int) -> str:
    return f", and {n - NAMED} more" if n > NAMED else ""


def _within(out: list[str], parts: list[Part]) -> str:
    """At most ``MOST`` characters: the longest SQL is left out first, then the last reports."""
    def text(p: Part) -> str:
        lines = "\n".join(f"- {line}" for line in p.lines)
        return "\n\n".join([f"#### {p.title}", *filter(None, [lines, p.sql])])

    parts = [p for p in parts if p.lines or p.sql]  # the others are told whole at the top
    left = MOST - 500
    head = "\n\n".join([f"{MARK}\n### What this changes in the reports", *out])
    if len(head) > left // 2:
        head = head[:left // 2].rsplit("\n", 1)[0] + "\n\nThis list is cut: it is too long for a comment."
    left -= len(head)
    cut = 0
    size = sum(len(text(p)) + 2 for p in parts)
    for p in sorted(parts, key=lambda p: -len(p.sql)):
        if size <= left or not p.sql:
            break
        size -= len(p.sql) + 2
        p.sql, cut = "", cut + 1
    texts = [text(p) for p in parts]
    while texts and size > left:
        size -= len(texts.pop()) + 2
    notes = [f"The SQL of {cut} report(s) is left out: this text would be too long."] * bool(cut) + [
        f"{len(parts) - len(texts)} more report(s) change: this text would be too long."] * (len(texts) < len(parts))
    return "\n\n".join([head, *texts, *notes]) + "\n"


def _others(root: Path, base: str, prefix: str) -> list[str]:
    """What else changed that a reviewer of reports should know, by the files' names."""
    changed = _names(root, "diff", "--name-only", "--no-renames", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none", "-z", base,
                     "HEAD")
    out = [f"{code(n, 200)} changes: it is what runs in CI, with its secrets" for n in changed if _CI.fullmatch(n)]
    for n in changed:
        rel = n.removeprefix(prefix) if n.startswith(prefix) else ""
        if why := _SETTINGS.get(rel):
            out.append(f"{code(n, 200)} changes: {why}")
        elif rel in THEME_FILES:
            out.append(f"{code(n, 200)} changes: the board's look")
    def unfollowed(commit: str) -> dict[str, str]:
        kinds = {"120000": "a link to another file", "160000": "another repository (a submodule)"}
        found = (e.partition("\t") for e in _names(root, "ls-tree", "-r", "-z", "--full-tree", commit, "--", *([prefix] if prefix else [])))
        return {name: kinds[about[:6]] for about, _, name in found if about[:6] in kinds and name in changed}

    before, after = unfollowed(base), unfollowed("HEAD")
    return out + [f"{code(n, 200)} is {what}: it is not read here" for n, what in after.items()] + [
        f"{code(n, 200)} was {what}, which is not read here" for n, what in before.items() if n not in after]


def text(folder: str | Path, since: str) -> str:
    """What changes in the reports ``folder`` from where this branch left ``since``, in Markdown; empty: nothing."""
    here = Path(folder)
    try:
        if not here.is_dir():
            raise ChangesError(f"{folder} is not a folder")
        top, prefix = git(here, "rev-parse", "--show-toplevel", "--show-prefix").decode("utf-8", "surrogateescape").split("\n")[:2]
        root = Path(top)
        try:
            commit = git(root, "rev-parse", "--verify", "--end-of-options", f"{since}^{{commit}}").decode().strip()
            base = git(root, "merge-base", commit, "HEAD").decode().strip()
        except HistoryError:
            raise ChangesError(f"this copy of the repository does not hold {since}, or where the branch left it: fetch the whole history "
                               "(fetch-depth: 0 in actions/checkout, GIT_DEPTH: 0 on GitLab)") from None
        until = time.monotonic() + BUDGET
        return _compared(_side(root, base, prefix, until), _side(root, "HEAD", prefix, until), _others(root, base, prefix), until)
    except HistoryError as e:
        raise ChangesError(str(e)) from None
