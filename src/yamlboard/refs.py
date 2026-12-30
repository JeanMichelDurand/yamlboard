"""``${VAR}`` and ``${file:/path}`` in ``datasources.yml`` and ``channels.yml``: values kept out of the file, read from
the environment or from a file each time they are used. So a file mounted anew (Kubernetes) counts from the next query.

Standard library only: ``rest`` and the lite app import this.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*|file:[^{}\n]*)\}")
FILE = "file:"
MAX_BYTES = 64 * 1024  # a secret, not data: Kubernetes allows 1 MiB for all the keys of one Secret, no password is near
# Where a URL takes percent-encoded text: its login (``scheme://LOGIN@``) and its query (``?QUERY``).
_ENCODED = re.compile(r"[^:/]+://(?:(?P<login>[^@/?]*)@)?[^?]*(?P<query>\?.*)?$", re.DOTALL)


def read(name: str) -> str:
    """The value of a reference, by what its braces hold. ``ValueError`` names the variable or the file, and nothing of
    what it holds. A file loses one line end, which editors and ``echo`` add."""
    if not name.startswith(FILE):
        try:
            return os.environ[name]
        except KeyError:
            raise ValueError(f"environment variable {name} is not set") from None
    path = Path(name.removeprefix(FILE))
    if not path.is_absolute():
        raise ValueError(f"secret file {str(path)!r}: write its whole path, ${{file:/run/secrets/name}}")
    try:
        if not path.is_file():  # nor a pipe, which would wait
            raise ValueError(f"secret file {path}: " + ("not a file" if path.exists() else "no such file"))
        with path.open("rb") as f:
            data = f.read(MAX_BYTES + 1)
    except OSError as e:
        raise ValueError(f"secret file {path}: {e.strerror or 'cannot be read'}") from None
    if len(data) > MAX_BYTES:
        raise ValueError(f"secret file {path}: larger than {MAX_BYTES // 1024} KB")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"secret file {path}: not UTF-8 text") from None
    text = text.removesuffix("\n").removesuffix("\r") if text.endswith("\n") else text
    if not text:
        raise ValueError(f"secret file {path}: empty")
    return text


def get(name: str, default: str | None = None) -> str | None:
    """``read``, or ``default`` when there is no value: whoever uses it says why."""
    try:
        return read(name)
    except ValueError:
        return default


def mask(text: str) -> tuple[str, dict[str, str]]:
    """``text`` with each reference as a plain token that URL parsing and encoding leave as is, and the way back."""
    back: dict[str, str] = {}

    def token(m: re.Match[str]) -> str:
        tok = f"ybvar{len(back)}x{re.sub(r'[^A-Za-z0-9_]', '_', m.group(1))}"
        back[tok] = m.group(0)
        return tok

    return REF.sub(token, text), back


def restore(text: str, back: dict[str, str]) -> str:
    for tok in sorted(back, key=len, reverse=True):
        text = text.replace(tok, back[tok])
    return text


def expand(text: str, seen: dict[str, str] | None = None, value: Callable[[str], str] = read) -> str:
    """``text`` with its references replaced, their values noted in ``seen``. In a URL's login or query, a file's value
    is percent-encoded, since the file holds the password itself; a variable's is put as it is, already encoded."""
    if not (found := REF.findall(text)):
        return text
    values = {name: value(name) for name in dict.fromkeys(found)}
    if seen is not None:
        seen.update(values)
    masked, back = mask(text)
    url = _ENCODED.match(masked)
    encoded = f"{url['login'] or ''} {url['query'] or ''}" if url else ""

    def put(tok: str) -> str:
        name = back[tok][2:-1]
        return quote(values[name], safe="") if name.startswith(FILE) and tok in encoded else values[name]

    # In one pass: a value that looks like a token stays.
    return re.sub("|".join(sorted(map(re.escape, back), key=len, reverse=True)), lambda m: put(m.group()), masked)
