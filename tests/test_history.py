"""A report's history (history.py, history_dialog.py), on Git repositories made here."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import EXAMPLES
from yamlboard import board, cli, history
from yamlboard.names import HISTORY_VAR

APP = Path(__file__).parents[1] / "src" / "yamlboard" / "app.py"
REPORT = "id: {id}\ntitle: {title}\nsql: select 1 as a, 2 as b, 3 as c\nresult_columns:\n  - name: a\n  - name: b\n"


class Repo:
    def __init__(self, root):
        self.root, self.days = root, 0
        root.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *args, **env):
        base = {"PATH": os.environ["PATH"], "HOME": str(self.root), "GIT_CONFIG_NOSYSTEM": "1"}
        who = {f"GIT_{w}_{k}": v for w in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "Ana"), ("EMAIL", "ana@example.com"))}
        return subprocess.run(["git", *args], cwd=self.root, env=base | who | env, check=True, capture_output=True, text=True).stdout

    def commit(self, message, author="Ana"):
        self.days += 1
        day = f"2026-01-{self.days:02d}T10:00:00+02:00"
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message, GIT_AUTHOR_NAME=author, GIT_AUTHOR_DATE=day, GIT_COMMITTER_DATE=day)

    def write(self, name, id="sales", title="Sales"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(REPORT.format(id=id, title=title))
        return path


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "repo")


def said(found):
    return [c.what for c in found.changes]


def test_who_when_and_why(repo):
    path = repo.write("reports/été.yml")
    repo.commit("First version")
    repo.write("reports/été.yml", title="Net sales")
    repo.commit("Sales without tax (#12)\n\nFinance asked\nfor it.\n\nCo-authored-by: Bob <bob@example.com>", author="Zoé")
    repo.write("reports/other.yml", id="other")
    repo.commit("Another report")
    found = history.of(path, "sales")
    last, first = found.changes
    assert (last.who, last.what, last.why) == ("Zoé", "Sales without tax (#12)", "Finance asked for it.")
    assert last.when.isoformat() == "2026-01-02T08:00:00+00:00" and first.what == "First version"
    assert not (found.more or found.partial or found.unsaved)
    assert [last.id, first.id] == repo.git("log", "--format=%H", "--", "reports").split()[1:]


def test_no_email_nor_hidden_text(repo):
    path = repo.write("sales.yml")
    repo.commit("Ask ana@example.com \u202eabc", author="ana.b@example.com")
    change, = history.of(path, "sales").changes
    assert (change.who, change.what) == ("ana.b", "Ask … abc")


def test_a_renamed_file_keeps_its_history(repo):
    repo.write("a.yml")
    repo.commit("Made")
    (repo.root / "sub").mkdir()
    repo.git("mv", "a.yml", "sub/b.yml")
    repo.commit("Moved")
    path = repo.write("sub/b.yml", title="New")
    repo.commit("Changed")
    assert said(history.of(path, "sales")) == ["Changed", "Moved", "Made"]


def test_another_reports_messages_are_not_told(repo):
    """A copy, a file that takes a deleted one's name or its place: Git takes each for the restricted report."""
    repo.write("salaries.yml", id="salaries")
    repo.commit("Fire Bob")
    copy = repo.write("copy.yml")
    repo.commit("A copy")
    assert "Fire Bob" in repo.git("log", "--follow", "--format=%s", "--", "copy.yml")  # what is guarded against
    assert said(history.of(copy, "sales")) == ["A copy"]
    (repo.root / "salaries.yml").unlink()
    moved = repo.write("moved.yml", id="moved")
    repo.commit("In its place")
    assert said(history.of(moved, "moved")) == ["In its place"]
    same = repo.write("salaries.yml", id="new")
    repo.commit("Its name again")
    assert said(history.of(same, "new")) == ["Its name again"]


def test_a_version_with_a_mistake_is_told(repo):
    path = repo.write("sales.yml")
    repo.commit("Made")
    path.write_text("id: [\n")
    repo.commit("Broken")
    repo.write("sales.yml", title="Again")
    repo.commit("Mended")
    assert said(history.of(path, "sales")) == ["Mended", "Broken", "Made"]


def test_a_mistake_in_another_report_s_file(repo):
    """The file was another report's: what was said of its versions with a mistake is not told here."""
    path = repo.write("a.yml", id="salaries")
    repo.commit("Made")
    path.write_text("id: [salaries\n")
    repo.commit("Fire Bob")
    path.write_text("title: x\n")
    repo.commit("Fire Eve")
    repo.write("a.yml")
    repo.commit("Sales now")
    assert said(history.of(path, "sales")) == ["Sales now"]


