import contextlib
import shutil
from pathlib import Path

import pytest

from tests.conftest import EXAMPLES
from yamlboard import access
from yamlboard.access import Access, AccessError, can_see, reader

TENANT = "11111111-2222-3333-4444-555555555555"
ACCESS_YML = f"""
providers:
  microsoft: Microsoft
  google: Google
tenants: [{TENANT}]
allow:
  domains: [example.com]
  roles: [yamlboard.reader]
rights:
  dba:
    roles: [yamlboard.dba]
    emails: [Ana@Example.com]
"""


def rules(text: str = ACCESS_YML) -> Access:
    import yaml

    return Access.model_validate(yaml.safe_load(text))


# --- who the board trusts ------------------------------------------------------------------------------------------

def test_google_email_counts_only_when_verified():
    assert reader({"email": "ana@example.com", "email_verified": True}).email == "ana@example.com"
    assert reader({"email": "ana@example.com", "email_verified": False}).email is None
    assert reader({"email": "ana@example.com"}).email is None  # not vouched for


def test_entra_uses_the_tenant_sign_in_name_not_the_free_email_claim():
    # The `email` claim of a Microsoft account can be set by its owner: an unverified one never grants anything.
    who = reader({"tid": TENANT, "email": "boss@example.com", "preferred_username": "Eve@Contoso.com",
                  "roles": ["yamlboard.dba"], "groups": ["g1", "g2"], "name": "Eve"}, [TENANT.upper()])
    assert who.email == "eve@contoso.com" and who.domain == "contoso.com"
    assert who.roles == {"yamlboard.dba"} and who.groups == {"g1", "g2"} and who.tenant == TENANT


def test_google_workspace_domain_comes_from_hd():
    assert reader({"email": "a@gmail.com", "email_verified": True, "hd": "Example.com"}).domain == "example.com"


STRANGER = "99999999-0000-0000-0000-000000000000"


def test_roles_and_sign_in_name_count_only_from_a_listed_tenant():
    # Before the fix, any tenant's token was trusted: a stranger's own tenant could assign itself yamlboard.dba
    # on a multi-tenant app, and name its users ana@example.com.
    claims = {"tid": STRANGER, "preferred_username": "ana@example.com", "roles": ["yamlboard.dba"], "groups": ["g1"]}
    for tenants in ([], [TENANT]):
        who = reader(claims, tenants)
        assert who.roles == frozenset() and who.email is None and who.domain is None
        assert who.groups == {"g1"}  # group object ids are unique across tenants
    assert reader(claims).roles == frozenset()  # no tenants given: none trusted
    assert reader(claims, [STRANGER]).roles == {"yamlboard.dba"}


@pytest.mark.parametrize("text", [
    "providers: [microsoft]\nrights: {dba: {roles: [yamlboard.dba]}}",
    "providers: [microsoft]\nallow: {roles: [yamlboard.reader]}",
])
def test_roles_without_tenants_are_refused(tmp_path, text):
    (tmp_path / "access.yml").write_text(text)
    with pytest.raises(AccessError, match="`roles` needs `tenants`"):
        access.load(tmp_path)


def test_a_microsoft_provider_needs_tenants():
    loose = rules("providers: [microsoft, google]\nallow: {domains: [example.com]}")
    assert loose.unbound_microsoft(["microsoft"]) == ["microsoft"]
    assert loose.unbound_microsoft([]) == []
    assert rules().unbound_microsoft(["microsoft"]) == []


def test_several_providers_without_allow_are_warned():
    # tenants binds Entra ID only: a Google account carries no tid, so only `allow` restricts it.
    two = rules(f"providers: [microsoft, google]\ntenants: [{TENANT}]")
    assert "tenants` binds Microsoft Entra ID only" in two.warnings()[0]
    assert rules().warnings() == [] and rules("providers: [google]").warnings() == []


# --- who may open the board, and the rights they hold -------------------------------------------------------------

