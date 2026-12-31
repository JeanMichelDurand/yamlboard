"""The deployed copy of a reports folder: one zip, made from a commit, checked again where it is read
(docs/design/deploy.md).

``pack`` makes it, ``read`` checks it, ``unpack`` writes its files. What is read comes from another machine: every rule
below holds on that side too, whatever made the file. Pure: no Git, no storage, no Streamlit; standard library only.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import unicodedata
import zipfile
import zlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from yamlboard.names import ACCESS_FILES

FORMAT = 1
MANIFEST = ".yamlboard/manifest.json"  # a hidden folder: no file of the reports can take its place
MAX_BYTES = 20 * 1024 * 1024  # of all the files, unpacked; the example folders are 21 to 134 KB (2026-12-30)
MAX_MANIFEST = 20 * 1024 * 1024  # it holds the history
MAX_FILES = 5_000
MAX_PATH, MAX_DEPTH = 500, 20  # bytes, and folders: every system can write it in a temporary directory
MAX_PART = 240  # bytes of one name: 255 is the usual limit
MAX_ZIP = MAX_BYTES + MAX_MANIFEST  # what a storage hands over, at most
CHANGE = ("id", "when", "who", "what")  # a commit of a report's history: ``history.Change`` without its `why`
COMMIT = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
_BAD_CHARACTERS = re.compile(r'[\x00-\x1f\x7f\\:*?"<>|]')  # a separator, a drive or a stream on Windows, a control character


class BundleError(ValueError):
    """The copy cannot be used: damaged, crafted, or not one of ours."""


@dataclass(frozen=True)
class Bundle:
    commit: str
    deployed_at: str
    yamlboard: str
    sign_in: bool  # False only when whoever deployed it said so: a folder without access rules is open to all
    files: Mapping[str, bytes]
    history: Mapping[str, dict[str, Any]] = field(default_factory=dict)  # by report id: ``_history`` says what

    @property
    def hashes(self) -> dict[str, str]:
        return {name: digest(content) for name, content in self.files.items()}


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def hidden(path: str) -> bool:
    """A file the board never reads: its name, or a folder's above it, starts with a dot."""
    return any(part.startswith(".") for part in path.split("/"))


def has_rules(names: Iterable[str]) -> bool:
    return any(name in ACCESS_FILES for name in names)


def check_names(names: Iterable[str]) -> None:
    """Refuse a path that could leave the folder, or that two systems would not read alike; and two names that one
    system takes for the same file, so that the second would replace the first (``access.yml`` and ``Access.yml``)."""
    seen: dict[str, str] = {}  # each file and folder, as a system that ignores case names it -> as written
    files: set[str] = set()
    folders: set[str] = set()
    for name in names:
        size = len(name.encode("utf-8", "replace"))
        parts = name.split("/") if size <= MAX_PATH else []
        if not 0 < len(parts) <= MAX_DEPTH or any(len(p.encode("utf-8", "replace")) > MAX_PART for p in parts):
            raise BundleError(f"{name[:60]!r}...: its path is too long")
        if (not name or hidden(name) or _BAD_CHARACTERS.search(name) or any(not p or p != p.strip() or p.endswith(".") for p in parts)):
            raise BundleError(f"{name!r}: not a path of a file in the folder")
        if name in files:
            raise BundleError(f"{name!r} is there twice")
        files.add(name)
        for i in range(1, len(parts) + 1):
            path = "/".join(parts[:i])
            if i < len(parts):
                folders.add(path)
            if seen.setdefault(unicodedata.normalize("NFC", path).casefold(), path) != path:
                raise BundleError(f"{path!r} and {seen[unicodedata.normalize('NFC', path).casefold()]!r}: the same name on some "
                                  "systems. Rename one")
    if both := files & folders:
        raise BundleError(f"{min(both)!r} is a file and a folder")


def check_sign_in(names: Iterable[str], sign_in: bool) -> None:
    """A folder without access rules is open to whoever reaches the board: only when that was asked for."""
    if has_rules(names) != sign_in:
        raise BundleError(f"it has no {ACCESS_FILES[0]}, and was not deployed with --no-sign-in" if sign_in else
                          f"it has an {ACCESS_FILES[0]}, and was deployed with --no-sign-in")


def pack(bundle: Bundle) -> bytes:
    """``BundleError``: this folder cannot be deployed."""
    check_names(bundle.files)
    check_sign_in(bundle.files, bundle.sign_in)
    if len(bundle.files) > MAX_FILES:
        raise BundleError(f"{len(bundle.files):,} files: {MAX_FILES:,} at most")
    if (total := sum(map(len, bundle.files.values()))) > MAX_BYTES:
        raise BundleError(f"{total / 2**20:.1f} MB of files: {MAX_BYTES // 2**20} MB at most")
    manifest = {"format": FORMAT, "yamlboard": bundle.yamlboard, "commit": bundle.commit, "deployed_at": bundle.deployed_at,
                "sign_in": bundle.sign_in, "files": bundle.hashes, "history": bundle.history}
    text = _json(manifest)
    if len(text) > MAX_MANIFEST:
        raise BundleError("the history of its reports is too long")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, text)
        for name in sorted(bundle.files):
            z.writestr(name, bundle.files[name])
    return out.getvalue()


