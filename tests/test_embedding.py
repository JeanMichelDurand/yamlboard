"""Embedding: the application's token (``embed_token``), a frame's session (``embedding``) and what the board lets it see.
No browser and no page here: the frame's page and its component have their own tests."""

import ast
import base64
import hashlib
import hmac
import importlib.util
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
from pydantic import ValidationError

from yamlboard import access, cli, embed_token
from yamlboard import query as q
from yamlboard.access import REFUSED, Access, Embed, can_see
from yamlboard.embed_token import Identity, KeysError, Refused, public_keys, verify

pytest.importorskip("joserfc", reason="the auth extra")
from joserfc import jwt
from joserfc.jwk import ECKey, OctKey, OKPKey, RSAKey

SRC = Path(__file__).parents[1] / "src" / "yamlboard"
NOW = 1_800_000_000
PORTAL, BOARD = "https://portal.example.com", "https://board.example.com"
KEY = ECKey.generate_key("P-256", {"kid": "k1"}, private=True)
OTHER = ECKey.generate_key("P-256", {"kid": "k1"}, private=True)
RSA = RSAKey.generate_key(2048, {"kid": "r1"}, private=True)
HOST = Embed(issuer=PORTAL, audience=BOARD, origins=(PORTAL,), keys="keys.json", domains=("example.com",))


def write_keys(folder, *keys, name="keys.json", private=False):
    (folder / name).write_text(json.dumps({"keys": [k.as_dict(private=private) for k in keys]}))


@pytest.fixture
def keys(tmp_path):
    write_keys(tmp_path, KEY, RSA)
    return tmp_path


def token(key=KEY, header=None, now=NOW, **claims) -> str:
    body = {"iss": PORTAL, "aud": BOARD, "sub": "1", "nonce": "n", "email": "ana@example.com", "iat": now, "exp": now + 60,
            **claims}
    alg = "RS256" if key is RSA else "ES256"
    return jwt.encode({"alg": alg, "kid": "r1" if key is RSA else "k1", "typ": embed_token.TYPE, **(header or {})},
                      {k: v for k, v in body.items() if v is not None}, key)


def part(value) -> str:
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def why(folder, bad, hosts=(HOST,), nonce="n", now=NOW) -> str:
    with pytest.raises(Refused) as e:
        verify(bad, hosts, folder, nonce, now)
    return str(e.value)


# --- the token ---


@pytest.mark.parametrize("key", [KEY, RSA])
def test_a_good_token_gives_the_email_and_nothing_that_grants_rights(keys, key):
    who = verify(token(key, email="Ana@Example.com", name="Ana\nB", hd="hq.example.com", groups=["g"], roles=["r"], tid="t"),
                 [HOST], keys, "n", NOW)
    assert who == Identity(PORTAL, "1", "ana@example.com", "Ana B", NOW + 60)
    assert who.claims == {"iss": "embed:" + PORTAL, "sub": "1", "email": "ana@example.com", "email_verified": True, "name": "Ana B"}
    reader = access.reader(who.claims)
    assert (reader.email, reader.domain, reader.groups, reader.roles) == ("ana@example.com", "example.com", frozenset(), frozenset())


@pytest.mark.parametrize(("claims", "reason"), [
    ({"iss": "https://other.example.com"}, "iss"), ({"iss": None}, "iss"), ({"iss": [PORTAL]}, "iss"),
    ({"aud": "https://other.example.com"}, "aud"), ({"aud": None}, "aud"), ({"aud": [BOARD]}, "aud"),
    ({"nonce": "old"}, "nonce"), ({"nonce": None}, "nonce"), ({"nonce": 1}, "nonce"), ({"nonce": "é"}, "nonce"),
    ({"iat": NOW - 200, "exp": NOW - 100}, "expired"), ({"iat": NOW - 60, "exp": NOW}, "expired"),
    ({"exp": None}, "iat or exp"), ({"iat": None}, "iat or exp"), ({"exp": str(NOW + 60)}, "iat or exp"), ({"iat": True}, "iat or exp"),
    ({"exp": NOW + 301}, "lifetime"), ({"exp": NOW - 1}, "lifetime"), ({"exp": 10**400}, "lifetime"),
    ({"iat": 10**400, "exp": 1.5}, "lifetime"), ({"iat": 1.5, "exp": 10**400}, "lifetime"), ({"nbf": 10**400}, "lifetime"), ({"nbf": -10**400}, "lifetime"),
    *(({name: value}, "lifetime") for name in ("iat", "exp", "nbf") for value in (float("nan"), float("inf"), float("-inf"))),
    ({"exp": float("nan")}, "lifetime"), ({"iat": float("-inf")}, "lifetime"),
    ({"iat": NOW + 31, "exp": NOW + 90}, "not yet valid"), ({"nbf": NOW + 31}, "not yet valid"), ({"nbf": "x"}, "iat or exp"),
    ({"sub": None}, "sub"), ({"sub": ""}, "sub"), ({"sub": 1}, "sub"), ({"sub": "a\nb"}, "sub"), ({"sub": "a" * 256}, "sub"),
    ({"email": None}, "email"), ({"email": ["ana@example.com"]}, "email"), ({"email": "ana"}, "email"),
    ({"email": "ana@evil.org@example.com"}, "email"), ({"email": "ana@example.com "}, "email"), ({"email": "ana@example.com\n"}, "email"),
    ({"email": "\u0430na@example.com"}, "email"), ({"email": "ana@ex\u0430mple.com"}, "email"),
    ({"email": "ana@example.org"}, "outside"), ({"email": "ana@sub.example.com"}, "outside"), ({"email": "ana@notexample.com"}, "outside")])
