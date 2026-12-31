"""Proposals from the board (forge.py, propose.py, propose_dialog.py), on a fake service: never a real one."""

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import EXAMPLES
from tests.fake_forge import TOKEN, FakeForge
from tests.test_unsaved import browser_tab, words  # noqa: F401 — the fixture
from yamlboard import audit, board, cli, forge, propose, propose_dialog, unsaved
from yamlboard.names import PROPOSE_VAR
from yamlboard.schema import load_report, parse_report
from yamlboard.snippets import Shared

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"
SALES = "bi/reports/sales.yml"


@pytest.fixture(params=["github", "gitlab"])
def service(request):
    return request.param


@pytest.fixture
def fake(monkeypatch):
    made = FakeForge({SALES: (EXAMPLES / "sales.yml").read_bytes(),
                      "bi/reports/dashboards/overview.json": (EXAMPLES / "dashboards" / "overview.json").read_bytes()})
    monkeypatch.setenv(forge.TOKEN, TOKEN)
    yield made
    made.close()


def target_of(fake, service="github"):
    return forge.target(f"{fake.url}/acme/bi", None, "bi/reports", service)


def send(client, main, data=b"new", head="yamlboard/sales-1"):
    return client.propose(main, main.commit, head, SALES, data, "message", "title", "body")


# --- the services -----------------------------------------------------------------------------------------------------

def test_a_proposal_is_a_branch_and_a_request(fake, service):
    client = forge.forge(target_of(fake, service))
    main = client.main()
    before = dict(fake.files("main"))
    assert (main.branch, main.protected, main.public) == ("main", True, False)
    assert client.read(SALES, main.commit)[0] == before[SALES]
    fake.push("main", {"other.yml": b"since"})
    made = send(client, main)
    assert fake.files("main") == before | {"other.yml": b"since"}  # never written to
    assert fake.files("yamlboard/sales-1") == before | {SALES: b"new"}  # from the commit that was read
    assert made.number == ("#1" if service == "github" else "!1") and made.url.startswith(f"{fake.url}/acme/bi/")
    assert [r.number for r in client.requests()] == [made.number]
    assert not any("merge" in path.removesuffix("/merge_requests") for _, path in fake.asked)


def test_a_second_try_goes_on_from_the_first(fake, service):
    """Each call that writes, its answer lost: no second branch, change or request."""
    client = forge.forge(target_of(fake, service))
    main = client.main()
    calls = {"github": [("POST", "/git/refs"), ("PUT", "/contents/"), ("POST", "/pulls")],
             "gitlab": [("POST", "/repository/branches"), ("POST", "/repository/commits"), ("POST", "/merge_requests")]}[service]
    for method, part in calls:
        fake.fail(method, part, 502, done=True)
        with pytest.raises(forge.ForgeError) as e:
            send(client, main)
        assert e.value.kind == "unreachable"
    send(client, main)
    assert len(fake.requests) == len(fake.messages) == 1 and set(fake.branches) == {"main", "yamlboard/sales-1"}


def test_only_its_own_branches_are_written(fake, service):
    client = forge.forge(target_of(fake, service))
    asked = len(fake.asked)
    for head in ("main", "feature"):
        with pytest.raises(forge.ForgeError):
            send(client, forge.Main("main", "c", True, False), head=head)
    assert len(fake.asked) == asked


@pytest.mark.parametrize(("status", "headers", "kind", "wait"), [
    (401, {}, "refused", 0), (403, {}, "refused", 0), (403, {"Retry-After": "30"}, "wait", 30), (403, {"X-RateLimit-Remaining": "0"}, "wait", 60),
    (429, {"Retry-After": "Wed, 21 Oct"}, "wait", 60), (404, {}, "refused", 0), (500, {}, "unreachable", 0), (422, {}, "other", 0)])
def test_what_a_failure_is(fake, service, status, headers, kind, wait):
    fake.fail("GET", "acme/bi", status, headers)
    with pytest.raises(forge.ForgeError) as e:
        forge.forge(target_of(fake, service)).main()
    assert (e.value.kind, e.value.wait) == (kind, wait)
    assert TOKEN not in str(e.value) and "said by the service" in str(e.value)


def test_a_token_across_the_cut_is_not_told(fake, service, monkeypatch):
    client = forge.forge(target_of(fake, service))
    secret = "s3cret" * 10
    monkeypatch.setenv(forge.TOKEN, secret)

    class Answer:
        status, headers = 500, {}
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def read(self, _): return b"x" * 480 + secret.encode()
    monkeypatch.setattr(forge.urllib.request, "build_opener", lambda *_: type("O", (), {"open": lambda *_, **__: Answer()})())
    with pytest.raises(forge.ForgeError) as e:
        client.main()
    assert "s3c" not in str(e.value) and "***" in str(e.value)


