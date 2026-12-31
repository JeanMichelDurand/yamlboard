"""*Propose a change* on a report's page (``yamlboard run --propose``): what the report editor asks when it does not write files.

The file comes from the repository's main branch, and goes back to it as a pull or merge request (``forge``). On a board with
access rules nothing here runs SQL: the board's account reads more than the person may.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any, TypeVar

import streamlit as st

from yamlboard import access, audit, board, dashboards, editing, embedding, forge, propose, yaml_text
from yamlboard.dashboards import Dashboard
from yamlboard.engine import url_dialect
from yamlboard.forge import ForgeError
from yamlboard.i18n import tr
from yamlboard.names import PROPOSE_VAR, RULED_VAR
from yamlboard.schema import SHARED, Report, ReportError, parse_report
from yamlboard.snippets import Shared
from yamlboard.store import SHARERS, StoreError

log = logging.getLogger("yamlboard")
T = TypeVar("T")


class Refused(Exception):
    """Not proposed, or not opened: the message is for the person."""


def enabled() -> bool:
    """This session's person may propose. Asked again each time the dialog runs, which goes without the page's own check."""
    if not os.environ.get(PROPOSE_VAR) or embedding.framed() or board.reports_dir() is None:
        return False
    held = board.held_rights()
    if held is access.REFUSED:
        return False
    if held is None:  # nobody signs in: this machine only (cli._run), unless there were rules when it started
        return not os.environ.get(RULED_VAR)
    return board.profile() in SHARERS


def runs_sql() -> bool:
    """A test query goes around the reports' rights and row-level security: only where there are none."""
    return board.held_rights() is None


def _here(report: Report) -> bool:
    """The board offers this person this report now."""
    found = board.workspace().reports.get(report.id)
    return found is not None and found.own == report.own


def _words(e: ForgeError) -> str:
    """What the person can do. What the service said is in the log only."""
    return {
        "refused": tr("the board's account is refused, or its token has expired. Tell the person who runs the board"),
        "missing": tr("its file is not on the main branch under this name: it was renamed, moved or deleted. Ask the people who keep the reports"),
        "taken": tr("another dashboard took its file name meanwhile: give it another title"),
        "wait": tr("the service asks to wait: try again in {n} seconds", n=e.wait),
        "unreachable": tr("the service does not answer: try again in a moment"),
    }.get(e.kind, tr("the service did not accept it. Tell the person who runs the board: its log says why"))


def too_much(text: str) -> str | None:
    """Why ``text`` is not even loaded: a few lines of YAML can hold millions of values, and one person's draft would stop the board."""
    if yaml_text.too_much(text, propose.TEXT) is None:
        return None
    return tr("the file is too long to be proposed, or holds too many values: at most {n} characters, and {m} values once its YAML aliases "
              "(`*name`) are replaced", n=f"{propose.TEXT:,}", m=f"{yaml_text.NODES:,}")


def _ask() -> None:
    """One more opening or try, which all go to the service with the board's one token."""
    who = board.person()
    if not propose.ASKS.take(uuid.uuid4().hex, f"{who.issuer} {who.subject}"):
        raise Refused(tr("too many tries in the last hour: try again later"))


def shared() -> Shared:
    """``board.shared()`` for a draft: a few lines of snippets that call each other in many sources would hold the board for minutes."""
    out = copy.copy(board.shared())
    out.most = propose.LONG
    return out


def _parsed(text: str) -> Report | None:
    if too_much(text):
        return None
    try:
        return parse_report(text, "report", shared())
    except ReportError:
        return None


def _theirs(data: bytes, report: Report) -> tuple[str, Report]:
    """The text on the main branch, when it is this report and this person may see it there too. One answer for every other case: which one
    it is would tell of a report they may not see."""
    no = Refused(tr("the version on the main branch cannot be opened from here. Ask the people who keep the reports"))
    try:
        text = data.decode("utf-8").removeprefix(editing.BOM).replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise no from None
    there = _parsed(text)
    if there is None or there.id != report.id or not access.can_see(there.rights, board.held_rights()):
        raise no
    return text, there


def _start(name: str, path: Callable[[str], str], check: Callable[[bytes], T]) -> tuple[T, dict[str, Any]]:
    """A file as the main branch has it, once ``check`` let this person see it, and what ``_send`` needs."""
    target = forge.from_env()
    if target is None or not enabled():
        raise Refused(tr("this board does not take proposals from you"))
    try:
        file = path(target.folder)
    except ValueError as e:
        log.warning("no proposal: %s", e)
        raise Refused(tr("this file cannot be proposed from here")) from None
    _ask()
    service = forge.forge(target)
    try:
        main = service.main()
        data, _ = service.read(file, main.commit)
        found = check(data)
        others = _others(service, name)
    except ForgeError as e:
        log.warning("no proposal on %s: %s", name, e)
        raise Refused(_words(e)) from None
    head, number = propose.branch_for(name)
    return found, {"name": name, "path": file, "commit": main.commit, "data": data, "branch": main.branch, "public": main.public,
                   "repository": target.repository, "others": others, "newer": False, "head": head, "number": number, "why": "", "sent": None}