def test_a_wrong_claim_is_refused(keys, claims, reason):
    assert reason in why(keys, token(**claims))


def test_a_clock_a_little_ahead_is_accepted_and_gives_no_more_time(keys):
    assert verify(token(iat=NOW + 30, exp=NOW + 330), [HOST], keys, "n", NOW).ends == NOW + 300


@pytest.mark.parametrize(("header", "reason"), [
    ({"typ": "JWT"}, "typ"), ({"typ": None}, "typ"), ({"kid": "k9"}, "kid"), ({"kid": None}, "kid"), ({"kid": ["k1"]}, "kid"),
    ({"alg": "RS256"}, "alg"), ({"alg": "ES384"}, "alg"), ({"alg": "none"}, "alg"), ({"alg": "HS256"}, "alg"), ({"alg": None}, "alg"),
    ({"jwk": OTHER.as_dict(private=False)}, "header"), ({"jku": "https://evil.example.org/k"}, "header"), ({"x5u": "x"}, "header"),
    ({"x5c": ["x"]}, "header"), ({"crit": ["exp"]}, "header"), ({"zip": "DEF"}, "header")])
def test_a_wrong_header_is_refused_before_any_signature(keys, monkeypatch, header, reason):
    monkeypatch.setattr(embed_token, "_signed", lambda *a: pytest.fail("the signature was checked"))
    head = {k: v for k, v in {"alg": "ES256", "kid": "k1", "typ": embed_token.TYPE, **header}.items() if v is not None}
    assert reason in why(keys, ".".join([part(head), *token().split(".")[1:]]))


def test_a_wrong_signature_is_refused(keys):
    head, body, sign = token().split(".")
    other_body = part({**json.loads(base64.urlsafe_b64decode(body + "==")), "email": "boss@example.com"})
    for bad in (token(OTHER), f"{head}.{other_body}.{sign}", f"{head}.{body}.", f"{head}.{body}.{'A' * len(sign)}"):
        assert why(keys, bad).startswith("signature (")


def test_a_public_key_used_as_a_shared_secret_is_refused(keys):
    head = part({"alg": "HS256", "typ": embed_token.TYPE, "kid": "k1"})
    signed = f"{head}.{token().split('.')[1]}"
    for secret in (KEY.as_pem(private=False), (keys / "keys.json").read_bytes()):
        assert why(keys, f"{signed}.{part(hmac.new(secret, signed.encode(), hashlib.sha256).digest())}") == "alg"


@pytest.mark.parametrize("bad", ["", "a", "a.b", "a.b.c.d", "é.b.c", "..", None, 5, {"token": "x"}, "W10.e30.", "bnVsbA.e30.", "e30.W10.",
                                 "x" * 9000, "a." * 5000, part(b"[" * 3000) + ".e30.x"])
def test_what_is_no_token_is_refused(keys, bad):
    assert why(keys, bad) in ("not a token", "not base64url", "typ")


def test_the_reason_never_quotes_the_token(keys):
    for claims in ({"sub": "secret\n"}, {"email": "secret@evil.org"}, {"aud": "secret"}, {"nonce": "secret"}, {"iss": "secret"}):
        assert "secret" not in why(keys, token(**claims))


def test_each_application_signs_with_its_own_keys(keys):
    shop = Embed(issuer="https://shop.example.org", audience=BOARD, origins=("https://shop.example.org",), keys="shop.json",
                 domains=("example.org",))
    write_keys(keys, OTHER, name="shop.json")
    assert verify(token(OTHER, iss=shop.issuer, email="bob@example.org"), [HOST, shop], keys, "n", NOW).issuer == shop.issuer
    assert why(keys, token(OTHER), [HOST, shop]).startswith("signature")  # says it is the portal
    assert "outside" in why(keys, token(OTHER, iss=shop.issuer), [HOST, shop])  # vouches for the portal's reader


