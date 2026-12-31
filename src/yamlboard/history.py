"""Who changed a report, when and why, from the Git history of its folder. No Streamlit here.

``of`` is the one door: a deployed copy (``deployed``) has no Git, and answers it from what came with the reports (``bundle``).

Git's ``--follow`` is not used: it takes a file that was copied for the one it was copied from, so a report started from
a restricted one would show that one's messages. A change belongs to a report when its file held the report's ``id``.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from yamlboard import bundle, yaml_text

MOST = 50  # changes shown: a choice. 0.05 to 0.25 s for a file of 30 to 200 commits among 10,000 (one machine, 2026-12-30)
LOOK = 500  # versions read at most, those with a mistake included
LARGE = 1_000_000  # characters of a version without an `id` line of its own, which is read whole
MESSAGE = 3000  # characters of a message that are looked at
TIMEOUT = 10  # seconds for each Git command: a reader waits
WHY = 600  # characters of a message's body
# Git reads a path as it is, waits for no password, fetches nothing, and writes nothing in the repository
_ENV = {"GIT_LITERAL_PATHSPECS": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
_ELSEWHERE = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES")
_ID = re.compile(rb"^(?:id|'id'|\"id\")[ \t]*:.*$", re.MULTILINE)
# `ana@localhost` too. Bounded: without it, a long word costs its length squared, and every reader waits
_EMAIL = re.compile(r"[<(]?[^\s<>()@]{1,254}@[^\s<>()@]{0,254}[>)]?")
_SIGNED = re.compile(r"^[A-Za-z-]+-by:.*$", re.MULTILINE | re.IGNORECASE)  # Co-authored-by: Ana <ana@…>
# Controls, and the marks that make a text read in another order than it is written
_UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


class HistoryError(Exception):
    """The history cannot be read. The message is for the log: it may name folders."""


@dataclass(frozen=True)
class Change:
    id: str  # the commit
    when: datetime  # UTC
    who: str  # a name, never an email address
    what: str  # the first line of its message
    why: str = ""  # the rest, where it is known


@dataclass(frozen=True)
class History:
    changes: tuple[Change, ...]  # newest first
    more: bool = False  # there are older ones
    partial: bool = False  # this copy of the folder does not hold the older ones
    unsaved: bool = False  # the file is not as the last change left it


def offered(folder: Path) -> bool:
    """Whether ``folder`` may have a history to show, without running anything."""
    here = folder.resolve()
    if _copy(here) is not None:
        return True
    return shutil.which("git") is not None and any((d / ".git").exists() for d in (here, *here.parents))


def of(path: str | Path, report: str) -> History:
    """The changes of the report ``report``, which ``path`` holds."""
    file = Path(path).resolve()
    here = file.parent
    if (copy := _copy(here)) is not None:
        return _came_with(copy, report)
    top, prefix, shallow = git(here, "rev-parse", "--show-toplevel", "--show-prefix", "--git-path", "shallow").decode(
        "utf-8", "surrogateescape").split("\n")[:3]
    root, name = Path(top), prefix + file.name
    if "\n" in name:
        raise HistoryError("a file name on two lines")
    state = git(root, "-c", "core.fsmonitor=false", "status", "--porcelain", "--ignored", "-z", "--", name)
    try:
        cut = set((here / shallow).read_text().split())  # where a shallow copy stops: nothing says what changed there
    except FileNotFoundError:
        cut = set()
    changes: list[Change] = []
    unread: list[Change] = []  # versions that say no id: this report's only if an older one is
    start, skip, looked, partial = "HEAD", 0, 0, False
    if not _has_commit(root):
        return History((), unsaved=True)
    while len(changes) <= MOST and looked < LOOK:
        found = _commits(root, start, name, MOST + 1, skip)
        held = _ids(root, [f"{commit}:{name}" for commit, _ in found])
        mine = 0
        for (commit, change), id in zip(found, held, strict=True):
            if commit in cut:
                partial = True
                break
            if id is UNREADABLE:
                unread.append(change)
            elif id == report:
                changes += [*unread, change]
                unread = []
            else:
                break
            mine += 1
        looked += len(found)
        if not found or mine < len(found):
            break
        if len(found) > MOST:  # there may be more under this name
            skip += len(found)
            continue
        if (before := _renamed_from(root, last := found[-1][0], name, report)) is None:
            break
        start, name, skip = f"{last}^", before, 0
    return History(tuple(changes[:MOST]), more=len(changes) > MOST or looked >= LOOK, partial=partial, unsaved=bool(state))


def _copy(here: Path) -> Path | None:
    """The deployed copy that ``here`` is in; None: it is in none."""
    return next((d for d in (here, *here.parents) if (d / bundle.MANIFEST).is_file()), None)


def _came_with(copy: Path, report: str) -> History:
    """What ``yamlboard deploy`` wrote from ``of``, by the report's id. One that is not there has none: its file may have been another
    report's. Its texts are cleaned again: the copy comes from another machine."""
    try:
        one = (bundle.history_in(copy) or {}).get(report)
        if one is None:
            return History(())
        changes = [Change(c["id"], datetime.fromisoformat(c["when"].replace("Z", "+00:00")).astimezone(timezone.utc), _name(c["who"]),
                          _text(c["what"])) for c in one["changes"]]
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as e:
        raise HistoryError(f"the history of the deployed copy: {type(e).__name__}") from None
    return History(tuple(changes[:MOST]), more=one["more"] or len(changes) > MOST, partial=one["partial"])


