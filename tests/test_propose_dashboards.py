"""Dashboards proposed from the board (propose_dialog.py, propose.dashboard_text), on a fake service."""

import json
import shutil

import pytest

from tests.conftest import EXAMPLES
from tests.fake_forge import TOKEN, FakeForge
from tests.test_propose import APP, SALES, target_of, words
from tests.test_unsaved import browser_tab  # noqa: F401 — the fixture
from yamlboard import board, forge, propose, unsaved
from yamlboard.names import PROPOSE_VAR

FILE = "bi/reports/dashboards/overview.json"
TEXT = (EXAMPLES / "dashboards" / "overview.json").read_text("utf-8")
ACCESS = """providers: [google]
rights: {dba: {emails: [dba@example.com]}}
profiles: {editor: {emails: [ana@example.com, dba@example.com]}}
"""


@pytest.fixture(params=["github", "gitlab"])
def service(request):
    return request.param


@pytest.fixture
def fake(monkeypatch):
    made = FakeForge({FILE: TEXT.encode(), SALES: b"id: sales\n"})
    monkeypatch.setenv(forge.TOKEN, TOKEN)
    yield made
    made.close()


@pytest.fixture
def page(tmp_path, fake, service, monkeypatch):
    from streamlit.testing.v1 import AppTest

    folder = tmp_path / "reports"
    shutil.copytree(EXAMPLES, folder)
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(folder))
    monkeypatch.setenv(PROPOSE_VAR, target_of(fake, service).dumps())
    monkeypatch.setattr(propose, "QUOTA", propose.Quota())
    monkeypatch.setattr(propose, "ASKS", propose.Asks())
    monkeypatch.setattr(board, "missing_auth_packages", lambda *_: [])
    monkeypatch.setattr(board, "missing_providers", lambda _: [])
    board._workspace.clear()
    board._access.clear()

    def make(email="ana@example.com"):
        if email:
            (folder / "access.yml").write_text(ACCESS)
            monkeypatch.setattr(board, "claims", lambda: {"iss": "g", "sub": email, "email": email, "email_verified": True, "name": "Ana Diaz"})
        at = AppTest.from_file(str(APP), default_timeout=60).run()
        at.switch_page("board_pages/dashboard.py").run()
        assert not at.exception
        return at

    yield make
    board._workspace.clear()
    board._access.clear()


def click(at, key):
    at.button(key=key).click().run()
    assert not at.exception, at.exception
    return at


def named(at, name):
    next(t for t in at.text_input if str(t.key).endswith(":name") and str(t.key).startswith("dash:")).set_value(name).run()
    return at


def send(at, why="Finance asked"):
    click(at, "dashboard:propose_open")
    at.text_input(key="yb:edit_why").set_value(why)
    return click(at, "yb:propose_send")


def errors(at):
    return " ".join(e.value for e in at.error)


def proposed(fake):
    made, = fake.requests
    return made, fake.files(made["source_branch"])


def test_a_change_keeps_what_its_author_may_not_see(page, fake):
    """`ash-activity` is for the DBAs: its chart is counted, not named, and stays in the file."""
    at = click(page(), "dashboard:propose")
    captions = " ".join(c.value for c in at.caption)
    assert "1 chart you cannot see is not shown here. Your proposal keeps it." in captions
    assert "Database activity" not in words(at) and "ash-activity" not in words(at)
    send(named(at, "Sales overview"))
    assert not at.error and any("is proposed" in s.value for s in at.success)
    made, files = proposed(fake)
    assert files[FILE].decode() == TEXT.replace('"name": "Overview"', '"name": "Sales overview"')  # that line only
    assert "other keys: `name`" in made["body"] and "ash-activity" not in made["body"] and "`Ana Diaz`" in made["body"]
    click(at, "yb:propose_close")
    assert "dashboard:propose" in {b.key for b in at.button} and fake.files("main")[FILE] == TEXT.encode()


