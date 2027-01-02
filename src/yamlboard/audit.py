"""The audit trail: who signed in, who was refused, who read and exported which report, who was sent
what, who changed which dashboard of the storage, as JSON lines.

Off unless ``yamlboard run|export|send|alert --audit FILE|-`` or ``YAMLBOARD_AUDIT`` names a file, or ``-`` for standard output.
One object a line with every key of ``KEYS``, null where it does not apply: they are a contract, documented in
``docs/how-to/audit-trail.md``, and ``v`` moves on when one changes. It never holds SQL, bound values, rows, a password or
a token, nor a message that could quote one: a refusal is a code of ``REASONS``.

Pure: no Streamlit here. The board writes through ``board.audited``, which refuses what it cannot record.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import sys
import threading
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from yamlboard import logs

VAR = "YAMLBOARD_AUDIT"
STDOUT = "-"
VERSION = 1
KEYS = ("v", "time", "event", "outcome", "reason", "channel", "instance", "session", "sub", "tid", "email", "report",
        "view", "dashboard", "dashboard_id", "own", "format", "rows", "cached", "run_id", "proposal")
EVENTS = ("sign_in", "sign_out", "read", "export",
          "dashboard_create", "dashboard_change", "dashboard_share", "dashboard_unshare", "dashboard_delete",
          "data_delete",
          "mailing_create", "mailing_delete", "alert_create", "alert_delete",  # what a person asks to be sent
          "propose",  # a change to a report, sent for review on GitHub or GitLab
          "send")  # figures, or a link to them, that `yamlboard send` and `alert` send
OUTCOMES = ("started", "ok", "refused", "failed")  # started: a change to what the storage keeps, about to be made
REASONS = ("tenant", "account", "no_identity",  # sign_in: access.REFUSALS
           "rights", "request", "reader_values",  # refused: the report is not theirs, or does not allow the request
           "unknown_report",  # refused: an address names none; what it says is the reader's text, never written
           "conflict", "storage",  # failed: someone else changed or deleted it meanwhile; the storage did not answer
           "database", "write", "configuration", "error",  # failed
           "cancelled",  # failed: a query that its reader no longer waits for
           "busy",  # failed: too many files were being made at once
           "delivery")  # failed: the mail server or the channel did not take it
MODE = 0o640  # the owner writes, a collector's group reads


class AuditError(RuntimeError):
    """The audit trail cannot be written."""


_LOCK = threading.Lock()
_target: str | None = None
_torn = False  # this process's last write stopped inside a line


def target(value: str | None = None) -> str | None:
    """``value``, else ``YAMLBOARD_AUDIT``: ``-`` or an absolute path; None: no audit trail."""
    value = value or os.environ.get(VAR)
    return value if value in (None, "", STDOUT) else str(Path(value).expanduser().resolve())


def _open(path: str) -> int:
    return os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), MODE)


def check(value: str | None = None) -> str | None:
    """``target(value)`` once it is known to be writable. Its directory is not created: a mistyped or unmounted one
    would hold a trail that nobody collects."""
    path = target(value)
    if path and path != STDOUT:
        try:
            os.close(_open(path))
        except OSError as e:
            raise AuditError(f"cannot write the audit trail {path}: {e.strerror or e}") from e
    return path or None


def start(value: str | None = None) -> None:
    """Turn the trail on for this process when one is asked for, off otherwise. Streamlit calls it on every run."""
    global _target
    path = target(value) or None
    if path != _target:
        _target = check(value)  # in one step: another session reading meanwhile is recorded


def active() -> bool:
    return _target is not None


def fields() -> dict[str, str]:
    """What the run log knows of the current run: the reader, the report, the view, the dashboard."""
    return {k: v for k, v in logs.current().items() if k in KEYS}


def line(event: str, outcome: str = "ok", **known: Any) -> bytes:
    """One event as a line. ASCII only: a line break, a control character or a Unicode separator in a value is escaped,
    so no value ends the line or starts another."""
    if event not in EVENTS or outcome not in OUTCOMES or known.get("reason") not in (None, *REASONS):
        raise ValueError(f"not an audit event: {event} {outcome} {known.get('reason')}")
    if unknown := set(known) - set(KEYS):
        raise ValueError(f"not audit keys: {', '.join(sorted(unknown))}")
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    record = {**dict.fromkeys(KEYS), "v": VERSION, "time": now, "event": event, "outcome": outcome,
              "instance": socket.gethostname(), **{k: None if v == "" else v for k, v in known.items()}}
    return json.dumps(record, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"


def _half(fd: int, path: str) -> bool:
    """The trail ends inside a line: a disk that filled up, before a restart too. A file this account may not read says
    nothing: what this process wrote last does."""
    try:
        found = os.fstat(fd)
        if not stat.S_ISREG(found.st_mode):
            return _torn
        if not found.st_size:
            return False
        with open(path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) != b"\n"
    except OSError:
        return _torn


def _to_stdout(data: bytes) -> None:
    """One line on standard output, whole: after what the run log left there, and before its next record."""
    global _torn
    with logs.STDOUT_LOCK:
        if sys.stdout is not None:
            sys.stdout.flush()  # a non-blocking one can hold the end of a record: it goes first, or this line does not go
        data, done = b"\n" + data if _torn else data, 0
        try:
            while done < len(data):  # a pipe takes what it has room for
                done += os.write(1, data[done:])
        finally:
            if done:
                _torn = done < len(data)


def _to_file(path: str, data: bytes) -> None:
    global _torn
    fd = _open(path)
    try:
        data = b"\n" + data if _half(fd, path) else data  # end the half line first
        _torn = os.write(fd, data) < len(data)
    finally:
        os.close(fd)
    if _torn:
        raise AuditError(f"cannot write the audit trail {path}: the disk is full")


def write(event: str, outcome: str = "ok", **known: Any) -> None:
    """Add an event to the trail; nothing when it is off. The file is opened for each line, so a rotation that renames
    it needs no signal, and appended to in one write, so the lines of several processes do not mix."""
    if _target is None:
        return
    data = line(event, outcome, **known)
    with _LOCK:
        try:
            if _target == STDOUT:
                _to_stdout(data)
            else:
                _to_file(_target, data)
        except (OSError, ValueError) as e:  # ValueError: a closed standard output
            raise AuditError(f"cannot write the audit trail {_target}: {getattr(e, 'strerror', None) or e}") from e


def reader(claims: Mapping[str, Any] | None, email: str | None) -> dict[str, str]:
    """The reader's keys, the run log's own (``logs.reader_fields``)."""
    return logs.reader_fields(claims, email)