# --- the keys ---


def test_a_key_added_or_removed_counts_at_once(keys):
    new = ECKey.generate_key("P-256", {"kid": "k2"}, private=True)
    write_keys(keys, KEY, new)
    assert verify(token(new, {"kid": "k2"}), [HOST], keys, "n", NOW)
    assert verify(token(), [HOST], keys, "n", NOW)
    write_keys(keys, new)
    assert why(keys, token()) == "kid"


def test_a_file_of_keys_that_should_not_be_there(tmp_path):
    small = {**RSA.as_dict(private=False), "n": part(b"\x80" + b"\x01" * 127)}
    good = KEY.as_dict(private=False)
    for content, reason in [
            ({"keys": [KEY.as_dict(private=True)]}, "private"), ({"keys": [good, RSA.as_dict(private=True)]}, "private"),
            ({"keys": [OctKey.generate_key(256, {"kid": "o"}).as_dict(private=True)]}, "shared"),
            ({"keys": [{"kty": "oct", "kid": "o"}]}, "shared"), ({"keys": []}, "1 to 20"), ({"keys": [good] * 21}, "1 to 20"),
            ({"keys": [good, good]}, "kid"), ({"keys": [{k: v for k, v in good.items() if k != "kid"}]}, "kid"),
            ({"keys": [ECKey.generate_key("P-384", {"kid": "a"}).as_dict(private=False)]}, "P-256"),
            ({"keys": [OKPKey.generate_key("Ed25519", {"kid": "a"}).as_dict(private=False)]}, "P-256"),
            ({"keys": [small]}, "2048"), ({"keys": [{"kty": "RSA", "kid": "a"}]}, "base64url"),
            ({"keys": [{**good, "use": "enc"}]}, "another use"), ({"keys": [{**good, "alg": "ES384"}]}, "another use"),
            ({"keys": [{**good, "kty": ["EC"]}]}, "P-256"), ({"keys": [{**good, "x": 5}]}, "cannot be used"),
            ({"keys": [{**good, "x": good["y"]}]}, "cannot be used"), ({"keys": [{k: v for k, v in good.items() if k != "x"}]}, "cannot be used"),
            ({"keys": [{k: v for k, v in RSA.as_dict(private=False).items() if k != "e"}]}, "cannot be used"),
            ([good], "JWK Set"), ({}, "JWK Set"), ({"keys": ["x"]}, "1 to 20")]:
        (tmp_path / "keys.json").write_text(json.dumps(content))
        with pytest.raises(KeysError, match=reason):
            public_keys(tmp_path / "keys.json")
        assert reason in why(tmp_path, token())
    (tmp_path / "keys.json").write_text("{")
    assert "JWK Set" in why(tmp_path, token())
    (tmp_path / "keys.json").unlink()
    assert "cannot be read" in why(tmp_path, token())


# --- access.yml ---

EMBED = {"issuer": PORTAL, "audience": BOARD, "origins": [PORTAL], "keys": "keys.json", "domains": ["@Example.com"]}


def test_embed_in_access_yml():
    rules = Access.model_validate({"embed": [EMBED]})
    assert rules.providers == {} and rules.embed == (HOST,)
    assert rules.vouched(PORTAL, "ana@example.com")
    assert not rules.vouched(PORTAL, "ana@example.org") and not rules.vouched("https://x.example.com", "ana@example.com")


@pytest.mark.parametrize(("over", "reason"), [
    *(({"origins": [o]}, "a site such as") for o in (
        "https://*.example.com", "*", "https://portal.example.com/", "https://portal.example.com/app", "http://portal.example.com",
        "portal.example.com", "https://Portal.example.com", "https://a.example.com https://evil.org", "https://a.example.com;", "null",
        "https://a.example.com:0", "https://u@a.example.com", "https://a.example.com\n")),
    ({"origins": []}, "origins"), ({"domains": []}, "domains"), ({"issuer": ""}, "issuer"), ({"audience": "a b"}, "audience"),
    ({"keys": ""}, "keys"), ({"groups": ["g"]}, "groups")])
def test_embed_that_is_refused(over, reason):
    with pytest.raises(ValidationError, match=reason):
        Access.model_validate({"embed": [{**EMBED, **over}]})