def test_a_redirect_is_not_followed(fake, service):
    """The token would go with it."""
    fake.fail("GET", "acme/bi", 302, {"Location": f"{fake.url}/elsewhere"})
    with pytest.raises(forge.ForgeError):
        forge.forge(target_of(fake, service)).main()
    assert len(fake.asked) == 1


def test_no_answer_and_no_token(fake, monkeypatch):
    client = forge.forge(target_of(fake))
    monkeypatch.setenv(forge.TOKEN, "two\nlines")
    with pytest.raises(forge.ForgeError) as e:
        client.main()
    assert e.value.kind == "refused" and "two" not in str(e.value) and not fake.asked
    monkeypatch.setenv(forge.TOKEN, TOKEN)
    away = forge.target("http://127.0.0.1:9/acme/bi", None, None, "github")
    with pytest.raises(forge.ForgeError) as e:
        forge.forge(away).main()
    assert e.value.kind == "unreachable"


def test_a_link_leads_to_the_service_only(fake):
    client = forge.forge(target_of(fake))
    assert client._link("https://elsewhere.example/x") == client._link("javascript:x") == f"{fake.url}/acme/bi"


def test_where_the_services_are():
    def api(url, service=None):
        return forge.target(url, service=service).api
    assert api("https://github.com/acme/bi.git") == "https://api.github.com"
    assert api("https://git.example.com/acme/bi", "github") == "https://git.example.com/api/v3"
    assert api("https://acme.ghe.com/acme/bi", "github") == "https://api.acme.ghe.com"
    assert api("https://gitlab.com/acme/team/bi/") == "https://gitlab.com/api/v4"
    assert api("https://git.example.com:8443/a/b", "gitlab") == "https://git.example.com:8443/api/v4"


@pytest.mark.parametrize("url", ["http://github.com/a/b", "https://u:p@github.com/a/b", "https://github.com/a", "https://github.com/a/b/tree/main",
                                 "https://git.example.com/a/b", "https://github.com/a/..", "https://github.com/a/b?x=1", "a/b"])
def test_an_address_that_is_no_repository(url):
    with pytest.raises(ValueError):
        forge.target(url)


def test_options_that_would_not_do():
    for more in ({"folder": "../x"}, {"folder": "a//b"}, {"branch": "yamlboard/x"}):
        with pytest.raises(ValueError):
            forge.target("https://github.com/a/b", **more)


# --- what it says -----------------------------------------------------------------------------------------------------

HOSTILE = "/merge\n/approve @ana [skip ci] closes #12 ~~~ ``` <!-- x --> https://github.com/a/b/issues/3 \u202eabc\nskip-checks: true"


def test_what_a_person_types_is_no_command():
    text = propose.body("a.yml", HOSTILE, "`Eve` @all /merge", "12345678", [], "main", True, False)
    assert not any(line.lstrip().startswith("/") for line in text.splitlines())
    fence = text.index("~~~text")
    assert text.count("~~~") == 2 and "@ana" in text[fence:] and "@" not in text[:fence].replace("@ all", "")
    assert "\u202e" not in text
    for line in (*propose.commit_message("sales", HOSTILE, "1").splitlines(), propose.title("/x", HOSTILE)):
        assert not line.startswith(("/", "skip-checks")) and "[" not in line and "://" not in line
        assert "@ana" not in line and "#12" not in line


def test_a_reference_is_no_link():
    said = propose.inert("GH-12 closes ABC-123, see www.example.com and WWW.x.org; end 2026-12-30, year-end \ud800")
    said.encode()  # first: a message with this character in it stops pytest-xdist
    assert "GH-1" not in said and "ABC-1" not in said and "ABC\u2011123" in said and "www. example" in said and "WWW. x" in said
    assert "2026-12-30, year-end" in said


def test_the_name_and_never_the_address():
    def said(name):
        return propose.body("a.yml", "why", name, "1", [], "main", True, False)
    assert "`Ana Diaz`" in said("Ana Diaz")
    assert "ana" not in said("ana@example.com") and "example.com" not in said("Ana <ana@example.com>")


def test_the_warnings_of_the_request():
    assert "not known to be protected" in propose.body("a.yml", "w", "", "1", [], "main", False, True)
    safe = propose.body("a.yml", "w", "", "1", [], "main", True, True)
    assert "not known" not in safe and "audit trail" in safe and "ask somebody else to approve" in safe


RULED = "id: r\ntitle: R\ndatasource: a\nrights: [hr]\nsql: select 1 as x where 1 in (:reader_team)\nresult_columns: [{name: x}]\n"


