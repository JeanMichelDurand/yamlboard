"""The token by which a host application says who the reader is of a report it shows in a frame (docs/design/embedding.md).

The application's server signs a JWT with a private key that never leaves it; the board holds the public keys, in a file
beside ``access.yml``. What the token may say is little on purpose: who (``sub``, ``email``, ``name``), for a few minutes, in
answer to one request of one session (``nonce``). Its groups or roles are dropped: ``access.yml`` gives rights, not the
application.

Pure: no Streamlit here. ``Refused`` says why for the log, in words of this module: never a part of the token.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import math
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from yamlboard.access import Embed

TYPE = "yamlboard-embed+jwt"  # another token signed with the same key is not one of ours (RFC 8725, 3.11)
MAX_LIFETIME = 300  # seconds between `iat` and `exp`: how long a reader who left the application may still see rows
LEEWAY = 30  # seconds the application's clock may be ahead of the board's
MAX_LENGTH = 8192  # characters of a token: more is not read
MAX_KEYS = 20
ISSUER_PREFIX = "embed:"  # before the application's name in the reader's claims: no identity provider's issuer has it
PACKAGES = ("joserfc",)  # of the `auth` extra
# By the key's type, never by what the token says: with a shared secret the board could sign as the application.
_ALGORITHMS = {"EC": "ES256", "RSA": "RS256"}
_RSA_BITS = 2048
_PRIVATE = {"d", "p", "q", "dp", "dq", "qi", "oth", "k"}
# A header that brings or points to a key, or that asks for something else of whoever reads it.
_REFUSED_HEADERS = {"jwk", "jku", "x5u", "x5c", "crit", "b64", "zip", "enc"}
_EMAIL = re.compile(r"[!-?A-~]+@[!-?A-~]+")  # ASCII without a space: a look-alike letter is another address
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_NAME_MAX, _SUBJECT_MAX = 200, 255


class Refused(ValueError):
    """The token gives no identity. The message is for the log, not for the reader."""


class KeysError(ValueError):
    """The application's file of public keys cannot be used."""


@dataclass(frozen=True)
class Identity:
    """A reader the application vouches for, until ``ends`` (seconds, as ``time.time``)."""

    issuer: str
    subject: str
    email: str
    name: str
    ends: float

    @property
    def key(self) -> tuple[str, str, str]:
        """Who this is, and the email that ``access.yml`` reads."""
        return self.issuer, self.subject, self.email

    @property
    def claims(self) -> dict[str, Any]:
        """As an ID token's, for ``access.reader``: the signature is the application's word for the email."""
        return {"iss": ISSUER_PREFIX + self.issuer, "sub": self.subject, "email": self.email, "email_verified": True,
                "name": self.name}


def public_keys(path: Path) -> dict[str, dict[str, Any]]:
    """The JWK Set at ``path``, by ``kid``. ``KeysError`` for one key that should not be there: a private one above all."""
    try:
        keys = json.loads(path.read_text(encoding="utf-8"))["keys"]
    except OSError as e:
        raise KeysError(f"the file of keys cannot be read ({type(e).__name__})") from None
    except (ValueError, TypeError, KeyError, RecursionError):
        raise KeysError("the file of keys is not a JWK Set, `{\"keys\": [...]}`") from None
    if not isinstance(keys, list) or not all(isinstance(k, dict) for k in keys) or not 0 < len(keys) <= MAX_KEYS:
        raise KeysError(f"the file of keys needs 1 to {MAX_KEYS} keys")
    out: dict[str, dict[str, Any]] = {}
    for k in keys:
        if _PRIVATE & set(k) or k.get("kty") == "oct":
            raise KeysError("the file of keys holds a private or shared key: the board needs the public ones alone")
        kid = k.get("kid")
        if not isinstance(kid, str) or not kid or kid in out:
            raise KeysError("each key needs a `kid` of its own")
        if not isinstance(k.get("kty"), str) or k["kty"] not in _ALGORITHMS or (k["kty"] == "EC" and k.get("crv") != "P-256"):
            raise KeysError("a key is neither an EC key on P-256 nor an RSA key")
        if k["kty"] == "RSA" and int.from_bytes(_bytes(k.get("n"), KeysError), "big").bit_length() < _RSA_BITS:
            raise KeysError(f"an RSA key has fewer than {_RSA_BITS} bits")
        if k.get("use", "sig") != "sig" or k.get("alg", _ALGORITHMS[k["kty"]]) != _ALGORITHMS[k["kty"]]:
            raise KeysError("a key is for another use or algorithm than signing with ES256 or RS256")
        try:
            _imported(k)
        except ImportError:  # `validate` without the `auth` extra: the board itself has it
            pass
        except Exception as e:  # noqa: BLE001 — a member that is missing or no number, a point off the curve
            raise KeysError(f"the key {kid!r} cannot be used ({type(e).__name__})") from None
        out[kid] = k
    return out