def test_access_yml_needs_someone_who_says_who():
    for data in ({}, {"embed": []}, {"providers": {}}, {"providers": {}, "embed": [EMBED]}):
        with pytest.raises(ValidationError, match="providers"):
            Access.model_validate(data)
    with pytest.raises(ValidationError, match="same `issuer`"):
        Access.model_validate({"embed": [EMBED, EMBED]})
    assert Access.model_validate({"embed": [{**EMBED, "origins": ["http://localhost:4200", "https://a.example.com:8443"]}]})


def test_validate_says_when_it_cannot_check_the_keys(keys, capsys, monkeypatch):
    (keys / "access.yml").write_text(json.dumps({"embed": [EMBED]}))
    find = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "joserfc" else find(name, *a))
    assert cli.main(["validate", str(keys)]) == 0
    assert "not fully checked" in capsys.readouterr().err


def test_validate_reads_the_keys(keys, capsys):
    (keys / "access.yml").write_text(json.dumps({"embed": [EMBED]}))
    assert cli.main(["validate", str(keys)]) == 0
    assert f"embedded in {PORTAL}" in capsys.readouterr().out
    write_keys(keys, KEY, private=True)
    assert cli.main(["validate", str(keys)]) != 0
    assert "holds a private or shared key" in "".join(capsys.readouterr())


# --- a frame's session ---


REPORT = "id: {id}\ntitle: {id}\nsql: {sql}\nresult_columns: [{{name: a}}]\n"


@pytest.fixture
def folder(keys, monkeypatch):
    from yamlboard import board

    write = lambda name, **k: (keys / f"{name}.yml").write_text(REPORT.format(id=name, sql=k.pop("sql", "select 1 as a")) + k.pop("more", ""))
    write("open")
    write("secret", more="rights: [boss]\n")
    write("mine", sql="select a from (values ('North'), ('South')) t(a) where a in (:reader_regions)")
    rules(keys)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(keys))
    monkeypatch.delenv("YAMLBOARD_IMPORT", raising=False)
    monkeypatch.setenv("YAMLBOARD_STORE", "postgresql://nobody@127.0.0.1:1/none")
    board._access.clear()
    board._workspace.clear()
    return keys


def rules(folder, **over):
    (folder / "access.yml").write_text(json.dumps({
        "embed": [EMBED], "rights": {"boss": {"emails": ["bob@example.com"]}}, "profiles": {"admin": {"domains": ["example.com"]}},
        "reader": {"regions": [{"values": ["North"], "emails": ["ana@example.com"]}, {"values": ["South"], "emails": ["bob@example.com"]}]},
        **over}))


class Stopped(Exception):
    pass


@pytest.fixture
def frame(folder, monkeypatch):
    """The board's functions in one session of a frame, whose clock the test sets; nothing is drawn."""
    from yamlboard import board, embedding

    state, said, clock = {}, [], SimpleNamespace(now=float(NOW))
    fake = SimpleNamespace(session_state=state, user=SimpleNamespace(is_logged_in=True, to_dict=lambda: {
        "iss": "https://accounts.google.com", "sub": "9", "email": "bob@example.com", "email_verified": True}))

    def stop(*a, **k):
        raise Stopped

    fake.stop = fake.rerun = stop
    for name in ("error", "warning", "info"):
        setattr(fake, name, lambda text, **k: said.append(text))
    monkeypatch.setattr(board, "st", fake)
    monkeypatch.setattr(embedding, "st", fake)
    monkeypatch.setattr(embedding.time, "time", lambda: clock.now)
    monkeypatch.setattr(board, "cache_key", lambda *a, **k: None)
    ran = []
    monkeypatch.setattr(board, "_query", lambda place, sql, binds: ran.append(binds) or __import__("pandas").DataFrame({"a": [1]}))

    def gate(frame=True) -> bool:
        try:
            board.gate(frame) if frame else board.gate()
        except Stopped:
            return False
        return True

    def hand(**claims) -> bool:
        return embedding.hand(token(now=int(clock.now), **{"nonce": embedding.nonce(), **claims}), access.load(folder), folder)

    return SimpleNamespace(board=board, embedding=embedding, state=state, said=said, clock=clock, gate=gate, hand=hand, ran=ran, folder=folder)


def sees(f) -> set[str]:
    return set(f.board.workspace().reports)


def shut(f) -> bool:
    """Nothing opens: no report, no value, no name, no query."""
    b = f.board
    before = len(f.ran)
    for ask in (b.reader_values, b.logged_reader, lambda: b.fetch("duckdb:///:memory:", "select 1 as a", {}),
                lambda: b.resolved_columns("duckdb:///:memory:", b._every(f.folder).reports["open"].model_dump_json(), {})):
        with pytest.raises(q.NotAllowed):
            ask()
    return b.held_rights() is REFUSED and not sees(f) and b.hidden_reports() == {"open", "secret", "mine"} and len(f.ran) == before