def test_what_to_look_at():
    before = parse_report(RULED, "r")
    after = parse_report("id: r\ntitle: New\ndatasource: b\nsql: select 1 as x\nresult_columns: [{name: x}]\n", "r")
    said = " ".join(propose.changes(before, after))
    for word in ("`rights`", ":reader_team", "datasource", "SQL", "other keys: `title`"):
        assert word in said
    assert propose.changes(before, before) == []


def test_only_a_report_of_the_folder(tmp_path):
    def path(name, folder="bi"):
        file = tmp_path / name
        file.parent.mkdir(exist_ok=True, parents=True)
        if not file.is_symlink():
            file.write_text(RULED)
        return propose.path_of(load_report(file).model_copy(update={"path": str(file)}), tmp_path, folder)
    assert path("team/a.yml") == "bi/team/a.yml" and path("b.yaml", "") == "b.yaml"
    (tmp_path / "link.yml").symlink_to(tmp_path / "b.yaml")
    for name in ("access.yml", "datasources.yml", "channels.yaml", "theme.yml", "board.yml", "snippets/x.yml", ".github/ci.yml", "link.yml"):
        with pytest.raises(ValueError):
            path(name)


def test_a_branch_tells_its_report_only():
    head, number = propose.branch_for("Sales 2025")
    assert head.startswith("yamlboard/sales-2025-") and head.endswith(number)
    assert propose.is_on(head, "Sales 2025") and not propose.is_on(head, "sales-2025") and not propose.is_on(head, "sales")


def test_how_many_an_hour():
    now = [0.0]
    quota = propose.Quota(lambda: now[0])
    assert all(quota.take(f"a{i}", "ana") for i in range(propose.A_PERSON))
    assert not quota.take("a9", "ana") and quota.take("a0", "ana") and quota.take("b0", "bob")
    for i in range(propose.A_BOARD):
        quota.take(f"p{i}", f"p{i}")
    assert not quota.take("c", "cyd")
    now[0] = 3601
    assert quota.take("c", "cyd")


def test_how_many_openings_an_hour():
    asks = propose.Asks()
    assert all(asks.take(f"a{i}", "ana") for i in range(propose.ASKS_A_PERSON))
    assert not asks.take("a", "ana") and asks.take("b", "bob")


def test_the_file_keeps_its_line_ends():
    old = b"\xef\xbb\xbfid: a\r\ntitle: A\r\n"
    assert propose.file_bytes("id: a\ntitle: B\n", old) == b"\xef\xbb\xbfid: a\r\ntitle: B\r\n"


# --- on the page ------------------------------------------------------------------------------------------------------

ACCESS = """providers: [google]
rights: {hr: {emails: [hr@example.com]}}
profiles: {editor: {emails: [ana@example.com, hr@example.com]}}
"""


@pytest.fixture
def folder(tmp_path, fake, service, monkeypatch):
    out = tmp_path / "reports"
    shutil.copytree(EXAMPLES, out)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(out))
    monkeypatch.setenv(PROPOSE_VAR, target_of(fake, service).dumps())
    monkeypatch.setattr(propose, "QUOTA", propose.Quota())
    monkeypatch.setattr(propose, "ASKS", propose.Asks())
    board._workspace.clear()
    board._access.clear()
    yield out
    board._workspace.clear()
    board._access.clear()