def test_someone_who_sees_all(page):
    at = click(page("dba@example.com"), "dashboard:propose")
    assert not any("cannot see" in c.value for c in at.caption)
    assert not any("not the version the board shows" in i.value for i in at.info)


def test_a_view_file_that_the_board_does_not_have(page, fake):
    """Nothing says which report it is on: its chart is counted, and stays."""
    text = TEXT.replace('"cells": [\n', '"cells": [\n    {"view": "views/secret.json"},\n')
    fake.push("main", {FILE: text.encode()})
    at = click(page(), "dashboard:propose")
    assert "2 charts you cannot see" in " ".join(c.value for c in at.caption) and "secret" not in words(at)
    send(named(at, "Mine"))
    assert proposed(fake)[1][FILE].decode() == text.replace('"name": "Overview"', '"name": "Mine"')


def test_a_report_the_board_does_not_know_is_not_named(page, fake):
    doc = json.loads(TEXT)
    doc["cells"].append({"report": "salaries", "title": "Salaries"})
    fake.push("main", {FILE: json.dumps(doc).encode()})
    at = click(page(), "dashboard:propose")
    assert "2 charts you cannot see" in " ".join(c.value for c in at.caption) and "alaries" not in words(at)
    assert any("not the version the board shows" in i.value for i in at.info)


def test_a_dashboard_with_nothing_to_see(page, fake):
    at = page()
    fake.push("main", {FILE: json.dumps({**json.loads(TEXT), "cells": [{"report": "ash-activity"}]}).encode()})
    click(at, "dashboard:propose")
    assert "cannot be opened from here" in errors(at) and "dash:draft" not in at.session_state


def test_a_failure_loses_nothing(page, fake):
    at = named(click(page(), "dashboard:propose"), "Mine")
    fake.fail("GET", "acme/bi", 503)
    send(at)
    assert "does not answer" in errors(at) and at.text_input(key="yb:edit_why").value == "Finance asked"
    click(at, "yb:propose_send")
    assert b'"Mine"' in proposed(fake)[1][FILE]


def test_a_reload_does_not_bring_a_proposal_back(page, browser_tab):  # noqa: F811
    at = named(click(page(), "dashboard:propose"), "Mine")
    assert not unsaved._KEPT and not browser_tab
    at.session_state[unsaved.KEY] = "from a new dashboard edited before"
    assert not named(at, "Mine too").exception and not unsaved._KEPT
    at = page()
    assert "dash:draft" not in at.session_state and "Mine" not in words(at)


def test_a_reload_brings_a_new_dashboard_back(page, browser_tab, fake, tmp_path):  # noqa: F811
    """It is in no file: it holds what its author chose. A chart of a report closed to them since is neither drawn nor sent."""
    at = page()
    at.session_state["dash:incoming"] = [{"report": r, "title": None, "view": {}, "settings": {}} for r in ("sales", "places")]
    named(click(at, "dashboard:new"), "Mine")
    assert unsaved._KEPT
    file = tmp_path / "reports" / "places.yml"
    file.write_text(file.read_text("utf-8") + "\nrights: [dba]\n", encoding="utf-8")
    board._workspace.clear()
    board._access.clear()
    at = page()
    assert any("reloaded are back" in c.value for c in at.caption) and not at.exception
    assert "Energy sites" not in words(at) and any("No report `places` can be shown here" in c.value for c in at.caption)
    send(at)
    assert "a report you may not open any more" in errors(at) and not fake.requests


def test_leaving_says_that_nothing_is_proposed(page):
    at = click(page(), "dashboard:propose")
    assert at.button(key="dashboard:discard").label == "Close"
    named(at, "Mine")
    said = [m.value for m in at.markdown]
    assert "Your change is not proposed." in said and not any("goes back to what it was" in m for m in said)
    assert at.button(key="dashboard:discard").label == "Yes, discard it" and "Discard changes" not in words(at)
    assert "dash:draft" not in click(at, "dashboard:discard").session_state