def test_nobody_yet_sees_nothing(frame):
    assert not frame.gate()
    assert shut(frame)
    assert "opens inside its application" in frame.said[-1]


def test_each_reader_has_their_own_rights_and_rows(frame):
    frame.gate()
    assert frame.hand()
    assert shut(frame)  # until `gate` has read their rights
    assert frame.gate()
    assert sees(frame) == {"open", "mine"} and frame.board.hidden_reports() == {"secret"}
    assert frame.board.reader_values()["regions"] == ("North",)
    frame.board.fetch("duckdb:///:memory:", "select 1 as a", {})
    assert len(frame.ran) == 1


def test_the_sign_in_cookie_counts_for_nothing_in_a_frame(frame):
    """``st.user`` is Bob, signed in on the board itself: the frame does not know it."""
    assert not frame.gate()
    assert frame.board.claims() is None and shut(frame)


def test_a_frame_has_no_profile_and_no_storage(frame):
    from yamlboard import store

    frame.gate(), frame.hand(), frame.gate()
    who = frame.board.person()
    assert who.profile is store.Profile.READER  # `access.yml` makes the whole domain admins
    assert who.issuer == "embed:" + PORTAL
    assert frame.board.storage() is None


def test_the_time_ends_without_the_browser(frame):
    frame.gate(), frame.hand(), frame.gate()
    frame.clock.now = NOW + 59
    assert sees(frame) == {"open", "mine"}
    frame.clock.now = NOW + 60
    assert shut(frame)
    with pytest.raises(Stopped):  # a fragment asks for the whole page again
        frame.board.recheck(frame.board._every(frame.folder).reports["open"])
    assert not frame.gate()


def test_a_renewal_goes_on_and_a_new_email_waits_for_gate(frame):
    frame.gate(), frame.hand(), frame.gate()
    frame.clock.now = NOW + 30
    assert frame.hand()
    assert sees(frame) == {"open", "mine"}  # the same reader: the page is not run again
    frame.clock.now = NOW + 80
    assert sees(frame) == {"open", "mine"}
    assert frame.hand(email="ana.b@example.com")
    assert shut(frame)
    assert frame.gate()
    assert frame.board.reader_values()["regions"] == ()


def test_a_token_is_good_once(frame):
    frame.gate()
    asked = frame.embedding.nonce()
    assert frame.hand(nonce=asked)
    assert not frame.hand(nonce=asked)
    assert frame.embedding.nonce() != asked


def test_a_nonce_is_spent_by_a_bad_token_too(frame):
    frame.gate()
    asked = frame.embedding.nonce()
    assert not frame.hand(nonce=asked, aud="other")
    assert not frame.hand(nonce=asked)


def test_a_bad_token_takes_nothing_from_a_reader_who_is_there(frame):
    frame.gate(), frame.hand(), frame.gate()
    assert not frame.hand(aud="other")
    assert sees(frame) == {"open", "mine"}


def test_three_bad_tokens_close_the_session(frame, monkeypatch, caplog):
    frame.gate()
    for _ in range(3):
        assert not frame.hand(aud="secret-aud")
    assert frame.embedding.closed()
    monkeypatch.setattr(frame.embedding, "verify", lambda *a: pytest.fail("one more token was checked"))
    assert not frame.hand()
    assert not frame.gate()
    assert "did not prove who you are" in frame.said[-1]
    assert caplog.text.count("embed token refused: aud") == 3
    assert "no other is taken" in caplog.text and "secret-aud" not in caplog.text


def test_another_reader_finds_nothing_of_the_first(frame):
    frame.gate(), frame.hand(), frame.gate()
    frame.state["open:filter"] = "Ana's customer"
    assert frame.hand(sub="2", email="bob@example.com")
    assert "open:filter" not in frame.state
    assert shut(frame)
    frame.gate()
    assert sees(frame) == {"open", "secret", "mine"} and frame.board.reader_values()["regions"] == ("South",)


def test_another_reader_after_the_end_finds_nothing_either(frame):
    frame.gate(), frame.hand(), frame.gate()
    frame.state["open:filter"] = "Ana's customer"
    frame.embedding.end()
    assert shut(frame)
    assert frame.hand(sub="2", email="bob@example.com") and "open:filter" not in frame.state


