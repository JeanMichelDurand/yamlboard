"""A share link: a report's YAML and its filters in the page address of yamlboard lite.

``?share=1.<token>``: the token is JSON ``{"yaml": text, "query": {key: value}}`` deflated and written in base64url,
no padding. ``query`` holds what ``url_state`` puts in the address (a report's filters, periods and parameters), and
nothing else: opening a link sets no other address parameter. The data a report reads is never in the link: an
uploaded file stays in its browser tab, so whoever opens the link opens the same file there.

Pure: no Streamlit here, so the tests run it as it is.
"""

from __future__ import annotations

import base64
import binascii
import json
import zlib
from collections.abc import Mapping

from yamlboard import url_state

PARAM = "share"  # the address parameter
VERSION = "1"
BASE_FILE = "page_base.txt"  # the page's address without its query, written by the page (index.html)
WARN_AT = 8 * 1024  # characters: past it some chat tools, mail clients and servers cut or refuse a link
MAX_YAML = 512 * 1024  # what a link may unpack to: a few characters must not become gigabytes


class ShareError(ValueError):
    """A link that does not hold a report."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def encode(yaml_text: str, query: Mapping[str, str]) -> str:
    """The token of a report's YAML and the link keys of the address (others are left out)."""
    body = {"yaml": yaml_text, "query": {k: v for k, v in query.items() if url_state.is_link_key(k)}}
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"{VERSION}.{_b64(zlib.compress(raw, 9))}"


def decode(token: str) -> tuple[str, dict[str, str]]:
    """The YAML and the address's link keys of a token; ``ShareError`` when it is none."""
    version, dot, packed = token.partition(".")
    if version != VERSION or not dot:
        raise ShareError("This link was made by another version of yamlboard lite, or is cut short.")
    try:
        unpacker = zlib.decompressobj()
        raw = unpacker.decompress(base64.urlsafe_b64decode(packed + "=" * (-len(packed) % 4)), MAX_YAML * 2)
        if unpacker.unconsumed_tail:
            raise ShareError("This link is too large to open.")
        if not unpacker.eof:  # the deflate stream ends early: the link was cut short
            raise ShareError("This link is damaged: it may have been cut short when it was copied.")
        body = json.loads(raw.decode("utf-8"))
    except ShareError:
        raise
    except (binascii.Error, zlib.error, ValueError) as e:  # a link cut or changed on its way
        raise ShareError("This link is damaged: it may have been cut short when it was copied.") from e
    text, query = body.get("yaml") if isinstance(body, dict) else None, body.get("query") if isinstance(body, dict) else None
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_YAML or not isinstance(query, dict):
        raise ShareError("This link does not hold a report.")
    return text, {k: v for k, v in query.items() if isinstance(v, str) and url_state.is_link_key(k)}


def link(base: str, yaml_text: str, query: Mapping[str, str]) -> str:
    """The page address ``base`` that opens the report with its filters."""
    return f"{base}?{PARAM}={encode(yaml_text, query)}"


def too_long(address: str) -> bool:
    return len(address) > WARN_AT