def test_nothing_older_says_whose_it_was(repo):
    path = repo.write("sales.yml")
    path.write_text("id: [\n")
    repo.commit("Broken from the start")
    repo.write("sales.yml")
    repo.commit("Mended")
    assert said(history.of(path, "sales")) == ["Mended"]


def test_an_id_that_is_no_text(repo):
    """Written out, it would take all the memory."""
    path = repo.write("sales.yml")
    repo.commit("Made")
    bomb = "x0: &x0 [a, a]\n" + "".join(f"x{n}: &x{n} [{', '.join([f'*x{n - 1}'] * 10)}]\n" for n in range(1, 12))
    path.write_text(bomb + "? id\n: *x11\n")
    repo.commit("Large")
    one_line = "{b: &b0 {k: v}, " + ", ".join(f"c{n}: &b{n} {{<<: [{', '.join([f'*b{n - 1}'] * 10)}]}}" for n in range(1, 12)) + "}"
    path.write_text(f"id: {one_line}\n")
    repo.commit("Merged")
    path.write_text("id: 12\n")
    repo.commit("A number")
    assert history.of(path, "12").changes[0].what == "A number" and len(history.of(path, "12").changes) == 1
    repo.write("sales.yml")
    repo.commit("Again")
    assert said(history.of(path, "sales")) == ["Again"]
    path.write_text(path.read_text().replace("id: sales", "id: sales # x"))
    for text in (bomb + "? id\n: *x11\n", f"id: {one_line}\n"):
        assert history._id(text.encode()) is history.UNREADABLE


def test_many_versions_with_a_mistake(repo, monkeypatch):
    """Looked through a few at a time, across a rename, and not for ever."""
    monkeypatch.setattr(history, "MOST", 3)
    repo.write("a.yml")
    repo.commit("Made")
    repo.git("mv", "a.yml", "b.yml")
    repo.commit("Moved")
    for n in range(6):
        (repo.root / "b.yml").write_text(f"id: [{n}\n")
        repo.commit(f"Broken {n}")
    path = repo.write("b.yml")
    repo.commit("Mended")
    found = history.of(path, "sales")
    assert said(found) == ["Mended", "Broken 5", "Broken 4"] and found.more
    monkeypatch.setattr(history, "LOOK", 4)
    found = history.of(path, "sales")
    assert said(found) == ["Mended"] and found.more


def test_a_long_message_and_a_local_address(repo):
    import time

    path = repo.write("sales.yml")
    repo.commit("Ask ana@localhost or <bob@example.com>\n\n" + "a" * 60_000 + "\n\n" + "b@" * 30_000, author="ana@localhost")
    start = time.perf_counter()
    change, = history.of(path, "sales").changes
    assert time.perf_counter() - start < 2  # 6 s before
    assert (change.who, change.what) == ("ana", "Ask … or …") and len(change.why) == history.WHY


def test_what_is_not_committed(repo):
    path = repo.write("sales.yml")
    assert history.of(path, "sales") == history.History((), unsaved=True)  # no commit at all
    repo.commit("Made")
    path.write_text(path.read_text() + "# more\n")
    assert history.of(path, "sales").unsaved
    new = repo.write("new.yml", id="new")
    assert history.of(new, "new") == history.History((), unsaved=True)


def test_a_shallow_copy_says_what_it_lacks(repo, tmp_path):
    """Its oldest commit seems to have made every file: it is nobody's change."""
    repo.write("sales.yml")
    repo.commit("Made")
    repo.write("other.yml", id="other")
    repo.commit("Not about sales")
    repo.git("clone", "-q", "--depth", "1", f"file://{repo.root}", str(tmp_path / "copy"))
    assert history.of(tmp_path / "copy" / "sales.yml", "sales") == history.History((), partial=True)


def test_the_last_changes_only(repo, monkeypatch):
    monkeypatch.setattr(history, "MOST", 2)
    for n in range(3):
        path = repo.write("sales.yml", title=f"v{n}")
        repo.commit(f"v{n}")
    found = history.of(path, "sales")
    assert said(found) == ["v2", "v1"] and found.more


def test_git_fails_or_waits(repo, monkeypatch, tmp_path):
    path = repo.write("sales.yml")
    with pytest.raises(history.HistoryError):
        history.of(tmp_path / "x.yml", "x")  # no repository
    monkeypatch.setattr(history, "TIMEOUT", 0)
    with pytest.raises(history.HistoryError, match="more than"):
        history.of(path, "sales")


