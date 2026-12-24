"""Check the token by which a host application says who the reader is (docs/design/embedding.md). No Streamlit here.

The host signs, with a private key that never leaves it, a JWT naming the reader; the board holds public keys only.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

ALGORITHMS = ["ES256", "RS256"]  # asymmetric only: with HS256 the board could sign as the host
TYPE = "yamlboard-embed+jwt"  # an ID token or another JWT signed by the same key is not one of ours (RFC 8725, 3.11)
MAX_LIFETIME = 300  # seconds between iat and exp: proposed, a choice and not a measurement
LEEWAY = 30  # seconds the two clocks may differ: proposed, a choice and not a measurement
KEPT = ("iss", "sub", "email", "name")  # `hd`, `tid`, `groups`, `roles` would grant rights in access.py


class Refused(ValueError):
    """The token gives no identity. The message is for the log: it names the reason, never the token."""


@dataclass(frozen=True)
class Host:
    """One application allowed to embed the board."""

    issuer: str
    audience: str
    origins: tuple[str, ...]
    keys: Path  # a JWK Set of public keys
    domains: tuple[str, ...]  # the email domains this host may vouch for


def public_keys(path: Path) -> KeySet:
    """The host's keys, read again for each token: a key added or removed counts at once."""
    keys = json.loads(path.read_text(encoding="utf-8"))["keys"]
    if any("d" in k or k.get("kty") == "oct" for k in keys):
        raise Refused("the key file holds a private or symmetric key")
    if not all(k.get("kid") for k in keys):
        raise Refused("a key without kid")
    return KeySet.import_key_set({"keys": keys})


def verify(token: str, host: Host, nonce: str, now: float | None = None) -> tuple[dict[str, Any], float]:
    """The claims the board keeps, and when they stop counting. ``nonce`` is the session's own: a token answers one
    request of one session, so a copy is worth nothing elsewhere."""
    now = time.time() if now is None else now
    try:
        decoded = jwt.decode(token, public_keys(host.keys), algorithms=ALGORITHMS)
    except (JoseError, ValueError, TypeError, KeyError) as e:
        if isinstance(e, Refused):
            raise
        raise Refused(f"signature: {type(e).__name__}") from e
    header, claims = decoded.header, decoded.claims
    if header.get("typ") != TYPE:
        raise Refused("typ")
    if not header.get("kid"):
        raise Refused("kid")
    for name, expected in (("iss", host.issuer), ("aud", host.audience), ("nonce", nonce)):
        if not expected or claims.get(name) != expected:
            raise Refused(name)
    iat, exp = claims.get("iat"), claims.get("exp")
    if not all(isinstance(t, (int, float)) and not isinstance(t, bool) for t in (iat, exp)):
        raise Refused("iat or exp missing")
    if iat > now + LEEWAY:
        raise Refused("iat in the future")
    if exp <= now - LEEWAY:
        raise Refused("expired")
    if not 0 < exp - iat <= MAX_LIFETIME:
        raise Refused("lifetime")
    return _identity(claims, host), exp


def _identity(claims: Mapping[str, Any], host: Host) -> dict[str, Any]:
    email = claims.get("email")
    if not claims.get("sub") or not isinstance(email, str) or email.count("@") != 1:
        raise Refused("sub or email missing")
    if email.rpartition("@")[2].strip().lower() not in host.domains:
        raise Refused("email outside the domains this host vouches for")
    # The signature is the host's word for the email: what `email_verified` says of an identity provider's.
    return {k: claims[k] for k in KEPT if claims.get(k)} | {"email_verified": True}
