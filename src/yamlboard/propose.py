"""What a proposal says and may hold (docs/design/propose.md): which files, the words of the request, how many an hour.

What people type is text, never a command: GitLab obeys a line that starts with ``/merge``, both services obey ``[skip ci]``,
``@name`` and ``Closes #12``. The request's own words are in English, as a log is. Pure: no Streamlit here.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any

from yamlboard import discover, editing, json_edit, kept_dashboards, one_statement
from yamlboard.forge import PREFIX
from yamlboard.names import ACCESS_FILES, BOARD_FILES, CHANNELS_FILE, DATASOURCES_FILE, THEME_FILES
from yamlboard.schema import Report
from yamlboard.snippets import FOLDER as SNIPPETS

NEVER = {Path(n).stem for n in (DATASOURCES_FILE, *ACCESS_FILES, CHANNELS_FILE, *THEME_FILES, *BOARD_FILES)}
A_BOARD, A_PERSON = 20, 5  # proposals an hour, from one board and from one person: choices, not measurements
ASKS_A_BOARD, ASKS_A_PERSON = 200, 30  # openings and tries an hour, each about 4 to 8 calls with the one token: GitHub takes 5,000 an hour
WHY = 500  # characters
TEXT = 100_000  # characters of a report: 0.7 s to load at worst (Python 3.13, one machine, 2026-12-30), several times a click
# Controls, and the marks that make a text read in another order than it is written
_UNSEEN = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ud800-\udfff]+")


def path_of(report: Report, reports: Path, folder: str) -> str:
    """The report's file in the repository, whose ``folder`` holds the ``reports``. ``ValueError``: it is not to be proposed."""
    rel = Path(report.path).absolute().relative_to(reports.absolute())
    if rel.suffix not in (".yml", ".yaml") or rel.parts[0] == SNIPPETS or (len(rel.parts) == 1 and rel.stem in NEVER):
        raise ValueError(f"{rel}: only reports and dashboards are proposed")
    return _path(rel, reports, folder)


def dashboard_path(file: str, dashboards: Path, folder: str) -> str:
    """The same for a dashboard's ``file``, from the ``dashboards`` directory of the reports."""
    if Path(file).suffix != ".json":
        raise ValueError(f"{file}: only reports and dashboards are proposed")
    return _path(Path(dashboards.name, file), dashboards.parent, folder)


def _path(rel: Path, reports: Path, folder: str) -> str:
    if any(p.startswith(".") for p in rel.parts):  # `..` too
        raise ValueError(f"{rel}: a hidden file, or one of another folder")
    here = reports
    for part in rel.parts:
        here = here / part
        if here.is_symlink():
            raise ValueError(f"{rel}: a link to another file")
    return "/".join([*filter(None, [folder]), *rel.parts])


def _stem(name: str) -> str:
    return f"{PREFIX}{discover._slug(name)[:60]}-{hashlib.sha256(name.encode()).hexdigest()[:6]}"


def branch_for(name: str) -> tuple[str, str]:
    """A new branch for a proposal on ``name``, a report's id or a dashboard's file, and the proposal's number, which the audit trail keeps with the person."""
    number = uuid.uuid4().hex[:8]
    return f"{_stem(name)}-{number}", number


def is_on(branch: str, name: str) -> bool:
    """``branch`` is a proposal on ``name``."""
    return re.fullmatch(rf"{re.escape(_stem(name))}-[0-9a-f]{{8}}", branch) is not None