def test_a_changed_access_yml_counts_for_a_frame(frame):
    frame.gate(), frame.hand(), frame.gate()
    for over in ({"allow": {"emails": ["bob@example.com"]}}, {"embed": [{**EMBED, "domains": ["example.org"]}]},
                 {"embed": [], "providers": ["google"]}):
        rules(frame.folder, **over)
        frame.board._access.clear()
        assert not frame.gate(), over
        assert shut(frame)
        rules(frame.folder)
        frame.board._access.clear()
        assert frame.gate()


@pytest.mark.parametrize("breaks", [lambda f: (f / "access.yml").write_text("a: ["), lambda f: (f / "access.yml").unlink()])
def test_without_rules_a_frame_shows_nothing(frame, breaks, caplog):
    """No access.yml is a public board, but not here."""
    frame.gate(), frame.hand(), frame.gate()
    breaks(frame.folder)
    frame.board._access.clear()
    assert not frame.gate()
    assert shut(frame)
    assert frame.said[-1] == "This board does not open inside another application."
    assert "embedding is off" in caplog.text


def test_without_the_package_a_frame_shows_nothing(frame, monkeypatch):
    monkeypatch.setattr(frame.board, "missing_auth_packages", lambda needed=(): ["joserfc"])
    assert not frame.gate()
    assert shut(frame)


def test_a_session_is_of_one_kind(frame):
    frame.gate(), frame.hand(), frame.gate()
    assert not frame.gate(frame=False)
    with pytest.raises(q.NotAllowed):
        frame.board.reader_values()


def test_a_direct_visit_takes_no_token(frame):
    frame.gate(frame=False)
    assert "opens inside its application" in frame.said[-1]  # no provider in access.yml
    assert not frame.hand()
    assert shut(frame)
    assert not frame.gate(frame=True)


def test_a_direct_visitor_who_is_refused_holds_refused(frame, monkeypatch):
    """Without a right in the session, the board has no access control: nothing may stop `gate` in that state."""
    rules(frame.folder, providers=["google"])
    frame.board._access.clear()
    monkeypatch.setattr(frame.board, "missing_auth_packages", lambda needed=(): ["authlib"])
    assert not frame.gate(frame=False)
    assert shut(frame)


def test_the_log_names_the_reader_and_never_the_token(frame, caplog):
    caplog.set_level(logging.DEBUG)
    frame.gate(), frame.hand(), frame.gate()
    assert f"application {PORTAL}, reader '1', ana@example.com" in caplog.text
    assert "eyJ" not in caplog.text and "eyJ" not in repr(frame.state)


# --- what a reader holds ---