def test_no_reason_no_proposal(page, fake):
    assert "say why" in errors(send(named(click(page(), "dashboard:propose"), "Mine"), why="")) and not fake.requests


def test_a_new_dashboard_takes_a_free_name(page, fake):
    """Its charts are the ones on the page; the name of the file is one that the main branch does not have."""
    at = page()
    at.session_state["dash:incoming"] = [{"report": "sales", "title": "Orders", "view": {}, "settings": {}}]
    click(at, "dashboard:new")
    assert any("propose it or close it" in c.value for c in at.caption)
    assert not any("no *Save*" in i.value for i in at.info)  # here, *Propose* is what to do
    send(named(at, "Overview"))
    assert not at.error
    made, files = proposed(fake)
    assert files[FILE] == TEXT.encode()
    doc = json.loads(files["bi/reports/dashboards/overview-2.json"])
    assert doc["name"] == "Overview" and [c["report"] for c in doc["cells"]] == ["sales"]
    assert "a new dashboard, charts: 1" in made["body"] and made["title"] == "overview\u20112: Finance asked"


def test_a_chart_of_a_hidden_report_is_refused(fake, monkeypatch):
    """What the page would send is read again: a right may have gone since, or the page be made to say something else."""
    from yamlboard import propose_dialog
    from yamlboard.engine import Workspace

    monkeypatch.setattr(board, "workspace", lambda: Workspace({}, {}))
    monkeypatch.setattr(board, "dashboards_dir", lambda: EXAMPLES / "dashboards")
    with pytest.raises(propose_dialog.Refused, match="may not open"):
        propose_dialog.send_dashboard(TEXT, TEXT, None, set(), set(), {"name": "new dashboard"})
    assert not fake.asked


def test_a_reader_proposes_nothing(page):
    at = page("reader@example.com")
    assert not any("propose" in str(b.key) for b in at.button)


def test_the_file_of_a_new_one_is_never_written_over(fake, service):
    client = forge.forge(target_of(fake, service))
    main = client.main()
    with pytest.raises(forge.ForgeError) as e:
        client.propose(main, main.commit, "yamlboard/x", FILE, b"new", "m", "t", "b", new=True)
    assert e.value.kind == "taken" and fake.files("yamlboard/x")[FILE] == TEXT.encode()


# --- the text ---------------------------------------------------------------------------------------------------------

def test_a_chart_in_a_view_file_stays_where_it_was():
    old = json.dumps({"name": "D", "cells": [{"view": "secret.json"}, {"report": "a"}, {"report": "b"}], "colors": {"team": {"x": "#fff"}}}, indent=1)
    was = {"name": "D", "grid": {"columns": 2}, "cells": [{"report": "a"}, {"report": "b"}]}
    now = {**was, "cells": [{"report": "b"}, {"report": "a", "width": 2}]}
    out = propose.dashboard_text(old, json.dumps(now), json.dumps(was), {None}, {"team"}, {0})
    assert json.loads(out) == {"name": "D", "cells": [{"view": "secret.json"}, {"report": "b"}, {"report": "a", "width": 2}],
                               "colors": {"team": {"x": "#fff"}}}


def test_what_the_request_says_of_it():
    old = {"name": "D", "cells": [{"report": "a"}, {"report": "b"}]}
    assert propose.dashboard_changes(old, {**old, "cells": old["cells"][::-1]}) == ["the order of the charts"]
    assert propose.dashboard_changes(old, {"name": "E", "cells": [{"report": "a"}]}) == [
        "charts taken out: 1", "other keys: `name`"]


def test_a_dashboard_s_file_only(tmp_path):
    (tmp_path / "dashboards").mkdir()
    assert propose.dashboard_path("a/b.json", tmp_path / "dashboards", "bi") == "bi/dashboards/a/b.json"
    for file in ("../access.json", ".x/a.json", "a.yml"):
        with pytest.raises(ValueError):
            propose.dashboard_path(file, tmp_path / "dashboards", "bi")
