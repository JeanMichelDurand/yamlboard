"""A folder of reports uploaded from the reader's disk (the board's "Import a folder"), copied into a temporary
folder of this machine. Each copy is deleted when it is replaced, or when the server stops."""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from yamlboard import region
from yamlboard.schema import ACCESS_FILE, CHANNELS_FILE, DATASOURCES_FILE

_made: set[Path] = set()


class UploadError(ValueError):
    pass


def _parts(names: list[str]) -> list[tuple[str, ...]]:
    """Each file's path inside the folder. The browser names a file by its path from the folder picked, the folder
    included ("reports/sales.yml"): that first part is dropped when every file has it. Nothing outside the copy."""
    split = [PurePosixPath(n.replace("\\", "/")).parts for n in names]
    for name, parts in zip(names, split, strict=True):
        # ":" names a drive or, on Windows, an alternate data stream; a legal file name elsewhere.
        if (not parts or parts[0] == "/" or ":" in parts[0] or any(p in (".", "..") for p in parts)
                or (os.name == "nt" and any(":" in p for p in parts))):
            raise UploadError(f"{name!r}: not a path inside the folder")
    tops = {parts[0] for parts in split}
    if len(tops) == 1 and all(len(parts) > 1 for parts in split):
        split = [parts[1:] for parts in split]
    return split


def write(files: Iterable[tuple[str, bytes]]) -> Path:
    """Copy ``(name, content)`` pairs into a new temporary folder; its path. It must hold a report (a .yml)."""
    files = list(files)
    paths = _parts([name for name, _ in files])  # checked before anything is written
    root = Path(tempfile.mkdtemp(prefix="yamlboard-"))
    try:
        for parts, (_, data) in zip(paths, files, strict=True):
            dest = root.joinpath(*parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        if not any(p.is_file() and p.suffix in (".yml", ".yaml") and p.relative_to(root) not in (Path(DATASOURCES_FILE), Path(ACCESS_FILE), Path(CHANNELS_FILE))
                   and not (p.parent == root and p.name in region.BOARD_FILES and region.is_board(p))
                   for p in root.rglob("*")):
            raise UploadError("no report (.yml or .yaml file) in this folder")
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    _made.add(root)
    return root


def remove(folder: str | Path) -> None:
    """Delete a copy ``write`` made; any other folder is left alone."""
    path = Path(folder)
    if path in _made:
        shutil.rmtree(path, ignore_errors=True)
        _made.discard(path)


@atexit.register
def _remove_all() -> None:
    for path in list(_made):
        remove(path)
