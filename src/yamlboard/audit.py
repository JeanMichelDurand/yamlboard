"""The audit trail: who signed in, who was refused, who read and exported which report, who changed
which dashboard of the storage, as JSON lines.

Off unless ``yamlboard run|export --audit FILE|-`` or ``YAMLBOARD_AUDIT`` names a file, or ``-`` for standard output.
One object a line with every key of ``KEYS``, null where it does not apply: they are a contract, documented in
``docs/how-to/audit-trail.md``, and ``v`` moves on when one changes. It never holds SQL, bound values, rows, a password or
a token, nor a message that could quote one: a refusal is a code of ``REASONS``.

Pure: no Streamlit here. The board writes through ``board.audited``, which refuses what it cannot record.
"""

from __future__ import annotations

import json
import os
import socket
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
        "view", "dashboard", "dashboard_id", "own", "format", "rows", "cached", "run_id")
EVENTS = ("sign_in", "sign_out", "read", "export",
          "dashboard_create", "dashboard_change", "dashboard_share", "dashboard_unshare", "dashboard_delete",
          "data_delete")
OUTCOMES = ("started", "ok", "refused", "failed")  # started: a change to what the storage keeps, about to be made
REASONS = ("tenant", "account", "no_identity",  # sign_in: access.REFUSALS
           "rights", "request", "reader_values",  # refused: the report is not theirs, or does not allow the request
           "unknown_report",  # refused: an address names none; what it says is the reader's text, never written
           "conflict", "storage",  # failed: someone else changed or deleted it meanwhile; the storage did not answer
           "database", "write", "configuration", "error")  # failed
MODE = 0o640  # the owner writes, a collector's group reads


class AuditError(RuntimeError):
    """The audit trail cannot be written."""


_LOCK = threading.Lock()
_target: str | None = None
_torn = False  # the last write stopped inside a line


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
        _target = None
        _target = check(value)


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


def write(event: str, outcome: str = "ok", **known: Any) -> None:
    """Add an event to the trail; nothing when it is off. The file is opened for each line, so a rotation that renames
    it needs no signal, and appended to in one write, so the lines of several processes do not mix."""
    global _torn
    if _target is None:
        return
    data = line(event, outcome, **known)
    with _LOCK:
        try:
            fd = 1 if _target == STDOUT else _open(_target)
            try:
                if _torn:  # end the half line first
                    data = b"\n" + data
                done = os.write(fd, data)
                while fd == 1 and done < len(data):  # a pipe takes what it has room for
                    done += os.write(fd, data[done:])
                _torn = done < len(data)
            finally:
                if fd != 1:
                    os.close(fd)
        except OSError as e:
            raise AuditError(f"cannot write the audit trail {_target}: {e.strerror or e}") from e
        if _torn:
            raise AuditError(f"cannot write the audit trail {_target}: the disk is full")


def reader(claims: Mapping[str, Any] | None, email: str | None) -> dict[str, str]:
    """The reader's keys, the run log's own (``logs.reader_fields``)."""
    return logs.reader_fields(claims, email)
