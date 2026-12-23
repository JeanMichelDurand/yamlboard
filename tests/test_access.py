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
                  "roles": ["yamlboard.dba"], "groups": ["g1", "g2"], "name": "Eve"})
    assert who.email == "eve@contoso.com" and who.domain == "contoso.com"
    assert who.roles == {"yamlboard.dba"} and who.groups == {"g1", "g2"} and who.tenant == TENANT


def test_google_workspace_domain_comes_from_hd():
    assert reader({"email": "a@gmail.com", "email_verified": True, "hd": "Example.com"}).domain == "example.com"


# --- who may open the board, and the rights they hold -------------------------------------------------------------

def test_refusals():
    r = rules()
    ok = reader({"tid": TENANT, "preferred_username": "bob@example.com"})
    other_tenant = reader({"tid": "99999999-0000-0000-0000-000000000000", "preferred_username": "bob@example.com"})
    outsider = reader({"email": "x@elsewhere.org", "email_verified": True})
    role_only = reader({"tid": TENANT, "preferred_username": "x@partner.org", "roles": ["yamlboard.reader"]})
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
    ana = reader({"tid": TENANT, "preferred_username": "ana@example.com"})
    bob = reader({"tid": TENANT, "preferred_username": "bob@example.com"})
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


# --- the board -----------------------------------------------------------------------------------------------------

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"


@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "reports"
    shutil.copytree(EXAMPLES, out)
    (out / "access.yml").write_text(ACCESS_YML)
    return out


@pytest.fixture
def board(monkeypatch, folder):
    from streamlit.testing.v1 import AppTest

    from yamlboard import board

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    board._access.clear()

    def make(claims):
        monkeypatch.setattr(board, "claims", lambda: claims)
        return AppTest.from_file(str(APP), default_timeout=60)

    return make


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


def test_a_broken_access_file_shows_nothing(board, folder):
    (folder / "access.yml").write_text("providers: {}")
    at = board({"tid": TENANT, "preferred_username": "ana@example.com"})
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