@pytest.fixture
def page(folder, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(board, "missing_auth_packages", lambda *_: [])
    monkeypatch.setattr(board, "missing_providers", lambda _: [])

    def make(email=None, name="Ana Diaz"):
        if email:
            (folder / "access.yml").write_text(ACCESS)
            monkeypatch.setattr(board, "claims", lambda: {"iss": "g", "sub": email, "email": email, "email_verified": True, "name": name})
        at = AppTest.from_file(str(APP), default_timeout=60)
        at.session_state["report"] = "sales"
        return at.run()

    return make


def keys(at):
    return {b.key for b in at.button}


def open_it(at):
    at.button(key="yb:propose_open").click().run()
    assert not at.exception
    return at


def change(at, title="Net sales", why="Finance asked"):
    next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:")).set_value(title)
    if why:
        at.text_input(key="yb:edit_why").set_value(why)
    at.button(key="yb:edit_save").click().run()
    assert not at.exception, at.exception
    return at


def errors(at):
    return " ".join(e.value for e in at.error)


def test_a_change_goes_from_the_page_to_a_request(page, fake, folder):
    here = (folder / "sales.yml").read_bytes()
    at = change(open_it(page("ana@example.com")))
    assert not at.error and any("is proposed" in s.value for s in at.success)
    made, = fake.requests
    assert made["title"] == "sales: Finance asked" and "`Ana Diaz`" in made["body"] and "ana@example.com" not in json.dumps(made)
    assert "other keys: `title`" in made["body"] and "ana@" not in fake.messages[0]
    old, new = here.decode().splitlines(), fake.files(made["source_branch"])[SALES].decode().splitlines()
    assert [(a, b) for a, b in zip(old, new, strict=True) if a != b] == [("title: Sales", "title: Net sales")]  # that line only
    assert (folder / "sales.yml").read_bytes() == here and fake.files("main")[SALES] == here
    at.button(key="yb:edit_cancel").click().run()
    assert "yb:propose_open" in keys(at)


def test_who_may_propose(page, monkeypatch):
    assert "yb:propose_open" in keys(page())  # nobody signs in: this machine only
    assert "yb:propose_open" in keys(page("ana@example.com"))
    board._access.clear()
    assert "yb:propose_open" not in keys(page("reader@example.com"))
    monkeypatch.delenv(PROPOSE_VAR)
    assert not {"yb:propose_open", "yb:edit_open", "yb:edit_new"} & keys(page("ana@example.com"))


@pytest.mark.parametrize("email", [None, "ana@example.com"])
def test_a_board_that_proposes_writes_no_file(page, folder, email):
    """`editing.enabled` opens what writes the reports folder: the editors' *Save*, *New report*, the datasources."""
    from yamlboard import editing

    files = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    at = page(email)
    seen = [*at.button]
    at.switch_page("board_pages/dashboard.py").run()
    at.button(key="dashboard:propose").click().run()
    seen += [*at.button]
    assert not editing.enabled() and "yb:propose_open" in {b.key for b in seen}
    assert not {"yb:edit_open", "yb:edit_new", "yb:datasources_open", "dashboard:write"} & {b.key for b in seen}
    assert not [b.key for b in seen if str(b.key).startswith("yb:ds:")]
    assert not {"Save", "Edit datasources", "Datasources", "New report"} & {b.label for b in seen}
    assert {p: p.read_bytes() for p in files} == files
    with pytest.raises(editing.EditError):
        editing.save("sales.yml", "x", None)


@pytest.mark.parametrize("email", [None, "ana@example.com"])
def test_the_opening_chart_is_not_written_from_the_page(page, monkeypatch, email):
    """*Open on this chart* writes the report's file: it is for `--edit`."""
    from yamlboard import editing, report_editor

    shown = []
    monkeypatch.setattr(report_editor, "opening_button", lambda *_: shown.append(1))
    page(email)
    assert not shown
    monkeypatch.setattr(editing, "enabled", lambda: True)
    page(email)
    assert shown


@pytest.mark.parametrize("email", [None, "ana@example.com"])
def test_the_datasources_are_not_shown(page, monkeypatch, email):
    """Whatever the session holds: the screen writes a file, and its test reaches the network."""
    from yamlboard import datasource_form

    drawn = []
    monkeypatch.setattr(datasource_form, "_content", lambda *_: drawn.append(1))
    at = page(email)
    at.session_state[datasource_form.OPEN] = True
    at.run()
    assert not drawn and datasource_form.OPEN not in at.session_state and not at.exception


@pytest.mark.parametrize("email", [None, "ana@example.com"])
def test_a_reload_does_not_bring_a_proposal_back(page, browser_tab, email):  # noqa: F811
    """It holds a file of the main branch: the board keeps no copy, and the tab no key."""
    at = open_it(page(email))
    next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:")).set_value("Net sales").run()
    assert not at.exception and not unsaved._KEPT and not browser_tab
    at.session_state[unsaved.KEY] = "from a new dashboard edited before"
    next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:")).set_value("Gross sales").run()
    assert not at.exception and not unsaved._KEPT
    at = page(email)
    assert "yb:edit" not in at.session_state and "yb:propose_open" in keys(at)
    assert not any("reloaded" in c.value for c in at.caption)


def test_an_empty_title_is_said_beside_its_box(page, fake):
    at = change(open_it(page("ana@example.com")), title=" ")
    assert [e.value for e in at.error] == ["Give the report a title."] and not fake.requests


def test_a_datasource_is_not_told(page, folder):
    """Neither those the board has, nor what is at the address of one."""
    from yamlboard.engine import load_datasources

    at = open_it(page("ana@example.com"))
    yaml = next(t for t in at.text_area if str(t.key).startswith("yb:edit:yaml:"))
    yaml.input(re.sub(r"(?m)^(datasource:.*\n)?sql:", "datasource: payroll\nsql:", yaml.value)).run()
    said = errors(at) + " ".join(str(x.value) for x in (*at.warning, *at.info, *at.caption))
    assert "reads a datasource that this board cannot use" in said
    for name, url in load_datasources(folder / "datasources.yml").items():
        assert name not in said and str(url) not in said


def test_a_profile_withdrawn_while_the_dialog_is_open(page, fake, folder, rerun_fragment):
    at = open_it(page("ana@example.com"))
    (folder / "access.yml").write_text(ACCESS.replace("ana@example.com, ", ""))
    board._access.clear()
    next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:")).set_value("Net sales")
    at.text_input(key="yb:edit_why").set_value("why")
    at.button(key="yb:edit_save").click()
    rerun_fragment(at)
    assert not fake.requests


def test_rights_on_the_main_branch_count(page, fake, folder):
    """The version there may be newer than the board's, and closed to this person."""
    closed = fake.files("main")[SALES].replace(b"title: Sales", b"title: Secret\nrights: [hr]")
    fake.push("main", {SALES: closed})
    at = open_it(page("ana@example.com"))
    assert "cannot be opened from here" in errors(at) and "Secret" not in words(at) and "yb:edit" not in at.session_state


def test_rights_added_while_it_is_open(page, fake):
    at = open_it(page("ana@example.com"))
    fake.push("main", {SALES: fake.files("main")[SALES].replace(b"title: Sales", b"title: Sales\nrights: [hr]")})
    assert "Not proposed" in errors(change(at)) and not fake.requests


def test_no_query_runs_on_a_shared_board(page, fake, monkeypatch):
    from yamlboard import report_editor

    def never(*_):
        raise AssertionError("a query was run")
    monkeypatch.setattr(report_editor, "_preview", never)
    monkeypatch.setattr(report_editor, "columns_for", never)
    at = open_it(page("ana@example.com"))
    assert "yb:edit_run" not in keys(at) and any("not run here" in i.value for i in at.info)
    next(t for t in at.text_area if str(t.key).startswith("yb:edit:sql:")).input("SELECT 1 AS region").run()
    assert not {"yb:edit_run", "yb:edit_read"} & keys(at)  # nor from the Fields tab, which tells that the columns may differ


def test_a_newer_version_and_the_proposals_already_open(page, fake):
    fake.push("main", {SALES: fake.files("main")[SALES].replace(b"title: Sales", b"title: Sales now")})
    fake._request(propose.branch_for("sales")[0], "main", "x", "y")
    fake._request(propose.branch_for("salaries")[0], "main", "x", "y")
    at = open_it(page("ana@example.com"))
    told = " ".join(i.value for i in at.info)
    assert "not the version the board shows" in told and "already proposed" in told
    assert told.count("](http") == 1  # not a word of another report's
    assert next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:")).value == "Sales now"


@pytest.mark.parametrize(("status", "headers", "words"), [
    (403, {}, "token has expired"), (429, {"Retry-After": "30"}, "30 seconds"), (503, {}, "does not answer"), (422, {}, "log says why")])
def test_nothing_typed_is_lost(page, fake, monkeypatch, status, headers, words):
    said = []
    monkeypatch.setattr(propose_dialog.log, "warning", lambda text, *a: said.append(text % a))
    at = open_it(page("ana@example.com"))
    fake.fail("GET", "acme/bi", status, headers)
    change(at)
    assert words in errors(at) and "said by the service" not in errors(at)
    assert "said by the service" in " ".join(said) and TOKEN not in " ".join(said)
    assert next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:")).value == "Net sales"
    at.button(key="yb:edit_save").click().run()
    assert len(fake.requests) == 1


def test_a_report_that_moved(page, fake):
    fake.commits[fake.branches["main"]].pop(SALES)
    assert "renamed, moved or deleted" in errors(open_it(page("ana@example.com")))


def test_leaving_says_that_nothing_is_proposed(page):
    at = open_it(page("ana@example.com"))
    assert at.button(key="yb:edit_cancel").label == "Close" and at.button(key="yb:edit_save").label == "Propose"
    next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:")).set_value("Net sales").run()
    at.button(key="yb:edit_cancel").click().run()
    assert any("Your change is not proposed." in m.value for m in at.markdown)
    assert at.button(key="yb:edit_discard").label == "Yes, discard it"
    at.button(key="yb:edit_discard").click().run()
    assert "yb:edit" not in at.session_state


def test_what_is_not_ready(page, fake):
    at = change(open_it(page("ana@example.com")), why="")
    assert "say why" in errors(at) and not fake.requests
    yaml = next(t for t in at.text_area if str(t.key).startswith("yb:edit:yaml:"))
    yaml.input(yaml.value.replace("id: sales", "id: pg-activity")).run()
    assert "cannot be changed in a proposal" in errors(at) and "pg-activity.yml" not in errors(at)


def test_a_board_in_another_language(page, fake, folder, monkeypatch):
    """The page has the report's texts in its reader's language; the file, its own, and nothing else is proposed."""
    text = fake.files("main")[SALES].decode().replace("title: Sales\n", "title: Sales\ntranslations:\n  fr: {title: Ventes}\n")
    fake.push("main", {SALES: text.encode()})
    (folder / "sales.yml").write_text(text, encoding="utf-8")
    board._workspace.clear()
    from yamlboard import i18n
    monkeypatch.setenv(i18n.VAR, "fr")
    at = open_it(page("ana@example.com"))
    assert not at.error and not any("branche" in i.value for i in at.info)  # the version the board shows
    title = next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:"))
    assert title.value == "Sales"
    change(at)
    made, = fake.requests
    assert fake.files(made["source_branch"])[SALES].decode() == text.replace("title: Sales\n", "title: Net sales\n")


def test_the_snippets_are_not_listed(page, folder):
    (folder / "snippets").mkdir(exist_ok=True)
    (folder / "snippets" / "salaries.sql").write_text("select 1")
    at = open_it(page("ana@example.com"))
    next(t for t in at.text_area if str(t.key).startswith("yb:edit:sql:")).input("{{ snippet('x') }}").run()
    assert "no snippet 'x'" in errors(at) and "salaries" not in errors(at)


def test_a_snippet_by_a_guessed_name_tells_nothing(page, folder):
    """Neither its arguments nor its parameters: this person may not read the reports that use it."""
    (folder / "snippets").mkdir(exist_ok=True)
    (folder / "snippets" / "salaries.sql").write_text("select {{ pay_grade }} as a")
    (folder / "snippets" / "bosses.sql").write_text("select 1 as a where 1 = :boss_name")
    at = open_it(page("ana@example.com"))

    def typed(sql):
        next(t for t in at.text_area if str(t.key).startswith("yb:edit:sql:")).input(sql).run()
        everything = " ".join(str(x.value) for x in (*at.error, *at.text_area, *at.warning, *at.info))
        assert not at.exception and "pay_grade" not in everything and "boss_name" not in everything
        return errors(at)
    assert "a shared snippet or source" in typed("{{ snippet('salaries') }}")
    assert "a shared snippet or source" in typed("{{ snippet('bosses') }}")
    assert "yb:edit_params" not in keys(at)  # it would write the names in the draft
    assert "mine" in typed("select :mine as region")  # their own words


SEVERAL = "select 1 n) x; delete from t; select * from (select 1 n"


@pytest.mark.parametrize("email", [None, "ana@example.com"])
def test_a_report_that_is_not_one_query_is_refused(page, fake, email, monkeypatch):
    """It loads, and the board would run all of it once merged. Said in its tab, before any of it runs, and with nothing of the board's."""
    from yamlboard import report_editor

    for name in ("columns_for", "engine_at"):
        monkeypatch.setattr(report_editor, name, lambda *_: pytest.fail("it was run"))
    at = open_it(page(email))
    old = next(t for t in at.text_area if str(t.key).startswith("yb:edit:sql:")).value
    next(t for t in at.text_area if str(t.key).startswith("yb:edit:sql:")).input(old + "\n) x; delete from t; select * from (select 1 as n").run()
    if email is None:
        at.button(key="yb:edit_run").click().run()
    assert errors(at).count("a report is one query") == 1 and "demo" not in errors(at)
    at.text_input(key="yb:edit_why").set_value("why")
    at.button(key="yb:edit_save").click().run()
    assert not at.exception and not fake.requests


def test_the_last_look_is_when_it_is_sent(page, fake, monkeypatch):
    monkeypatch.setattr(propose_dialog, "_ask", lambda: pytest.fail("the service was asked"))
    monkeypatch.setattr(propose_dialog, "_one_query", lambda *_: False)
    report = parse_report((EXAMPLES / "sales.yml").read_text(), "r")
    with pytest.raises(propose_dialog.Refused, match="one query"):
        propose_dialog.send("x", report, report, {"data": b""})


def one(sql, kind="postgresql", more=""):
    text = f"id: r\ntitle: R\ndatasource: a\nsql: {json.dumps(sql)}\nresult_columns: [{{name: n}}]\n{more}"
    return propose.one_query(parse_report(text, "r"), lambda _: kind)


def test_one_query_or_not():
    assert one("select 1 n") is True and one(SEVERAL) is False
    assert one("select 1 n where 'a\\\\' = 'b'") is True and one("select 1 n where 'it\\'s' = '); x'") is None  # by its settings
    half = "select 1 n -- " + "x" * (propose.LONG // 2)
    assert one(half) is True and one(half, more=f"tests: [{{expression: {json.dumps(half)}}}]\n") is None  # all of them together
    assert one("select 1 n", None) is None and one("select 1 n -- " + "x" * propose.LONG) is None
    source = f"sources: {{t: {{datasource: a, sql: {json.dumps(SEVERAL)}}}}}\n"
    text = "id: r\ntitle: R\nsql: select n from t\nresult_columns: [{name: n}]\n" + source
    assert propose.one_query(parse_report(text, "r"), lambda _: "oracle") is False
    assert one("select 1 n", more="tests: [{expression: 'n > 0) x; delete from t; select * from (select 1'}]\n") is False


def test_a_shared_text_is_not_guessed_by_what_is_refused(page, folder, fake):
    """Refused or not, a query written around a snippet would tell its letters. Without rules, whoever is here may read it."""
    (folder / "snippets").mkdir(exist_ok=True)
    for name, text in (("a", "1"), ("b", "1) x; select (1")):
        (folder / "snippets" / f"{name}.sql").write_text(text)
    text = (folder / "sales.yml").read_text()
    report = parse_report(text, "r")

    def asked(name, email):
        page(email)
        draft = RULED.replace("select 1 as x", f"select ({{{{ snippet('{name}') }}}}) as x")
        after = report.model_copy(update={"sql": f"select ({(folder / 'snippets' / f'{name}.sql').read_text()})"})
        with pytest.MonkeyPatch.context() as m:
            m.setattr(propose_dialog, "runs_sql", lambda: email is None)
            m.setattr(propose_dialog, "shared", lambda: propose_dialog.copy.copy(Shared(folder)))
            m.setattr(propose_dialog.board, "workspace", lambda: SimpleNamespace(datasources={report.datasource: "duckdb://"}))
            return propose_dialog._one_query(after, draft)
    assert [asked(n, "ana@example.com") for n in "ab"] == [None, None]
    assert [asked(n, None) for n in "ab"] == [True, False]
    with pytest.MonkeyPatch.context() as m:
        m.setattr(propose_dialog, "shared", lambda: propose_dialog.copy.copy(Shared(folder)))
        own = RULED + "snippets: {a: '1'}\n"
        assert not propose_dialog._uses_shared(own.replace("select 1 as x", "select {{ snippet('a') }} as x"))
        (folder / "snippets" / "sources.yml").write_text("t: {datasource: a, sql: select 1 x}\n")
        assert propose_dialog._uses_shared("id: r\ntitle: R\nsources: shared\nsql: select x from t\nresult_columns: [{name: x}]\n")


def test_many_queries_do_not_hold_the_board(page, fake):
    """Each source's query is within the limits; all of them took 34 s at each click."""
    import time

    at = open_it(page())
    twice = "".join(f"  s{n}: \"{{{{ snippet('s{n - 1}') }}}} {{{{ snippet('s{n - 1}') }}}}\"\n" for n in range(1, 9))
    text = ("id: sales\ntitle: S\nsql: select 1 n\nresult_columns: [{name: n}]\nsnippets:\n  s0: \"" + "a " * 900 + "\"\n" + twice + "sources:\n"
            + "".join(f"  t{n}: {{datasource: demo, sql: \"select 1 n {{{{ snippet('s8') }}}}\"}}\n" for n in range(40)))
    start = time.perf_counter()
    next(t for t in at.text_area if str(t.key).startswith("yb:edit:yaml:")).input(text).run(timeout=60)
    assert time.perf_counter() - start < 10 and "over 1,000,000 characters" in errors(at)


def test_what_cannot_be_told_is_said_to_the_reviewer(page, fake, monkeypatch):
    monkeypatch.setattr(propose_dialog, "_one_query", lambda *_: None)
    change(open_it(page("ana@example.com")))
    assert "cannot be told" not in fake.requests[0]["body"]  # the query is as it was
    at = open_it(page("ana@example.com"))
    sql = next(t for t in at.text_area if str(t.key).startswith("yb:edit:sql:"))
    sql.input(sql.value + "\n-- x").run()
    at.text_input(key="yb:edit_why").set_value("why")
    at.button(key="yb:edit_save").click().run()
    body = fake.requests[1]["body"]
    assert body.index("whether the SQL is one query cannot be told") < body.index("the SQL query")


ALIASES = "x0: &x0 [a, a, a, a, a, a, a, a, a, a]\n" + "".join(f"x{n}: &x{n} [{', '.join([f'*x{n - 1}'] * 10)}]\n" for n in range(1, 9))


def test_a_text_that_would_stop_the_board(page, fake):
    """400 characters of aliases took 38 s and 640 MB, for every reader of the board."""
    import time

    at = open_it(page("ana@example.com"))
    for text in ("id: sales\n" + ALIASES, "id: sales\n" + "#" * propose.TEXT):
        yaml = next(t for t in at.text_area if str(t.key).startswith("yb:edit:yaml:"))
        start = time.perf_counter()
        yaml.input(text).run()
        assert time.perf_counter() - start < 10 and not at.exception
        assert "too long to be proposed" in errors(at)
        at.button(key="yb:edit_save").click().run()
        assert not fake.requests
    sql = next(t for t in at.text_area if str(t.key).startswith("yb:edit:sql:"))
    sql.input("select '" + "a" * 300_000 + "'").run()
    assert "too long to be proposed" in errors(at) and not at.exception


def test_a_long_title_is_not_loaded(page, monkeypatch):
    """The pickers of the opening chart read the forms before the draft is written."""
    from yamlboard import report_forms

    load, sizes = report_forms.without_view, []
    monkeypatch.setattr(report_forms, "without_view", lambda doc, shared: sizes.append(len(repr(doc))) or load(doc, shared))
    at = open_it(page("ana@example.com"))
    next(t for t in at.text_input if str(t.key).startswith("yb:edit:title:")).set_value("a" * 300_000).run()
    assert "too long to be proposed" in errors(at) and not at.exception and sizes and max(sizes) < 2 * propose.TEXT


def test_openings_are_counted(page, fake, monkeypatch):
    at = page("ana@example.com")
    monkeypatch.setattr(propose, "ASKS_A_PERSON", 1)
    open_it(at)
    at.button(key="yb:edit_cancel").click().run()
    asked = len(fake.asked)
    open_it(at)
    assert "too many tries" in errors(at) and len(fake.asked) == asked


def test_no_name_in_a_public_repository(page, fake):
    fake.private = False
    at = open_it(page("ana@example.com"))
    assert any("is public" in c.value for c in at.caption)
    change(at)
    assert len(fake.requests) == 1
    assert "Ana" not in json.dumps(fake.requests) and "Ana" not in fake.messages[0]
    assert not at.error


def test_the_audit_trail_has_the_number(page, fake, tmp_path, monkeypatch):
    trail = tmp_path / "audit.jsonl"
    monkeypatch.setenv(audit.VAR, str(trail))
    change(open_it(page("ana@example.com")))
    lines = [e for e in map(json.loads, trail.read_text().splitlines()) if e["event"] == "propose"]
    assert [e["outcome"] for e in lines] == ["started", "ok"] and lines[0]["email"] == "ana@example.com"
    assert f"Proposal {lines[0]['proposal']}, which the board's audit trail records" in fake.requests[0]["body"]


def test_too_many(page, fake, monkeypatch):
    monkeypatch.setattr(propose, "A_PERSON", 0)
    assert "too many proposals" in errors(change(open_it(page("ana@example.com")))) and not fake.requests


def test_never_in_a_frame(folder, monkeypatch):
    monkeypatch.setattr(propose_dialog.embedding, "framed", lambda: True)
    assert not propose_dialog.enabled()


def test_not_once_the_rules_went_away(folder, monkeypatch):
    monkeypatch.setenv("YAMLBOARD_RULED", "1")
    assert not propose_dialog.enabled()


# --- the command ------------------------------------------------------------------------------------------------------

@pytest.fixture
def run(fake, tmp_path, monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(cli, "_streamlit", lambda app, env, *_: seen.update(env) or 0)

    def go(*args, rules=False):
        seen.clear()
        if rules:
            (tmp_path / "access.yml").write_text(ACCESS)
        code = cli.main(["run", str(tmp_path), "--propose", f"{fake.url}/acme/bi", "--propose-service", "github", *args])
        return code, dict(seen), capsys.readouterr().err

    return go


def test_the_command(run, fake, monkeypatch):
    code, env, said = run("--propose-folder", "bi/reports")
    assert code == 0 and json.loads(env[PROPOSE_VAR])["folder"] == "bi/reports" and "protected" not in said
    assert env["STREAMLIT_SERVER_ADDRESS"] == "localhost"  # no rules say who may
    fake.protected = False
    assert "not known to be protected" in run()[2]
    code, env, _ = run("--server.address", "0.0.0.0", rules=True)
    assert code == 0 and PROPOSE_VAR in env
    fake.token = "another"
    code, _, said = run()
    assert code == 0 and "may not work" in said and TOKEN not in said


def test_the_command_refuses(run, tmp_path, monkeypatch):
    assert run("--edit")[0] == 2
    assert run("--server.address", "0.0.0.0")[0] == 2
    assert run("--audit", str(tmp_path / "a.jsonl"))[0] == 2
    monkeypatch.delenv(forge.TOKEN)
    code, _, said = run()
    assert code == 2 and "is not set" in said
    assert cli.main(["run", str(tmp_path), "--propose-branch", "x"]) == 2