def test_refusals():
    r = rules()
    ok = r.reader({"tid": TENANT, "preferred_username": "bob@example.com"})
    other_tenant = r.reader({"tid": STRANGER, "preferred_username": "bob@example.com"})
    outsider = r.reader({"email": "x@elsewhere.org", "email_verified": True})
    role_only = r.reader({"tid": TENANT, "preferred_username": "x@partner.org", "roles": ["yamlboard.reader"]})
    assert r.refusal(ok) is None and r.refusal(role_only) is None
    assert "organisation" in r.refusal(other_tenant)
    assert "not allowed" in r.refusal(outsider)


def test_without_allow_anyone_vouched_for_comes_in():
    r = rules("providers: [google]")
    assert r.providers == {"google": "Google"}
    assert r.refusal(reader({"email": "x@gmail.com", "email_verified": True})) is None
    assert r.refusal(reader({"email": "x@gmail.com"})) is not None


def test_rights_and_what_a_reader_sees():
    r = rules()
    ana = r.reader({"tid": TENANT, "preferred_username": "ana@example.com"})
    bob = r.reader({"tid": TENANT, "preferred_username": "bob@example.com"})
    assert r.rights_of(ana) == {"dba"} and r.rights_of(bob) == frozenset()
    assert can_see([], frozenset()) and can_see(["dba"], frozenset({"dba"}))
    assert not can_see(["dba"], frozenset()) and can_see(["dba"], None)  # None: no access control
    assert r.undefined(["dba", "finance"]) == ["finance"]


@pytest.mark.parametrize("text, error", [
    ("providers: {}", "providers"), ("providers: [google]\nalow: {}", "alow"),
    ("providers: [google]\nrights: {dba: {mails: [a@b.c]}}", "mails"), ("- google", "mapping"), ("a: [", "access.yml"),
])
def test_a_broken_file_is_refused(tmp_path, text, error):
    (tmp_path / "access.yml").write_text(text)
    with pytest.raises(AccessError, match=error):
        access.load(tmp_path)


def test_no_file_means_no_access_control(tmp_path):
    assert access.load(tmp_path) is None and access.load(None) is None


def test_access_yaml_is_read_and_both_files_are_refused(tmp_path):
    # Before the fix, access.yaml was skipped as a report and never read: the board signed nobody in.
    (tmp_path / "access.yaml").write_text("providers: [google]")
    assert access.load(tmp_path).providers == {"google": "Google"}
    (tmp_path / "access.yml").write_text("providers: [google]")
    with pytest.raises(AccessError, match="keep one"):
        access.load(tmp_path)


# --- the board -----------------------------------------------------------------------------------------------------

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"


@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "reports"
    shutil.copytree(EXAMPLES, out)
    (out / "access.yml").write_text(ACCESS_YML)
    return out


@pytest.fixture
def any_board(monkeypatch, folder):
    """The board on ``folder``, signed in with the claims ``make`` is given; ``st.login``'s packages may be missing."""
    from streamlit.testing.v1 import AppTest

    from yamlboard import board

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    board._access.clear()

    def make(claims):
        monkeypatch.setattr(board, "claims", lambda: claims)
        return AppTest.from_file(str(APP), default_timeout=60)

    return make


@pytest.fixture
def board(any_board):
    """``any_board`` with the `auth` extra installed (``uv sync`` has it, a lean ``pip install .`` does not): without
    it the board shows what to install and nothing else."""
    from yamlboard.board import AUTH_PACKAGES

    for name in AUTH_PACKAGES:
        pytest.importorskip(name)
    return any_board


def report_options(at):
    return list(at.selectbox(key="report").options)


def test_signed_out_reader_gets_only_the_sign_in_buttons(board):
    at = board(None)
    at.run()
    assert not at.exception
    assert [b.label for b in at.button] == ["Sign in with Microsoft", "Sign in with Google"]
    assert not at.selectbox


def test_a_report_with_a_right_shows_only_to_its_holders(board):
    at = board({"tid": TENANT, "preferred_username": "bob@example.com", "name": "Bob"})
    at.run()
    assert not at.exception and not at.error
    assert "Database activity" not in report_options(at) and "Sales" in report_options(at)

    at = board({"tid": TENANT, "preferred_username": "ana@example.com", "name": "Ana"})
    at.run()
    assert "Database activity" in report_options(at)


