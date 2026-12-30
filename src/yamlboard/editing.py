"""Edit the reports folder from the board (``yamlboard run REPORTS --edit``): read a file, write it back.

Whoever opens such a board writes files and runs SQL, so ``cli._run`` makes it listen on this machine only and refuses a
folder with access rules. Every write goes through ``save``: inside the reports folder, only over the version that was
read, all of it or nothing. No Streamlit here.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import os
import stat
import threading
import uuid
from pathlib import Path

from yamlboard.names import ACCESS_FILES

EDIT_VAR = "YAMLBOARD_EDIT"  # set by ``run --edit`` alone (cli._run)
SUFFIXES = (".yml", ".yaml", ".json")  # reports and dashboards: nothing else is written
BOM = "\ufeff"
_LOCK = threading.Lock()  # two sessions of this board saving one file: the second sees the first one's version


class EditError(ValueError):
    """The file cannot be edited from here; the message says why. An ``OSError`` is raised as it comes."""


class Changed(EditError):
    """The file is no longer the one that was read: someone edited, moved or created it in the meantime."""


def root() -> Path | None:
    """The reports folder of ``yamlboard run``, links resolved; None: none was named."""
    folder = os.environ.get("YAMLBOARD_REPORTS")
    return Path(folder).resolve() if folder else None


def has_access_rules(folder: Path) -> bool:
    return any(os.path.lexists(folder / name) for name in ACCESS_FILES)


def enabled() -> bool:
    """This board edits its files. No longer once the folder has access rules: they do not say who may edit."""
    folder = root()
    return os.environ.get(EDIT_VAR) == "1" and folder is not None and not has_access_rules(folder)


def _inside(path: str | Path) -> Path:
    """``path``, links resolved, a relative one from the reports folder; refused outside of it."""
    folder = root()
    if not enabled() or folder is None:
        raise EditError("this board does not edit its files: start it with `yamlboard run REPORTS --edit`")
    target = (folder / path).resolve()
    if not target.is_relative_to(folder):
        raise EditError(f"{path} is outside the reports folder")
    if target.suffix.lower() not in SUFFIXES:
        raise EditError(f"{target.name}: only {', '.join(SUFFIXES)} files are edited")
    if target.parent == folder and target.name in ACCESS_FILES:
        raise EditError(f"{target.name} says who may read the reports: it is not edited from the board")
    return target


def _version(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decoded(data: bytes, name: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise EditError(f"{name} is not UTF-8 text") from None


def read(path: str | Path) -> tuple[str, str]:
    """The file's text, its lines ending with ``\\n`` whatever the file has, and the version ``save`` asks for."""
    target = _inside(path)
    data = target.read_bytes()
    return _decoded(data, target.name).removeprefix(BOM).replace("\r\n", "\n"), _version(data)


def _as_written(text: str, old: str) -> str:
    """``text`` with the byte order mark and the line endings of ``old``: an untouched line keeps its own, a new one
    takes the most common."""
    text = text.replace("\r\n", "\n")
    mark = BOM if old.startswith(BOM) else ""
    old = old.removeprefix(BOM)
    crlf = old.count("\r\n")
    if not crlf:
        return mark + text
    if crlf == old.count("\n"):
        return mark + text.replace("\n", "\r\n")
    was, now = old.split("\n"), text.split("\n")  # both endings in one file
    usual = "\r" if crlf * 2 > old.count("\n") else ""
    out = [line + usual for line in now[:-1]] + now[-1:]
    same = difflib.SequenceMatcher(None, [line.removesuffix("\r") for line in was], now, autojunk=False)
    for a, b, size in same.get_matching_blocks():
        for i in range(size):
            if a + i < len(was) - 1 and b + i < len(now) - 1:
                out[b + i] = was[a + i]
    return mark + "\n".join(out)


def save(path: str | Path, text: str, version: str | None) -> str:
    """Write ``text`` over the ``version`` of the file that ``read`` gave, and return the new version. ``None``: a new
    file, its folder made if need be; one that exists is never replaced. ``Changed`` when the file is another one now.
    Atomic: a reader, or a crash, finds the old file or the new one. Its line endings and its mode are kept."""
    target = _inside(path)
    with _LOCK:
        if version is None:
            data = text.encode("utf-8")
            target.parent.mkdir(parents=True, exist_ok=True)
            _replace(target, data, None)
            return _version(data)
        try:
            old = target.read_bytes()
        except FileNotFoundError:
            raise Changed(f"{target.name} is no longer there") from None
        if _version(old) != version:
            raise Changed(f"{target.name} was changed by someone else since it was opened")
        data = _as_written(text, _decoded(old, target.name)).encode("utf-8")
        if data != old:
            if not os.access(target, os.W_OK):  # replacing it needs the folder's permission only
                raise EditError(f"{target.name} is read-only")
            _replace(target, data, stat.S_IMODE(target.stat().st_mode))
        return _version(data)


def _replace(target: Path, data: bytes, mode: int | None) -> None:
    """``data`` in a file beside ``target``, then in its place; ``mode`` None: a new file, refused if there is one."""
    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")  # hidden: the reports' loader skips it
    exists = f"{target.name} already exists"
    try:
        with open(temp, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            temp.chmod(mode)
            os.replace(temp, target)
            return
        try:
            os.link(temp, target)  # unlike a rename, fails on a file that is there
        except FileExistsError:
            raise Changed(exists) from None
        except OSError:  # a disk without hard links
            if target.exists():
                raise Changed(exists) from None
            os.replace(temp, target)
    finally:
        with contextlib.suppress(FileNotFoundError):
            temp.unlink()