def _json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, indent=1).encode()


def read(content: bytes) -> Bundle:
    """The copy in ``content``, held in memory. ``BundleError`` when anything is not as ``pack`` makes it."""
    if len(content) > MAX_ZIP:
        raise BundleError("it is too large for a deployed copy")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            return _read(z)
    except BundleError:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise BundleError(f"it is damaged, or was not made by `yamlboard deploy` ({type(e).__name__})") from None


def _read(z: zipfile.ZipFile) -> Bundle:
    entries = z.infolist()
    if len(entries) > MAX_FILES + 1:
        raise BundleError(f"more than {MAX_FILES:,} files")
    for e in entries:
        kind = stat.S_IFMT(e.external_attr >> 16)
        if e.is_dir() or kind not in (0, stat.S_IFREG) or e.flag_bits & 1 or e.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise BundleError(f"{e.filename!r}: not a plain file")
        if e.orig_filename != e.filename:  # zipfile cut it at a NUL, or changed its separators
            raise BundleError(f"{e.orig_filename!r}: not a path of a file in the folder")
    names = [e.filename for e in entries]
    if names.count(MANIFEST) != 1:
        raise BundleError("it has no manifest: it was not made by `yamlboard deploy`")
    check_names(n for n in names if n != MANIFEST)
    manifest = json.loads(_content(z, entries[names.index(MANIFEST)], MAX_MANIFEST))
    _json(manifest)  # ValueError: a text that is not Unicode, which could be neither written nor shown
    if manifest["format"] != FORMAT:
        raise BundleError(f"its format is {manifest['format']!r}, and this yamlboard reads {FORMAT}: use the same version to "
                          "deploy and to run")
    files, left = {}, MAX_BYTES
    for e in entries:
        if e.filename != MANIFEST:
            files[e.filename] = _content(z, e, left)
            left -= len(files[e.filename])
    found = Bundle(_text(manifest, "commit"), _text(manifest, "deployed_at"), _text(manifest, "yamlboard"), manifest["sign_in"], files,
                   _history(manifest["history"]))
    if not COMMIT.fullmatch(found.commit) or not isinstance(found.sign_in, bool):
        raise BundleError("its manifest is not one of `yamlboard deploy`")
    if found.hashes != manifest["files"]:
        raise BundleError("its files are not those of its manifest")
    check_sign_in(files, found.sign_in)
    return found


def _history(given: Any) -> dict[str, dict[str, Any]]:
    """Each report's ``changes``, the newest first (``CHANGE``); ``more``: there are older ones; ``partial``: Git did not have them all."""
    def change(c: Any) -> bool:
        return isinstance(c, dict) and set(c) == set(CHANGE) and all(isinstance(v, str) for v in c.values())

    if not isinstance(given, dict) or not all(
            isinstance(one, dict) and set(one) == {"changes", "more", "partial"} and isinstance(one["changes"], list)
            and all(map(change, one["changes"])) and isinstance(one["more"], bool) and isinstance(one["partial"], bool) for one in given.values()):
        raise BundleError("its history is not one of `yamlboard deploy`")
    return given


def history_in(folder: Path) -> dict[str, dict[str, Any]] | None:
    """The history that came with the copy unpacked in ``folder``, by report id; None: the folder is not one. A report that is not
    in it has none: its past may be another report's."""
    try:
        return _history(json.loads((folder / MANIFEST).read_text(encoding="utf-8"))["history"])
    except FileNotFoundError:
        return None


def _text(manifest: Mapping[str, Any], key: str) -> str:
    if not isinstance(value := manifest[key], str) or len(value) > 200:
        raise BundleError("its manifest is not one of `yamlboard deploy`")
    return value


def _content(z: zipfile.ZipFile, entry: zipfile.ZipInfo, limit: int) -> bytes:
    """The entry unpacked, counted as it comes: the size its header gives may be a lie."""
    parts, left = [], limit
    with z.open(entry) as f:
        while part := f.read(min(1 << 20, left + 1)):
            if (left := left - len(part)) < 0:
                raise BundleError("it is too large once unpacked")
            parts.append(part)
    return b"".join(parts)


def unpack(bundle: Bundle, folder: Path) -> None:
    """Write the files into ``folder``, which is made, and the history for ``history_in``: this user alone may read them.
    ``bundle`` went through ``read``."""
    folder.mkdir(mode=0o700)
    for name, content in [*bundle.files.items(), (MANIFEST, _json({"history": bundle.history}))]:
        path = folder.joinpath(*name.split("/"))
        for parent in reversed(path.relative_to(folder).parents[:-1]):
            (folder / parent).mkdir(mode=0o700, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(content)