def test_a_url_naming_a_hidden_report_does_not_open_it(board):
    at = board({"tid": TENANT, "preferred_username": "bob@example.com", "name": "Bob"})
    at.query_params["report"] = "Database activity"
    at.run()
    assert not at.exception
    assert at.title[0].value != "Database activity"


def test_a_refused_reader_sees_no_report(board):
    at = board({"email": "x@elsewhere.org", "email_verified": True, "name": "X"})
    at.run()
    assert not at.exception and not at.selectbox
    assert "not allowed" in at.warning[0].value


def test_a_broken_access_file_shows_nothing(any_board, folder):
    (folder / "access.yml").write_text("providers: {}")
    at = any_board({"tid": TENANT, "preferred_username": "ana@example.com"})
    at.run()
    assert not at.selectbox and "do not load" in at.error[0].value


def test_missing_secrets_stop_the_board(monkeypatch, board):
    from yamlboard import board as b

    at = board(None)
    monkeypatch.setattr(b, "missing_providers", lambda names: names)
    at.run()
    assert not at.selectbox and "secrets.toml" in at.error[0].value


def test_missing_providers_reads_secrets(monkeypatch):
    from yamlboard import board as b

    class Secrets(dict):
        pass

    monkeypatch.setattr(b.st, "secrets", Secrets(auth={"redirect_uri": "u", "cookie_secret": "c",
                                                        "google": {"client_id": "id"}}))
    assert b.missing_providers(["google", "microsoft"]) == ["microsoft"]
    monkeypatch.setattr(b.st, "secrets", Secrets(auth={"google": {"client_id": "id"}}))
    assert b.missing_providers(["google"]) == ["google"]


def test_validate_checks_access_and_rights(folder, capsys):
    from yamlboard.cli import main

    assert main(["validate", str(folder)]) == 0
    assert "access.yml: sign-in with microsoft, google" in capsys.readouterr().out
    (folder / "access.yml").write_text("providers: [google]\n")
    assert main(["validate", str(folder)]) == 1
    assert "rights not defined in access.yml: dba" in capsys.readouterr().err


def test_a_dashboard_drops_the_cells_of_hidden_reports(board):
    at = board({"tid": TENANT, "preferred_username": "bob@example.com", "name": "Bob"})
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Sales" in text and "Database activity by wait class" not in text and "ash-activity" not in text

    at = board({"tid": TENANT, "preferred_username": "ana@example.com", "name": "Ana", "roles": ["yamlboard.dba"]})
    at.switch_page("board_pages/dashboard.py").run()
    assert "Database activity by wait class" in " ".join(m.value for m in at.markdown)


def test_a_stranger_tenant_holding_the_role_sees_no_dba_report(board):
    at = board({"tid": STRANGER, "preferred_username": "ana@example.com", "name": "Mallory",
                "roles": ["yamlboard.dba", "yamlboard.reader"]})
    at.run()
    assert not at.exception and not at.selectbox and "organisation" in at.warning[0].value


def test_a_microsoft_provider_without_tenants_stops_the_board(monkeypatch, board, folder):
    from yamlboard import board as b

    (folder / "access.yml").write_text("providers: [microsoft]\nallow: {domains: [example.com]}")
    monkeypatch.setattr(b, "microsoft_providers", lambda names: ["microsoft"])
    at = board({"tid": STRANGER, "preferred_username": "bob@example.com"})
    at.run()
    assert not at.selectbox and "without `tenants`" in at.error[0].value


