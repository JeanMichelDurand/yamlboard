"""*Propose a change* on a report's page (``yamlboard run --propose``): what the report editor asks when it does not write files.

The file comes from the repository's main branch, and goes back to it as a pull or merge request (``forge``). On a board with
access rules nothing here runs SQL: the board's account reads more than the person may.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from collections.abc import Mapping
from typing import Any

import streamlit as st

from yamlboard import access, audit, board, editing, embedding, forge, propose, yaml_text
from yamlboard.forge import ForgeError
from yamlboard.i18n import tr
from yamlboard.names import PROPOSE_VAR, RULED_VAR
from yamlboard.schema import Report, ReportError, parse_report
from yamlboard.store import SHARERS, StoreError

log = logging.getLogger("yamlboard")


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
        "missing": tr("this report is not on the main branch under this name: it was renamed, moved or deleted. Ask the people who keep the reports"),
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


def _parsed(text: str) -> Report | None:
    if too_much(text):
        return None
    try:
        return parse_report(text, "report", board.shared())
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


def opened(report: Report) -> tuple[str, dict[str, Any]]:
    """The report's text on the main branch, and what ``send`` needs. ``Refused`` says why not."""
    target = forge.from_env()
    if target is None or not enabled() or not _here(report):
        raise Refused(tr("this board does not take proposals from you"))
    try:
        path = propose.path_of(report, board.reports_dir(), target.folder)
    except ValueError as e:
        log.warning("no proposal: %s", e)
        raise Refused(tr("this file cannot be proposed from here")) from None
    _ask()
    service = forge.forge(target)
    try:
        main = service.main()
        data, _ = service.read(path, main.commit)
        text, there = _theirs(data, report)
        try:
            others = [(r.number, r.url) for r in service.requests() if propose.is_on(r.branch, report.id)]
        except ForgeError as e:  # good to know, not needed
            log.warning("the open proposals: %s", e)
            others = []
    except ForgeError as e:
        log.warning("no proposal on %s: %s", report.id, e)
        raise Refused(_words(e)) from None
    head, number = propose.branch_for(report.id)
    place = {"path", "folder"}  # not of the text
    newer = there.model_dump(exclude=place) != report.own.model_dump(exclude=place)
    return text, {"path": path, "commit": main.commit, "data": data, "branch": main.branch, "public": main.public, "repository": target.repository,
                  "others": others, "newer": newer, "head": head, "number": number, "why": "", "sent": None}


def about(p: Mapping[str, Any]) -> None:
    """At the top of the dialog: which version is changed, and what is already proposed."""
    st.caption(tr("`{file}`, as it is on the branch `{branch}` of `{repository}`. *Propose* asks for a review: nothing changes on the board "
                  "before it is accepted.", file=p["path"], branch=p["branch"], repository=p["repository"]))
    if p["newer"]:
        st.info(tr("This is not the version the board shows: you are changing the one on the branch `{branch}`.", branch=p["branch"]),
                icon=":material/history:")
    if p["others"]:
        st.info(tr("A change to this report is already proposed: {links}. You can still propose yours.",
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


def send(draft: str, after: Report, report: Report, p: dict[str, Any]) -> None:
    """Open the request for ``draft``; its address is then in ``p["sent"]``. ``Refused`` says why not: the draft is still there, and a
    second try goes on from where this one stopped."""
    target = forge.from_env()
    if target is None or not enabled():
        raise Refused(tr("this board does not take proposals from you"))
    if not propose.plain(p["why"]):
        raise Refused(tr("say why in a sentence: the people who review it will ask"))
    if after.id != report.id:
        raise Refused(tr("the `id` of a report cannot be changed here"))
    data = propose.file_bytes(draft, p["data"])
    if len(data) > forge.MAX_FILE:
        raise Refused(tr("the file is too large"))
    _ask()
    who = board.person()
    if not propose.QUOTA.take(p["head"], f"{who.issuer} {who.subject}"):
        raise Refused(tr("too many proposals in the last hour: try again later"))
    service = forge.forge(target)

    def go() -> forge.Request:
        main = service.main()
        now, _ = service.read(p["path"], main.commit)  # their rights there may have changed since it was opened
        _theirs(now, report)
        before = _parsed(p["data"].decode("utf-8-sig"))
        return service.propose(main, p["commit"], p["head"], p["path"], data, propose.commit_message(report.id, p["why"], p["number"]),
                               propose.title(report.id, p["why"]),
                               propose.body(p["path"], p["why"], "" if main.public else who.name, p["number"],
                                            propose.changes(before or report, after), main.branch, main.protected, audit.active()))

    try:
        made = board.asked("propose", go, report=report.id, proposal=p["number"], own=None)
    except ForgeError as e:
        log.warning("proposal %s on %s: %s", p["number"], report.id, e)
        raise Refused(_words(e)) from None
    except StoreError as e:  # the audit trail cannot be written
        raise Refused(str(e)) from None
    p["sent"] = (made.number, made.url)


def done(p: Mapping[str, Any]) -> None:
    number, url = p["sent"]
    st.success(tr("Your change is proposed. The people who keep the reports will review it; the board shows it once it is accepted."),
               icon=":material/check_circle:")
    st.link_button(tr("See proposal {number}", number=number), url, icon=":material/open_in_new:")