def _imported(key: dict[str, Any]) -> Any:
    from joserfc.jwk import ECKey, RSAKey  # the `auth` extra

    found = {"EC": ECKey, "RSA": RSAKey}[key["kty"]].import_key(key)
    _ = found.public_key  # some versions read the numbers only now
    return found


def verify(token: Any, hosts: Iterable[Embed], folder: Path, nonce: str, now: float | None = None) -> Identity:
    """The reader ``token`` names, as one of ``hosts`` (``access.yml`` `embed`) signed it in answer to ``nonce``. The files
    of keys, in ``folder``, are read each time: a key added or removed counts at once. ``Refused`` for anything else."""
    now = time.time() if now is None else now
    if not isinstance(token, str) or len(token) > MAX_LENGTH or token.count(".") != 2:
        raise Refused("not a token")
    header, said = (_object(part) for part in token.split(".")[:2])
    if header.get("typ") != TYPE:
        raise Refused("typ")
    if _REFUSED_HEADERS & set(header):
        raise Refused("header")
    host = next((h for h in hosts if h.issuer == said.get("iss")), None)  # to choose the keys: checked again once signed
    if host is None:
        raise Refused("iss")
    try:
        key = public_keys(folder / host.keys).get(header["kid"]) if isinstance(header.get("kid"), str) else None
    except KeysError as e:
        raise Refused(str(e)) from None
    if key is None:
        raise Refused("kid")
    if header.get("alg") != _ALGORITHMS[key["kty"]]:
        raise Refused("alg")
    return _identity(_signed(token, key), host, nonce, now)


def _signed(token: str, key: dict[str, Any]) -> dict[str, Any]:
    """The claims of ``token``, once its signature by ``key`` is checked."""
    from joserfc import jwt  # the `auth` extra

    try:
        return jwt.decode(token, _imported(key), algorithms=[_ALGORITHMS[key["kty"]]]).claims
    except Exception as e:  # noqa: BLE001 — whatever it is, the token is not good; its message may quote it
        raise Refused(f"signature ({type(e).__name__})") from None


def _identity(claims: dict[str, Any], host: Embed, nonce: str, now: float) -> Identity:
    for name, expected in (("iss", host.issuer), ("aud", host.audience), ("nonce", nonce)):
        given = claims.get(name)  # `aud` as a list is refused: a token for several is a token another may use
        if not expected or not isinstance(given, str) or not hmac.compare_digest(given.encode("utf-8", "surrogatepass"), expected.encode()):
            raise Refused(name)
    iat, exp, nbf = (claims.get(n) for n in ("iat", "exp", "nbf"))
    if not all(isinstance(t, int | float) and not isinstance(t, bool) for t in (iat, exp, 0 if nbf is None else nbf)):
        raise Refused("iat or exp")
    try:
        iat, exp, nbf = float(iat), float(exp), float(iat if nbf is None else nbf)
    except OverflowError:  # an integer of hundreds of digits
        raise Refused("lifetime") from None
    if not all(map(math.isfinite, (iat, exp, nbf))) or not 0 < exp - iat <= MAX_LIFETIME:
        raise Refused("lifetime")
    if max(iat, nbf) > now + LEEWAY:
        raise Refused("not yet valid")
    if exp <= now:
        raise Refused("expired")
    subject, email, name = claims.get("sub"), claims.get("email"), claims.get("name")
    if not isinstance(subject, str) or not 0 < len(subject) <= _SUBJECT_MAX or _CONTROL.search(subject):
        raise Refused("sub")
    if not isinstance(email, str) or len(email) > 254 or not _EMAIL.fullmatch(email):
        raise Refused("email")
    email = email.lower()
    if not host.vouches(email):
        raise Refused("email outside the application's domains")
    name = _CONTROL.sub(" ", name).strip()[:_NAME_MAX] if isinstance(name, str) else ""
    # Never past what a token of now could give, were the application's clock ahead.
    return Identity(host.issuer, subject, email, name, float(min(exp, now + MAX_LIFETIME)))


def _object(part: str) -> dict[str, Any]:
    try:
        found = json.loads(_bytes(part, Refused))
    except Refused:
        raise
    except (ValueError, RecursionError):
        raise Refused("not a token") from None
    if not isinstance(found, dict):
        raise Refused("not a token")
    return found


def _bytes(text: Any, error: type[ValueError]) -> bytes:
    try:
        return base64.b64decode(text.encode("ascii") + b"=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (AttributeError, UnicodeEncodeError, binascii.Error):
        raise error("not base64url") from None