def test_microsoft_providers_reads_the_metadata_host(monkeypatch):
    from yamlboard import board as b

    class Secrets(dict):
        pass

    entra = "https://login.microsoftonline.com/t/v2.0/.well-known/openid-configuration"
    monkeypatch.setattr(b.st, "secrets", Secrets(auth={
        "ms": {"server_metadata_url": entra}, "gov": {"server_metadata_url": entra.replace(".com", ".us")},
        "google": {"server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration"},
        "fake": {"server_metadata_url": "https://login.microsoftonline.com.evil.org/x"}}))
    assert b.microsoft_providers(["ms", "gov", "google", "fake", "absent"]) == ["ms", "gov"]


def test_without_the_auth_extra_the_board_says_what_to_install(monkeypatch, any_board):
    # Before the fix, the sign-in button raised Streamlit's own ImportError.
    from yamlboard import board as b

    monkeypatch.setattr(b.importlib.util, "find_spec", lambda name: None)
    assert b.missing_auth_packages() == ["authlib", "httpx"]
    at = any_board(None)
    at.run()
    assert not at.button and 'pip install "yamlboard[auth]"' in at.error[0].value


def test_rights_without_an_access_file_are_warned(monkeypatch, folder, capsys):
    # Before the fix, a report naming rights showed to everyone and validate said ok.
    from streamlit.testing.v1 import AppTest

    from yamlboard import board as b
    from yamlboard.cli import main

    (folder / "access.yml").unlink()
    assert main(["validate", str(folder)]) == 0
    err = capsys.readouterr().err
    assert "warn   report 'ash-activity' names rights but there is no access.yml" in err

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    b._access.clear()
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception
    assert "ash-activity, pg-activity" in at.sidebar.warning[0].value


def test_validate_warns_several_providers_without_allow(folder, capsys):
    from yamlboard.cli import main

    (folder / "access.yml").write_text(f"providers: [microsoft, google]\ntenants: [{TENANT}]\n"
                                       "rights: {dba: {emails: [ana@example.com]}}\n")
    assert main(["validate", str(folder)]) == 0
    assert "warn   no `allow` with 2 providers" in capsys.readouterr().err


def test_a_dashboard_of_hidden_reports_only_is_not_listed(board, folder):
    # Before the fix, it was listed and opened on an empty grid.
    (folder / "dashboards" / "dba.json").write_text(
        '{"yamlboard_dashboard": 1, "name": "DBA", "cells": [{"report": "ash-activity"}]}')
    at = board({"tid": TENANT, "preferred_username": "bob@example.com", "name": "Bob"})
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and "DBA" not in at.selectbox(key="dashboard").options
    at = board({"tid": TENANT, "preferred_username": "ana@example.com", "name": "Ana"})
    at.switch_page("board_pages/dashboard.py").run()
    assert "DBA" in at.selectbox(key="dashboard").options


def test_readme_states_streamlit_s_sign_in_cookie_lifetime():
    # The docs' sign-in page says a change made in Entra ID applies within the cookie's 30 days: keep it true.
    from streamlit.web.server.starlette.starlette_server_config import AUTH_COOKIE_MAX_AGE_SECONDS

    page = (Path(__file__).parents[1] / "docs" / "concepts" / "sign-in.md").read_text(encoding="utf-8")
    assert AUTH_COOKIE_MAX_AGE_SECONDS == 30 * 86400 and "sign-in cookie, valid 30 days" in page


def test_the_streamlit_floor_has_the_widget_arguments_the_board_uses():
    # 1.3 declared streamlit>=1.45, but the board's widgets take persist_state (1.58 has none) and the sign-in
    # uses horizontal containers (1.46 has none); the dev app's tests fail on 1.60 and pass on 1.61 (2026-12-23).
    import inspect
    import re

    import streamlit as st

    text = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    floor = tuple(int(n) for n in re.search(r'"streamlit>=([\d.]+)"', text).group(1).split("."))
    assert floor >= (1, 61)
    assert "persist_state" in inspect.signature(st.selectbox).parameters
    assert "horizontal" in inspect.signature(st.container).parameters