def test_the_shell_does_not_point_elsewhere(repo, monkeypatch, tmp_path):
    path = repo.write("sales.yml")
    repo.commit("Made")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "none"))
    assert said(history.of(path, "sales")) == ["Made"]


def test_a_deployed_copy_brings_its_own(tmp_path, monkeypatch):
    """Even where Git is, and the copy lies in a repository."""
    from yamlboard import bundle

    def made(changes, name="v", **more):
        one = {"changes": changes, "more": False, "partial": False, **more}
        bundle.unpack(bundle.Bundle("a" * 40, "x", "1", False, {"team/sales.yml": b"id: sales\n"}, {"sales": one}), tmp_path / name)
        return tmp_path / name / "team" / "sales.yml"

    change = {"id": "c1", "when": "2026-07-01T23:00:00Z", "who": "ana@example.com", "what": "Ask ben@example.com \u202enow"}
    monkeypatch.setattr(history, "git", lambda *_, **__: pytest.fail("Git was asked"))
    path = made([change], more=True)
    found = history.of(path, "sales")
    assert (found.changes[0].who, found.changes[0].what, found.changes[0].when.hour) == ("ana", "Ask … now", 23)
    assert found.more and not found.partial and not found.unsaved
    assert history.of(path, "costs") == history.History(())
    monkeypatch.setattr(history.shutil, "which", lambda _: None)
    assert history.offered(path.parent)
    with pytest.raises(history.HistoryError):
        history.of(made([{**change, "when": "yesterday"}], "w"), "sales")
    (tmp_path / "v" / bundle.MANIFEST).write_text("{}")
    with pytest.raises(history.HistoryError):
        history.of(path, "sales")


# --- on the page ------------------------------------------------------------------------------------------------------

@pytest.fixture
def page(repo, monkeypatch):
    from streamlit.testing.v1 import AppTest

    shutil.copytree(EXAMPLES, repo.root / "reports")
    repo.commit("**Sales** [net](https://x.example)\n\nFinance asked")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(repo.root / "reports"))
    monkeypatch.delenv("YAMLBOARD_EDIT", raising=False)
    monkeypatch.setenv(HISTORY_VAR, "1")
    board._workspace.clear()
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["report"] = "sales"
    yield at
    board._workspace.clear()


def shown(at):
    return any(b.key == "yb:history" for b in at.button)


def test_the_page_shows_it(page):
    page.run()
    page.button(key="yb:history").click().run()
    assert not page.exception
    texts = [m.value for m in page.markdown]
    assert any(r"\*\*Sales\*\*" in t for t in texts) and "Finance asked" in texts  # as written, no link
    assert any(c.value.replace("\\", "") == "Ana, 2026-01-01 08:00 UTC" for c in page.caption)


def test_the_time_is_the_board_s(page, repo):
    (repo.root / "reports" / "board.yml").write_text("time_zone: America/New_York\ndates: 31/12/2026\n")
    page.run()
    page.button(key="yb:history").click().run()
    assert any(c.value.replace("\\", "") == "Ana, 01/01/2026 03:00 New York" for c in page.caption), [c.value for c in page.caption]


def test_only_when_asked_for(page, monkeypatch):
    monkeypatch.delenv(HISTORY_VAR)
    assert not shown(page.run())
    monkeypatch.setenv("YAMLBOARD_EDIT", "1")
    assert shown(page.run())


def test_no_button_without_git(page, monkeypatch):
    monkeypatch.setattr(history.shutil, "which", lambda _: None)
    assert not shown(page.run())


def test_no_button_in_a_frame(page, monkeypatch):
    from yamlboard import embedding, history_dialog

    monkeypatch.setattr(embedding, "framed", lambda: True)
    assert not history_dialog.offered()


def test_a_failure_is_said_without_its_detail(page, monkeypatch):
    def fails(*_):
        raise history.HistoryError("dubious ownership in /srv/secret")
    monkeypatch.setattr(history, "of", fails)
    page.run()
    page.button(key="yb:history").click().run()
    assert not page.exception and not any("/srv" in w.value for w in page.warning)
    assert any("cannot be read" in w.value for w in page.warning)


def test_the_option_alone_turns_it_on(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(cli, "_streamlit", lambda app, env, *_: seen.update(env) or 0)
    monkeypatch.setenv(HISTORY_VAR, "1")
    cli.main(["run", str(tmp_path)])
    assert HISTORY_VAR not in seen
    cli.main(["run", str(tmp_path), "--history"])
    assert seen[HISTORY_VAR] == "1"