def plain(text: str, most: int = WHY) -> str:
    """``text`` on one line, without what does not show."""
    text = " ".join(_UNSEEN.sub(" ", text).split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def inert(text: str, most: int = WHY) -> str:
    """``text`` for a title or a commit, where a code block cannot hold it: no command, no mention, no link to an issue."""
    text = plain(text, most).replace("[", "(").replace("]", ")").replace("`", "'").replace("<", "(").replace(">", ")")
    text = re.sub(r"([@#!])(?=\w)", r"\1 ", text).replace("://", ": //")
    text = re.sub(r"(?i)\b(www)\.(?=\w)", r"\1. ", text)
    # GH-12, ABC-123: a link to an issue, here or in another tracker. The other hyphen reads the same, and is none
    return re.sub(r"(?<=[A-Za-z_])(\w*)-(?=\d)", "\\1\u2011", text).lstrip("/ ")


def shown_name(name: str) -> str:
    """A person's name as the request shows it; empty when there is only an email address."""
    return "" if "@" in name else inert(name, 80)


def title(report: str, why: str) -> str:
    """The title of the request and of its commit: a merge often keeps no other, and it is what a report's history shows."""
    return inert(f"{inert(report, 60)}: {inert(why)}", 120)


def commit_message(report: str, why: str, number: str) -> str:
    return f"{title(report, why)}\n\nWhy: {inert(why)}\n\nProposed from the board, proposal {number}."


def choices_of(report: Report) -> dict[tuple[str, str], Any]:
    """The lists people choose from, by what they are of."""
    return {(type(x).__name__, x.name): x.choices for x in report.searched}


def changes(before: Report, after: Report) -> list[str]:
    """What the change touches, and first what can do more than change the report's look."""
    gone = [f"`:reader_{inert(v, 60)}`" for v in before.reader_values if v not in after.reader_values]
    links = [{f.name: f.link for f in r.fields if f.link} for r in (before, after)]
    out = [
        (before.rights != after.rights, "**who may read the report** (`rights`)"),
        (bool(gone), f"**row-level security**: the query no longer uses {', '.join(gone)}"),
        ((before.datasource, before.sources) != (after.datasource, after.sources), "**what it reads** (`datasource` or `sources`)"),
        (before.sql != after.sql, "**the SQL query**"),
        (choices_of(before) != choices_of(after), "**the lists people choose from** (`choices`), which show them what they read"),
        (before.alerts != after.alerts, "**alerts**, and who gets them"),
        (before.tests != after.tests, "**data tests**, which `yamlboard test` runs"),
        (links[0] != links[1], "**links** to other pages"),
    ]
    told = {"rights", "datasource", "sources", "sql", "alerts", "tests", "path", "folder"}
    also = [n for n in type(after).model_fields if n not in told and getattr(before, n) != getattr(after, n)]
    return [text for changed, text in out if changed] + ([f"other keys: {', '.join(f'`{n}`' for n in also)}"] if also else [])


LONG = 1_000_000  # characters of a report's queries together, snippets included, that are looked at: 0.3 to 1 s, by the database (Python 3.13, one machine, 2026-12-31)
NOT_TOLD = ("**whether the SQL is one query cannot be told**: look for a `;`, a parenthesis closed too early, and quotes or comments that hide one. "
            "`yamlboard check` says more")


def queries(report: Report) -> list[tuple[str, str | None]]:
    """What the report sends to a database, each with its datasource; None: the DuckDB that joins the report's sources."""
    own = None if report.sources else report.datasource
    return [(report.sql, own), *((s.sql, s.datasource) for s in report.sources.values() if s.sql),
            *((x.choices.sql, x.choices.datasource or own) for x in report.searched if x.choices.sql),
            *((t.expression, own) for t in report.tests if t.expression)]


def one_query(report: Report, database: Callable[[str], str | None]) -> bool | None:
    """Whether each of its queries stays in the parentheses it is placed in (``one_statement``), as ``yamlboard check`` asks; None: it
    cannot be told. ``database``: the kind of a datasource."""
    asked = queries(report)
    if sum(len(sql) for sql, _ in asked) > LONG:  # the board waits, at each click
        return None
    found = [one_statement.problem(sql, "duckdb" if name is None else database(name)) for sql, name in asked]
    return False if any(p is not None and p.certain for p in found) else None if any(p is not None for p in found) else True


def dashboard_changes(before: Mapping[str, Any] | None, after: Mapping[str, Any]) -> list[str]:
    """What the change does to a dashboard, by its JSON; ``before`` None: a new one."""
    def cells(doc: Mapping[str, Any]) -> list[str]:
        return [json.dumps(c, sort_keys=True) for c in doc.get("cells") or []]

    if before is None:
        return [f"a new dashboard, charts: {len(cells(after))}"]
    was, now = cells(before), cells(after)
    new, gone = sum((Counter(now) - Counter(was)).values()), sum((Counter(was) - Counter(now)).values())
    both = min(new, gone)
    out = [f"charts {what}: {n}" for what, n in (("changed or replaced", both), ("added", new - both), ("taken out", gone - both)) if n]
    if not out and was != now:
        out.append("the order of the charts")
    keys = [k for k in {**before, **after} if k != "cells" and before.get(k) != after.get(k)]
    return out + ([f"other keys: {', '.join(f'`{inert(k, 40)}`' for k in keys)}"] if keys else [])


def dashboard_text(text: str, shown: str, before: str, hidden: Collection[str | None], fields: Collection[str], places: Collection[int]) -> str:
    """The file ``text`` with what its author changed: from ``before``, as the page writes the dashboard untouched, to ``shown``. What they
    were not told of (``places`` of its charts, ``fields``) stays, and so does every line that does not change."""
    old, was, now = json.loads(text), json.loads(before), json.loads(shown)
    theirs = [c for i, c in enumerate(old["cells"]) if i not in places]
    cells = []
    for cell in now["cells"]:
        at = next((i for i, c in enumerate(was["cells"]) if c == cell), None)
        if at is None:
            cells.append(cell)
        else:  # untouched: as the file writes it, not as the page does
            was["cells"].pop(at)
            cells.append(theirs.pop(at))
    doc = {k: v for k, v in old.items() if k not in was or k in now}
    for key in now:
        if key == "grid":
            grid = {**(old.get("grid") or {}), **{k: v for k, v in now["grid"].items() if was["grid"].get(k) != v}}
            if grid:
                doc["grid"] = grid
        elif key == "cells":
            doc["cells"] = cells
        elif was.get(key) != now[key]:
            doc[key] = now[key]
    return json_edit.rewrite(text, json.loads(kept_dashboards.with_hidden(json.dumps(doc), text, hidden, fields, places)))


def body(path: str, why: str, name: str, number: str, look: list[str], branch: str, protected: bool, audited: bool) -> str:
    """The request's description. ``name``: the person's, or empty to say none."""
    who = f"Proposed by `{shown_name(name)}`, signed in to the board." if shown_name(name) else "Proposed by a person who uses the board."
    out = [who, ("**This request was opened with the board's account, not with this person's.** "
                 "If you are this person, ask somebody else to approve it.")]
    if not protected:
        out.append(f"**Warning: the branch `{inert(branch, 100)}` is not known to be protected.** The board's account may be able to write to "
                   "it with no review. Protect it, and ask for a review.")
    out.append(f"What changes in `{path.replace('`', '')}`:\n\n" + "\n".join(f"- {x}" for x in look or ["comments or layout only"]))
    # In a block, and never at the start of a line: neither service then reads a command, a name or an issue in it
    out.append(f"Why, in this person's words:\n\n~~~text\nWhy: {plain(why).replace('~~~', '~ ~ ~')}\n~~~")
    out.append(f"Proposal {number}" + (", which the board's audit trail records with the person." if audited else "."))
    return "\n\n".join(out) + "\n"


def file_bytes(text: str, old: bytes) -> bytes:
    """``text`` as the file has it: its byte order mark and its line ends."""
    return editing.as_written(text, old.decode("utf-8")).encode("utf-8")


class Quota:
    """How many proposals this board sends in an hour, and each person. In this process's memory: each replica counts its own."""

    def most(self) -> tuple[int, int]:
        return A_BOARD, A_PERSON

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._sent: dict[str, tuple[float, str]] = {}  # by branch: a second try is the same proposal
        self._lock, self._clock = threading.Lock(), clock

    def take(self, branch: str, person: str) -> bool:
        """Whether ``person`` may send the proposal ``branch`` now; it then counts."""
        with self._lock:
            now = self._clock()
            self._sent = {b: s for b, s in self._sent.items() if now - s[0] < 3600}
            if branch in self._sent:
                return True
            board, each = self.most()
            if len(self._sent) >= board or sum(p == person for _, p in self._sent.values()) >= each:
                return False
            self._sent[branch] = (now, person)
            return True


class Asks(Quota):
    """The same for what asks the service: a proposal opened, and each try to send one."""

    def most(self) -> tuple[int, int]:
        return ASKS_A_BOARD, ASKS_A_PERSON


ASKS = Asks()
QUOTA = Quota()