@pytest.mark.parametrize("name", ["access.yml", "access.yaml"])
@pytest.mark.parametrize("make", [lambda p: p.mkdir(), lambda p: p.symlink_to(p.parent / "missing")], ids=["folder", "dead link"])
def test_access_rules_that_are_not_a_file_never_open_the_board(tmp_path, monkeypatch, capsys, name, make):
    from streamlit.testing.v1 import AppTest

    from yamlboard import board, cli, editing

    shutil.copy(EXAMPLES / "sales.yml", tmp_path)
    make(tmp_path / name)
    with pytest.raises(AccessError, match="not a file"):
        access.load(tmp_path)
    assert editing.has_access_rules(tmp_path)
    assert cli.main(["validate", str(tmp_path)]) == 1
    assert "not a file" in "".join(capsys.readouterr())
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    board._access.clear()
    page = AppTest.from_file(str(Path(cli.__file__).parent / "app.py"), default_timeout=30).run()
    assert "it shows nothing" in page.error[0].value
    assert not page.exception
    assert not page.title


def test_access_rules_in_another_encoding_are_an_error_that_names_the_file(tmp_path):
    (tmp_path / "access.yml").write_bytes("# r\xe8gles\nproviders: [google]\n".encode("latin-1"))
    with pytest.raises(AccessError, match="access.yml"):
        access.load(tmp_path)


def test_datasources_in_another_encoding_are_an_error_that_names_the_file(tmp_path):
    from yamlboard.engine import read_datasources

    (tmp_path / "datasources.yml").write_bytes("# donn\xe9es\ndefault: sqlite://\n".encode("latin-1"))
    with pytest.raises(ValueError, match="datasources.yml: cannot be read"):
        read_datasources(tmp_path / "datasources.yml")


@pytest.mark.parametrize("gone", ["the folder", "the rules", "broken rules"])
def test_rules_that_go_away_while_the_board_runs_do_not_open_it(monkeypatch, folder, gone):
    # Before the fix, the reports kept for a minute showed to a visitor nobody signed in.
    from streamlit.testing.v1 import AppTest

    from yamlboard import board as b

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    for cached in (b._access, b._workspace):
        cached.clear()
    rules = (folder / "access.yml").read_text(encoding="utf-8")
    if gone == "broken rules":   # then removed, to be written again
        (folder / "access.yml").write_text("allow: [", encoding="utf-8")
    with contextlib.suppress(AccessError):
        b._access(str(folder))
    b._workspace(str(folder), None, b.region.load(folder).model_dump_json())   # as a signed-in reader's page keeps them
    aside = folder.parent / "aside"
    (folder if gone == "the folder" else folder / "access.yml").rename(aside)
    b._access.clear()   # its minute ends first
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception and not at.selectbox and not at.sidebar.warning
    assert "it shows nothing" in at.error[0].value
    aside.rename(folder if gone == "the folder" else folder / "access.yml")   # back: no restart needed
    (folder / "access.yml").write_text(rules, encoding="utf-8")
    assert b._access(str(folder)) is not None


@pytest.mark.parametrize("started_with_rules", [True, False])
def test_rules_that_go_away_before_the_first_visit_do_not_open_the_board(monkeypatch, folder, started_with_rules):
    from streamlit.testing.v1 import AppTest

    from yamlboard import board as b

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setattr(b, "_RULED", set())
    if started_with_rules:   # `yamlboard run` says so (test_only_embed_changes_how_the_board_starts)
        monkeypatch.setenv("YAMLBOARD_RULED", "1")
    (folder / "access.yml").unlink()
    for cached in (b._access, b._workspace):
        cached.clear()
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception and bool(at.error) is started_with_rules and bool(at.selectbox) is not started_with_rules


@pytest.mark.parametrize("command", ["validate", "check", "test"])
@pytest.mark.parametrize("content", [b"db: caf\xe9", b"db: [", None])
def test_a_datasources_file_that_cannot_be_read_is_said_in_one_line(folder, capsys, command, content):
    from yamlboard.cli import main

    file = folder / "datasources.yml"
    file.unlink(missing_ok=True)
    file.mkdir() if content is None else file.write_bytes(content)
    assert main([command, str(folder)]) == 1
    assert "datasources.yml" in capsys.readouterr().err