def _others(service: forge.Forge, name: str) -> list[tuple[str, str]]:
    try:
        return [(r.number, r.url) for r in service.requests() if propose.is_on(r.branch, name)]
    except ForgeError as e:  # good to know, not needed
        log.warning("the open proposals: %s", e)
        return []


def opened(report: Report) -> tuple[str, dict[str, Any]]:
    """The report's text on the main branch, and what ``send`` needs. ``Refused`` says why not."""
    if not _here(report):
        raise Refused(tr("this board does not take proposals from you"))
    (text, there), p = _start(report.id, lambda folder: propose.path_of(report, board.reports_dir(), folder), lambda data: _theirs(data, report))
    place = {"path", "folder"}  # not of the text
    return text, p | {"newer": there.model_dump(exclude=place) != report.own.model_dump(exclude=place)}


def about(p: Mapping[str, Any]) -> None:
    """At the top of the dialog: which version is changed, and what is already proposed."""
    st.caption(tr("`{file}`, as it is on the branch `{branch}` of `{repository}`. *Propose* asks for a review: nothing changes on the board "
                  "before it is accepted.", file=p["path"], branch=p["branch"], repository=p["repository"]))
    if p["newer"]:
        st.info(tr("This is not the version the board shows: you are changing the one on the branch `{branch}`.", branch=p["branch"]),
                icon=":material/history:")
    if p["others"]:
        st.info(tr("A change is already proposed here: {links}. You can still propose yours.",
                   links=", ".join(f"[{n}]({url})" for n, url in p["others"])), icon=":material/call_split:")


def ask_why(p: dict[str, Any]) -> None:
    name = propose.shown_name(board.person().name)
    p["why"] = st.text_input(tr("Why this change?"), value=p["why"], max_chars=propose.WHY, key="yb:edit_why",
                             placeholder=tr("For example: Finance needs the amounts without tax"))
    if p["public"]:
        st.caption(tr(":material/public: `{repository}` is public: everyone can read your change and this sentence. Your name is not given.",
                      repository=p["repository"]))
    elif name:
        st.caption(tr("Everyone who can read `{repository}` will see your change, this sentence and your name, {name}.",
                      repository=p["repository"], name=name))
    else:
        st.caption(tr("Everyone who can read `{repository}` will see your change and this sentence.", repository=p["repository"]))


def problem(text: str, written: str) -> list[str]:
    """A mistake in the draft, without what it would tell of the board's other files: the names of its snippets, and what those and the
    shared sources read. ``written``: what the person has read or typed, whose names are no news."""
    if runs_sql():
        return [text]
    def told(name: str) -> bool:
        return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", written) is not None

    text = re.sub(r" \(known: [^)]*\)", "", text)
    if m := re.search(r"uses undeclared parameters: (.*)", text):
        names = m[1].split(", ")
        shown = [n for n in names if told(n)]
        out = [text[:m.start(1)] + ", ".join(shown)] if shown else []
        return out + ([unsaid()] if len(shown) < len(names) else [])
    inside = re.search(r"snippets[/\\]", text) or not all(map(told, re.findall(r"(?:\bsources\.|:)([A-Za-z_]\w*)", text)))
    return [unsaid()] if inside else [text]


def unsaid() -> str:
    return tr("sql: a shared snippet or source that this report uses needs an argument or a parameter that it does not give. Its text is not "
              "shown here: ask the people who keep the reports")


