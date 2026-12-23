import base64
import json
import zlib

import pytest

from yamlboard.lite import share

YAML = "id: r\ntitle: Réport\nsql: select 1 as a\nfields: [{name: a, type: integer}]\n"
QUERY = {"r:filters": '[{"field":"a","op":"in","values":[1]}]', "r:period:start": "last_7_days", "r:param:n": "3"}


def test_a_link_restores_the_yaml_and_the_filters():
    token = share.encode(YAML, QUERY)
    assert share.decode(token) == (YAML, QUERY)


def test_the_token_is_base64url_with_no_padding():
    token = share.encode(YAML, QUERY)
    assert token.startswith("1.") and set(token[2:]) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def test_a_link_holds_only_the_link_keys():
    token = share.encode(YAML, {**QUERY, "example": "earthquakes", "share": "x", "other": "y"})
    assert share.decode(token)[1] == QUERY
    body = json.dumps({"yaml": YAML, "query": {"example": "e", "r:param:n": "1", "r:param:m": 2}})
    forged = "1." + base64.urlsafe_b64encode(zlib.compress(body.encode())).decode().rstrip("=")
    assert share.decode(forged)[1] == {"r:param:n": "1"}  # a key that is not one of url_state's, a value that is no text


def test_the_link_is_the_page_address_with_the_token():
    address = share.link("https://x.github.io/yamlboard/lite/", YAML, QUERY)
    assert address.startswith("https://x.github.io/yamlboard/lite/?share=1.")
    assert share.decode(address.split("=", 1)[1])[0] == YAML


def test_a_long_report_warns_and_a_short_one_does_not():
    assert not share.too_long(share.link("https://x/", YAML, QUERY))
    noise = "\n".join(f"# {zlib.crc32(str(i).encode()):08x}{zlib.crc32(str(-i).encode()):08x}" for i in range(2000))
    assert share.too_long(share.link("https://x/", YAML + noise, QUERY))


@pytest.mark.parametrize("token", [
    "", "no-dot", "2.abc", "1.", "1.!!!!", "1." + base64.urlsafe_b64encode(b"not deflate").decode(),
    "1." + base64.urlsafe_b64encode(zlib.compress(b"[1,2]")).decode(),
    "1." + base64.urlsafe_b64encode(zlib.compress(b'{"yaml": "", "query": {}}')).decode(),
    "1." + base64.urlsafe_b64encode(zlib.compress(b'{"yaml": "id: a", "query": []}')).decode(),
    "1." + base64.urlsafe_b64encode(zlib.compress(b"\xff\xfe")).decode(),
])
def test_a_token_that_is_none_is_refused(token):
    with pytest.raises(share.ShareError):
        share.decode(token)


def test_a_bomb_is_refused_not_unpacked():
    bomb = zlib.compress(b'{"yaml": "' + b"a" * (share.MAX_YAML * 4) + b'", "query": {}}', 9)
    assert len(bomb) < 10_000
    with pytest.raises(share.ShareError, match="too large"):
        share.decode("1." + base64.urlsafe_b64encode(bomb).decode().rstrip("="))


def test_a_link_cut_short_says_so():
    token = share.encode(YAML, QUERY)
    with pytest.raises(share.ShareError, match="cut short"):
        share.decode(token[: len(token) // 2])
