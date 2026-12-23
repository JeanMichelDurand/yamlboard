"""The example gallery of yamlboard lite: ready-made report packs (a small public data file and its report) the
start page opens in one click.

``build.py`` copies ``examples/gallery/`` into the site and writes ``gallery.json``, read here; the packs' files are
fetched from the site when one is opened, so the page's first load does not carry their data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

MANIFEST = "gallery.json"  # beside the entry script, in the browser's file system
BASE_FILE = "gallery_base.txt"  # the site's gallery/ URL, written by the page (index.html)


@dataclass(frozen=True)
class Pack:
    id: str
    title: str
    blurb: str
    data: str  # the data file's name, as report.yml's SQL reads it
    licence: str
    source: str


def packs(text: str) -> list[Pack]:
    """The packs of a ``gallery.json``."""
    return [Pack(**p) for p in json.loads(text)]


def load(directory: Path = Path()) -> list[Pack]:
    """The packs the site was built with; none for a site built without a gallery."""
    path = directory / MANIFEST
    return packs(path.read_text(encoding="utf-8")) if path.is_file() else []


def url(base: str, pack: Pack, name: str) -> str:
    """Where a file of ``pack`` is served, from the gallery's URL ``base``."""
    return f"{base.rstrip('/')}/{pack.id}/{name}"


async def fetch(address: str) -> bytes:
    """A file of the site (browser only: Pyodide's fetch)."""
    from pyodide.http import pyfetch

    response = await pyfetch(address)
    if not response.ok:
        raise OSError(f"{address}: HTTP {response.status}")
    return await response.bytes()