def git(folder: Path, *args: str, given: bytes | None = None) -> bytes:
    env = {k: v for k, v in os.environ.items() if k not in _ELSEWHERE} | _ENV
    try:
        done = subprocess.run(["git", "--no-pager", *args], cwd=folder, env=env, input=given, capture_output=True, check=False,
                              timeout=TIMEOUT, **({} if given is not None else {"stdin": subprocess.DEVNULL}))
    except subprocess.TimeoutExpired:
        raise HistoryError(f"git {args[0]} took more than {TIMEOUT} seconds in {folder}") from None
    except OSError as e:
        raise HistoryError(f"git does not start: {e}") from None
    if done.returncode:
        raise HistoryError(done.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed in {folder}")
    return done.stdout


def _has_commit(root: Path) -> bool:
    """A repository just made has none, which ``git log`` takes for a mistake."""
    try:
        return bool(git(root, "rev-parse", "--verify", "HEAD"))
    except HistoryError:
        return False


def _commits(root: Path, start: str, name: str, most: int, skip: int = 0) -> list[tuple[str, Change]]:
    """The commits that changed the file ``name``, from ``start`` back, the newest first."""
    out = git(root, "-c", "log.showSignature=false", "-c", "i18n.logOutputEncoding=UTF-8", "log", "-z", f"-n{most}", f"--skip={skip}", "--no-color",
               "--no-notes", "--format=tformat:%H%x00%aN%x00%cI%x00%s%x00%b", start, "--", name).decode("utf-8", "replace")
    parts = out.split("\0")
    return [(commit, Change(commit, datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(timezone.utc), _name(who),
                            _text(what), _text(_SIGNED.sub("", why[:MESSAGE]), WHY)))
            for commit, who, when, what, why in zip(*(iter(parts),) * 5, strict=False)]


def _text(text: str, most: int = 200) -> str:
    text = " ".join(_EMAIL.sub("…", _UNSEEN.sub("", text[:MESSAGE])).split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def _name(who: str) -> str:
    """Git takes an email address for the name of someone who gave none: what is before its @."""
    who = who.strip()[:MESSAGE]
    return _text(who.partition("@")[0].lstrip("<(") if _EMAIL.fullmatch(who) else who) or "?"


UNREADABLE = object()  # a version with a mistake in it: it says no id, and the changes around it do


def _ids(root: Path, versions: list[str]) -> Iterator[Any]:
    """The ``id`` in each version of a file, ``commit:name``; None where there is no file."""
    if not versions:
        return iter(())
    out = git(root, "cat-file", "--batch", given="\n".join([*versions, ""]).encode("utf-8", "surrogateescape"))
    ids: list[Any] = []
    at = 0
    for _ in versions:
        end = out.index(b"\n", at)
        head, at = out[at:end], end + 1
        if head.endswith(b" missing"):
            ids.append(None)
            continue
        size = int(head.rpartition(b" ")[2])
        ids.append(_id(out[at:at + size]))
        at += size + 1
    return iter(ids)


def _id(data: bytes) -> Any:
    """The ``id`` of a report's text: from its line where it has one, which a large file is not parsed for."""
    line = _ID.search(data)
    try:
        text = (line[0] if line else data).decode("utf-8-sig")
        doc = None if yaml_text.too_much(text, LARGE) else yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError):
        return UNREADABLE
    id = doc.get("id") if isinstance(doc, dict) else None
    return str(id) if isinstance(id, (str, int, float)) else UNREADABLE


def _renamed_from(root: Path, commit: str, name: str, report: str) -> str | None:
    """The name the report had before ``commit``, when that one renamed its file."""
    out = git(root, "-c", "log.showSignature=false", "show", "--format=", "--name-status", "--no-ext-diff", "--no-textconv",
               "-z", "-M", "--diff-filter=R", commit).decode("utf-8", "surrogateescape").split("\0")
    for _, old, new in zip(*(iter(out),) * 3, strict=False):
        if new == name and "\n" not in old and next(_ids(root, [f"{commit}^:{old}"])) == report:
            return old
    return None
