"""The token check of the prototype: `uv run pytest docs/design/prototypes/embedding` (CI does not collect it)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sys
from pathlib import Path

import pytest
from joserfc import jwt
from joserfc.jwk import ECKey

sys.path.insert(0, str(Path(__file__).parent))
from embed_token import Host, Refused, verify

NOW = 1_800_000_000
KEY = ECKey.generate_key("P-256", {"kid": "k1"}, private=True)
OTHER = ECKey.generate_key("P-256", {"kid": "k1"}, private=True)


@pytest.fixture
def host(tmp_path: Path) -> Host:
    keys = tmp_path / "keys.json"
    keys.write_text(json.dumps({"keys": [KEY.as_dict(private=False)]}))
    return Host("https://portal.example.com", "https://board.example.com", ("https://portal.example.com",), keys,
                ("example.com",))


def token(key=KEY, header=None, **claims) -> str:
    body = {"iss": "https://portal.example.com", "aud": "https://board.example.com", "sub": "1", "nonce": "n",
            "email": "ana@example.com", "iat": NOW, "exp": NOW + 60, **claims}
    return jwt.encode({"alg": "ES256", "kid": "k1", "typ": "yamlboard-embed+jwt", **(header or {})},
                      {k: v for k, v in body.items() if v is not None}, key)


def test_a_good_token_gives_the_email_and_drops_what_would_grant_rights(host):
    claims, exp = verify(token(hd="hq.example.com", groups=["g"], roles=["r"], tid="t"), host, "n", NOW)
    assert claims == {"iss": host.issuer, "sub": "1", "email": "ana@example.com", "email_verified": True}
    assert exp == NOW + 60


@pytest.mark.parametrize(("claims", "why"), [
    ({"iss": "https://other.example.com"}, "iss"), ({"aud": "https://other.example.com"}, "aud"),
    ({"aud": None}, "aud"), ({"nonce": "old"}, "nonce"), ({"nonce": None}, "nonce"),
    ({"iat": NOW - 200, "exp": NOW - 100}, "expired"), ({"exp": None}, "iat or exp"),
    ({"exp": NOW + 86400}, "lifetime"), ({"iat": NOW + 3600, "exp": NOW + 3660}, "future"),
    ({"email": None}, "email"), ({"email": "ana@example.org"}, "domains"), ({"sub": None}, "sub"),
])
def test_a_wrong_claim_is_refused(host, claims, why):
    with pytest.raises(Refused, match=why):
        verify(token(**claims), host, "n", NOW)


def test_a_wrong_signature_type_or_algorithm_is_refused(host):
    for bad in (token(OTHER), token(header={"typ": "JWT"}), token(header={"kid": "k9"}), token()[:-6] + "AAAAAA",
                "", "not a token"):
        with pytest.raises(Refused):
            verify(bad, host, "n", NOW)


def _part(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def _header(alg: str) -> str:
    return _part(json.dumps({"alg": alg, "typ": "yamlboard-embed+jwt", "kid": "k1"}).encode())


def test_a_public_key_used_as_a_shared_secret_is_refused(host):
    signed = f"{_header('HS256')}.{token().split('.')[1]}"  # by hand: joserfc refuses to make this token
    mac = hmac.new(KEY.as_pem(private=False), signed.encode(), hashlib.sha256).digest()
    with pytest.raises(Refused):
        verify(f"{signed}.{_part(mac)}", host, "n", NOW)


def test_unsigned_is_refused(host):
    head, body, _ = token().split(".")
    for bad in (f"{_header('none')}.{body}.", f"{head}.{body}."):
        with pytest.raises(Refused):
            verify(bad, host, "n", NOW)


def test_a_removed_key_stops_counting(host):
    good = token()
    verify(good, host, "n", NOW)
    host.keys.write_text(json.dumps({"keys": [ECKey.generate_key("P-256", {"kid": "k2"}).as_dict(private=False)]}))
    with pytest.raises(Refused):
        verify(good, host, "n", NOW)


def test_a_private_key_in_the_boards_file_is_refused(host):
    host.keys.write_text(json.dumps({"keys": [KEY.as_dict(private=True)]}))
    with pytest.raises(Refused, match="private"):
        verify(token(), host, "n", NOW)