@pytest.fixture
def trail(frame, tmp_path_factory, monkeypatch):
    """The audit trail's lines."""
    from yamlboard import audit

    path = tmp_path_factory.mktemp("audit") / "audit.jsonl"
    monkeypatch.setattr(audit, "_target", str(path))
    frame.board.st.query_params = {}
    return lambda: [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def told(lines) -> list[tuple]:
    return [(x["event"], x["outcome"], x["reason"], x["email"], x["report"]) for x in lines]


def test_the_audit_trail_has_each_reader_of_a_frame(frame, trail):
    frame.gate(), frame.gate()
    assert trail() == []  # nobody yet: nothing to record
    frame.hand(), frame.gate(), frame.gate()
    frame.hand(sub="2", email="bob@example.com"), frame.gate()
    assert told(trail()) == [("sign_in", "ok", None, "ana@example.com", None), ("sign_in", "ok", None, "bob@example.com", None)]
    assert len({x["session"] for x in trail()}) == 2


def test_the_audit_trail_of_what_a_frame_refuses(frame, trail):
    frame.gate(), frame.hand(), frame.gate()
    for asked in ("secret", "<typed>", "secret", ""):
        with pytest.raises(Stopped):
            frame.board.not_here("report", asked)
    assert len(set(frame.said[-4:])) == 1  # on the page, the same words
    assert told(trail())[1:] == [("read", "refused", "rights", "ana@example.com", "secret"),
                                 ("read", "refused", "unknown_report", "ana@example.com", None)]
    assert "typed" not in json.dumps(trail())
    rules(frame.folder, allow={"emails": ["bob@example.com"]})
    frame.board._access.clear()
    assert not frame.gate()
    assert told(trail())[-1] == ("sign_in", "refused", "account", "ana@example.com", None)


def test_what_ends_with_the_session_is_no_refused_request(frame, trail):
    """Shown on the page in place of a result, without a line naming nobody, nor an error of its own."""
    frame.gate(), frame.hand(), frame.gate()
    before = trail()
    frame.clock.now += 100
    with pytest.raises(q.NotAllowed) as e:
        frame.board.logged_reader()
    frame.board.refused_request(e.value)
    frame.board.refused_dashboard("D")
    assert trail()[:len(before)] == before and [x["event"] for x in trail()[len(before):]] == ["read"]  # the dashboard's
    assert trail()[-1]["email"] is None


def in_a_thread(fn):
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(fn).result()


def test_a_dashboard_s_thread_asks_nothing_for_the_next_reader(frame, trail):
    """Ana's cells wait their turn when Bob comes: they hold her values, and must not run nor be recorded as his."""
    frame.gate(), frame.hand(), frame.gate()
    hers = frame.board.for_cells()
    frame.hand(), frame.gate()  # her token renewed: she is still there

    def cell(asker):
        with asker():
            return frame.board.fetch("duckdb:///:memory:", "select 1 as a", {})

    assert len(in_a_thread(lambda: cell(hers))) == 1
    frame.hand(sub="2", email="bob@example.com"), frame.gate()
    ran, before = len(frame.ran), told(trail())
    with pytest.raises(q.NotAllowed):
        in_a_thread(lambda: cell(hers))
    with pytest.raises(q.NotAllowed), hers():
        frame.board.reader_values()
    assert len(frame.ran) == ran and told(trail()) == before
    assert len(in_a_thread(lambda: cell(frame.board.for_cells()))) == 1
    assert told(trail())[-1] == ("read", "ok", None, "bob@example.com", None)


def test_a_query_that_ends_after_its_reader_is_recorded_as_theirs(frame, trail, monkeypatch):
    frame.gate(), frame.hand(), frame.gate()
    hers, query = frame.board.for_cells(), frame.board._query

    def slow(*a):  # the next reader's page runs in a thread of its own
        in_a_thread(lambda: (frame.hand(sub="2", email="bob@example.com"), frame.gate()))
        return query(*a)

    monkeypatch.setattr(frame.board, "_query", slow)

    def cell():
        with hers():
            frame.board.fetch("duckdb:///:memory:", "select 1 as a", {})

    in_a_thread(cell)
    ana, bob, read = trail()
    assert (ana["email"], bob["email"], read["event"], read["email"]) == ("ana@example.com", "bob@example.com", "read", "ana@example.com")
    assert read["session"] == ana["session"] != bob["session"]


def test_a_frame_shows_nothing_that_cannot_be_recorded(frame, trail, monkeypatch, tmp_path):
    from yamlboard import audit

    frame.gate(), frame.hand()
    monkeypatch.setattr(audit, "_target", str(tmp_path))  # a folder
    assert not frame.gate()
    assert "its record cannot be written" in frame.said[-1]


def test_who_is_refused_can_still_sign_out(frame, trail, monkeypatch):
    """The button of the page that refuses them: its record names nobody, and must not stop it."""
    left = []
    monkeypatch.setattr(frame.board.st, "logout", lambda: left.append(1), raising=False)
    frame.state[frame.board.RIGHTS] = REFUSED
    frame.state["yb:embed"] = False
    frame.board._sign_out()
    assert left == [1] and told(trail()) == [("sign_out", "ok", None, None, None)]


def test_refused_is_neither_none_nor_empty():
    assert not can_see([], REFUSED) and not can_see(["a"], REFUSED)
    assert can_see([], frozenset()) and can_see(["a"], None)
    assert REFUSED is not None and REFUSED != frozenset()


def test_every_caller_asks_held_rights():
    """The rights in the session are read in one place, which knows of a frame's end. A new caller of ``can_see`` or a new
    reader of the session's rights comes here first: add it with its case."""
    callers, reads = set(), set()
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text("utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)] + [tree]:
            own = [n for n in ast.walk(fn)] if fn is not tree else [n for s in tree.body if not isinstance(s, ast.FunctionDef | ast.ClassDef)
                                                                     for n in ast.walk(s)]
            name = f"{path.relative_to(SRC)}:{getattr(fn, 'name', 'module')}"
            for n in own:
                if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == "can_see":
                    callers.add(name)
                if isinstance(n, ast.Name) and n.id == "RIGHTS" and isinstance(n.ctx, ast.Load):
                    reads.add(name)
                if isinstance(n, ast.Attribute) and n.attr == "RIGHTS":
                    reads.add(name)
    assert callers == {"board.py:workspace", "board.py:hidden_reports",
                       "board.py:_still_there",  # `recheck`, on the folder as it is now (tests/test_one_read.py)
                       "propose_dialog.py:_theirs",  # the report on the main branch, which may be newer than the board's
                       # the others have no session: `rights_of`, just read
                       "data_tests.py:seen", "send_cmd.py:opened", "reader_alerts_run.py:check"}
    assert reads == {"board.py:held_rights", "board.py:_signed_out", "board.py:_let_in", "board.py:_gate",
                     "board.py:_settle_version"}  # which only ever refuses: a deployed copy that is gone (tests/test_deployed.py)


# --- the start, and what runs outside the page ---


def served(app, path, raw=True) -> dict:
    """The headers ``app`` answers ``path`` with."""
    import asyncio

    sent = []

    async def send(message):
        sent.append(message)

    asyncio.run(app({"type": "http", "path": unquote(path), "raw_path": path.encode()} if raw else {"type": "http", "path": path}, None, send))
    return dict(sent[0]["headers"])


async def page(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": [(b"x", b"1")]})


def test_only_the_applications_frame_only_their_pages(folder, monkeypatch):
    from yamlboard import serve

    app = serve.FrameAncestors(page, str(folder))
    policy = lambda path: served(app, path)[b"content-security-policy"].decode()
    assert served(app, "/")[b"x"] == b"1"
    ours, theirs = "frame-ancestors 'self'", f"frame-ancestors {PORTAL}"
    # Streamlit's page shows the ordinary board for an address it does not know, and reads it as written
    for path in ("/x%2Fembed", "/%65mbed", "/x/embed", "/embed%2F", "/embed/", "//embed", "/embed%3Fx", "/x%2fembed-dashboard", "/", "/dashboard",
                 "/embed/x", "/embedded", "/static/js/a.js", "/base/path/embed"):
        assert policy(path) == ours, path
    for path in ("/embed", "/embed-dashboard"):
        assert policy(path) == theirs, path
    assert served(app, "/embed", raw=False)[b"content-security-policy"].decode() == ours  # a server that does not say
    with monkeypatch.context() as m:
        m.setattr(serve.st, "get_option", {"server.baseUrlPath": "/base/path/"}.get)
        for path in ("/base/path/embed", "/base/path/embed-dashboard"):
            assert policy(path) == theirs, path
        for path in ("/embed", "/base/embed", "/base/path%2Fembed", "/base%2Fpath/embed", "/base/path/x/embed", "/base/path"):
            assert policy(path) == ours, path
    for text in ("a: [", json.dumps({"providers": ["google"]})):  # broken, or no application any more
        (folder / "access.yml").write_text(text)
        app.read = 0.0
        assert policy("/embed") == "frame-ancestors 'none'"


@pytest.mark.parametrize(("access_yml", "script"), [
    (None, "app.py"), ("a: [", "app.py"), (json.dumps({"providers": ["google"]}), "app.py"),
    (json.dumps({"providers": ["google"], "embed": [EMBED]}), "serve.py"), (json.dumps({"embed": [EMBED]}), "serve.py")])
def test_only_embed_changes_how_the_board_starts(folder, monkeypatch, tmp_path_factory, access_yml, script):
    (folder / "access.yml").unlink()
    if access_yml:
        (folder / "access.yml").write_text(access_yml)
    monkeypatch.setenv("YAMLBOARD_EMBED", "1")  # the shell's says nothing
    monkeypatch.setenv("YAMLBOARD_RULED", "1")
    monkeypatch.delenv("YAMLBOARD_STORE")
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.update(cmd=cmd, env=env) or 0)
    assert cli.main(["run", str(folder), "--log-dir", str(tmp_path_factory.mktemp("l"))]) == 0
    assert Path(seen["cmd"][-1]).name == script
    assert seen["env"].get("YAMLBOARD_EMBED") == ("1" if script == "serve.py" else None)
    assert seen["env"].get("YAMLBOARD_RULED") == ("1" if access_yml else None)


def test_a_download_is_its_readers_and_ends_with_them(frame, monkeypatch):
    session = SimpleNamespace(filtered_state=frame.state)
    monkeypatch.setattr(frame.board, "get_script_run_ctx", lambda: SimpleNamespace(session_state=session))
    frame.gate(), frame.hand(), frame.gate()
    build = frame.board.while_here(lambda: "rows")
    assert build() == "rows"
    frame.clock.now = NOW + 30
    frame.hand()
    assert build() == "rows"  # renewed
    frame.clock.now = NOW + 89.9
    assert build() == "rows"
    frame.clock.now = NOW + 90
    with pytest.raises(PermissionError):
        build()
    frame.hand(sub="2", email="bob@example.com")
    with pytest.raises(PermissionError):  # Ana's rows, asked for by Bob
        build()


def test_a_real_clock(folder):
    now = int(time.time())
    assert verify(token(now=now), [HOST], folder, "n").ends == now + 60