def _send(p: dict[str, Any], data: bytes, look: Callable[[], list[str]], check: Callable[[bytes], object], new: bool = False,
          **about: Any) -> None:
    """Open the request that puts ``data`` in the file; its address is then in ``p["sent"]``. ``Refused`` says why not: what was typed is
    still there, and a second try goes on from where this one stopped. ``check``: this person may still see the file."""
    target = forge.from_env()
    if target is None or not enabled():
        raise Refused(tr("this board does not take proposals from you"))
    if not propose.plain(p["why"]):
        raise Refused(tr("say why in a sentence: the people who review it will ask"))
    if len(data) > forge.MAX_FILE:
        raise Refused(tr("the file is too large"))
    _ask()
    who = board.person()
    if not propose.QUOTA.take(p["head"], f"{who.issuer} {who.subject}"):
        raise Refused(tr("too many proposals in the last hour: try again later"))
    service = forge.forge(target)

    def go() -> forge.Request:
        main = service.main()
        if not new:
            check(service.read(p["path"], main.commit)[0])  # their rights there may have changed since it was opened
        name = Path(p["path"]).stem if new else p["name"]
        return service.propose(main, p["commit"] or main.commit, p["head"], p["path"], data, propose.commit_message(name, p["why"], p["number"]),
                               propose.title(name, p["why"]),
                               propose.body(p["path"], p["why"], "" if main.public else who.name, p["number"], look(), main.branch,
                                            main.protected, audit.active()), new)

    try:
        made = board.asked("propose", go, proposal=p["number"], own=None, **about)
    except ForgeError as e:
        log.warning("proposal %s on %s: %s", p["number"], p["name"], e)
        raise Refused(_words(e)) from None
    except StoreError as e:  # the audit trail cannot be written
        raise Refused(str(e)) from None
    p["sent"] = (made.number, made.url)


def _uses_shared(draft: str) -> bool:
    """It takes a text of the board's other files: a snippet, or the shared sources."""
    alone = shared()
    alone.clear()
    try:
        parse_report(draft, "report", alone)
    except ReportError:
        return True
    return yaml_text.load(draft).get("sources") == SHARED


def _one_query(report: Report, draft: str) -> bool | None:
    """``propose.one_query``, on this board's datasources. Not told either when ``draft`` uses a shared text that this person may not
    read: refused or not, for a query written around it, would tell what it holds letter by letter."""
    if not runs_sql() and _uses_shared(draft):
        return None
    urls = board.workspace().datasources

    def database(name: str) -> str | None:
        url = urls.get(name)
        found = url_dialect(url) if isinstance(url, str) else None
        return found.name if found else None

    return propose.one_query(report, database)


def several(report: Report, draft: str) -> list[str]:
    """What is wrong when the report, whose text is ``draft``, is surely not one query. It names no source."""
    return [tr("sql: a report is one query. This one holds several statements, or closes a parenthesis that it did not open")
            ] if _one_query(report, draft) is False else []


def send(draft: str, after: Report, report: Report, p: dict[str, Any]) -> None:
    """Propose ``draft``, the text of the report ``after``."""
    if after.id != report.id:
        raise Refused(tr("the `id` of a report cannot be changed here"))
    if why := several(after, draft):
        raise Refused(why[0])

    def look() -> list[str]:
        before = _parsed(p["data"].decode("utf-8-sig")) or report
        unsure = propose.queries(before) != propose.queries(after) and _one_query(after, draft) is None
        return [propose.NOT_TOLD] * unsure + propose.changes(before, after)

    _send(p, propose.file_bytes(draft, p["data"]), look, lambda data: _theirs(data, report), report=report.id)


# --- dashboards -------------------------------------------------------------------------------------------------------

def _resolved(d: Dashboard) -> Dashboard:
    """``d`` with what its view files say, as the board's own dashboards were read with them: a page reads no file of the folder by
    itself. A chart whose view file none of them uses is on no report, as nothing says which."""
    known = {(b.folder, c.raw["view"], "report" in c.raw): c for b in board.dashboard_files()[0] for c in b.cells
             if not c.error and isinstance(c.raw, dict) and isinstance(c.raw.get("view"), str)}

    def cell(c: dashboards.Cell) -> dashboards.Cell:
        if not isinstance(c.raw, dict) or not isinstance(path := c.raw.get("view"), str):
            return c
        rid = c.raw.get("report")
        held = known.get((d.folder, path, False)) or (known.get((d.folder, path, True)) if rid else None)
        if held is None:
            return replace(c, report=None)
        return replace(c, report=rid or held.report, view=held.view, settings=dashboards.read_settings(c.raw.get("settings")), error=None)

    return replace(d, cells=[cell(c) for c in d.cells])

def _seen(data: bytes, d: Dashboard) -> tuple[Dashboard, frozenset[str | None]]:
    """The dashboard ``d`` as its file is on the main branch, and what its charts read that this person is not told of: reports they may not
    see, and those the board does not know, as nothing says who may."""
    try:
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
        there = _resolved(replace(dashboards.load(text, None, PurePosixPath(d.file).stem, d.folder), file=d.file))
    except (UnicodeDecodeError, dashboards.DashboardError):
        there = None
    hidden = frozenset(c.report for c in there.cells if c.report not in board.workspace().reports) if there else frozenset()
    if there is None or all(c.report in hidden for c in there.cells):
        raise Refused(tr("the version on the main branch cannot be opened from here. Ask the people who keep the reports"))
    return there, hidden


def opened_dashboard(d: Dashboard) -> tuple[Dashboard, frozenset[str | None], dict[str, Any]]:
    folder = board.dashboards_dir()
    (there, hidden), p = _start(f"dashboard {d.file}", lambda top: propose.dashboard_path(d.file, folder, top), lambda data: _seen(data, d))
    return there, hidden, p | {"newer": there.sig != d.sig}


def new_dashboard() -> dict[str, Any]:
    """What ``send_dashboard`` needs for a dashboard that is in no file. ``Refused`` says why not."""
    target = forge.from_env()
    if target is None or not enabled():
        raise Refused(tr("this board does not take proposals from you"))
    _ask()
    try:
        main = forge.forge(target).main()
    except ForgeError as e:
        log.warning("no proposal of a dashboard: %s", e)
        raise Refused(_words(e)) from None
    head, number = propose.branch_for("new dashboard")
    return {"name": "new dashboard", "path": "", "commit": "", "data": b"", "branch": main.branch, "public": main.public,
            "repository": target.repository, "others": [], "newer": False, "head": head, "number": number, "why": "", "sent": None}


def send_dashboard(shown: str, untouched: str, d: Dashboard, hidden: Collection[str | None], fields: Collection[str], p: dict[str, Any]) -> None:
    """Propose the dashboard as the page writes it: over the file ``d`` was read from, with the charts this person was not shown, or in a
    new file."""
    doc = json.loads(shown)
    named = {c.report for c in _resolved(replace(dashboards.load(shown), folder=d.folder if d else "")).cells}
    if not named <= set(board.workspace().reports):  # a right that went away since
        raise Refused(tr("it has a chart of a report you may not open any more"))
    if p["name"] == "new dashboard":
        p["path"] = p["path"] or _new_path(doc["name"])
        _send(p, shown.encode(), lambda: propose.dashboard_changes(None, doc), lambda _: None, True, dashboard=doc["name"])
        return
    text = p["data"].decode("utf-8-sig").replace("\r\n", "\n")
    places = {i for i, c in enumerate(d.cells) if c.report in hidden}
    after = propose.dashboard_text(text, shown, untouched, hidden, fields, places)
    _send(p, propose.file_bytes(after, p["data"]), lambda: propose.dashboard_changes(json.loads(text), json.loads(after)),
          lambda data: _seen(data, d), dashboard=d.name)


def _new_path(name: str) -> str:
    """A file for a new dashboard, whose name no other has on the main branch."""
    _ask()
    target = forge.from_env()
    folder, service = board.dashboards_dir(), forge.forge(target)
    taken: list[str] = []
    try:
        commit = service.main().commit
        while len(taken) < 20:
            file = dashboards.file_name(name, taken)
            path = propose.dashboard_path(file, folder, target.folder)
            if service.found(path, commit)[0] is None:
                return path
            taken.append(file)
    except (ForgeError, ValueError) as e:
        log.warning("no proposal of a dashboard: %s", e)
        raise Refused(_words(e) if isinstance(e, ForgeError) else tr("this file cannot be proposed from here")) from None
    raise Refused(tr("many dashboards have this title: give it another one"))


def ask_dashboard(p: dict[str, Any], close: Callable[[], object], leave: Callable[[], None], *what: Any) -> None:
    """The dialog that asks why, sends ``what`` (``send_dashboard``), and shows the request. ``close``: back to the editor; ``leave``: out
    of it, once the change is proposed."""
    @st.dialog(tr("Propose this dashboard"), width="large", dismissible=False)
    def dialog() -> None:
        board.recheck(None)
        if p["sent"]:
            done(p)
            if st.button(tr("Close"), key="yb:propose_close"):
                leave()
                st.rerun()
            return
        ask_why(p)
        said, row = st.container(), st.container(horizontal=True)
        if row.button(tr("Propose"), type="primary", icon=":material/rate_review:", key="yb:propose_send"):
            try:
                with said, st.spinner(tr("Sending your proposal…")):
                    send_dashboard(*what, p)
            except Refused as e:
                said.error(tr("Not proposed: {why}. Your changes are still here.", why=e), icon=":material/error:")
            else:
                st.rerun()
        if row.button(tr("Keep editing"), key="yb:propose_keep"):
            close()
            st.rerun()
    dialog()


def done(p: Mapping[str, Any]) -> None:
    number, url = p["sent"]
    st.success(tr("Your change is proposed. The people who keep the reports will review it; the board shows it once it is accepted."),
               icon=":material/check_circle:")
    st.link_button(tr("See proposal {number}", number=number), url, icon=":material/open_in_new:")
