"""Files written from the board (editing.py): only in the reports folder, only over the version read, or not at all."""

import os
import stat
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from yamlboard import editing


@pytest.fixture
def folder(tmp_path, monkeypatch):
    root = tmp_path / "reports"
    root.mkdir()
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(root))
    monkeypatch.setenv(editing.EDIT_VAR, "1")
    return root


def files(folder):
    return sorted(p.name for p in folder.rglob("*") if p.is_file())


def test_off_unless_the_board_was_started_to_edit(folder, monkeypatch):
    (folder / "a.yml").write_text("a: 1\n")
    assert editing.enabled()
    (folder / "access.yaml").write_text("allow: {}\n")  # added while the board runs: who may edit is unknown
    assert not editing.enabled()
    (folder / "access.yaml").unlink()
    monkeypatch.delenv(editing.EDIT_VAR)
    assert not editing.enabled()
    for call in (lambda: editing.read("a.yml"), lambda: editing.save("a.yml", "", None)):
        with pytest.raises(editing.EditError, match="--edit"):
            call()
    monkeypatch.setenv(editing.EDIT_VAR, "1")
    monkeypatch.delenv("YAMLBOARD_REPORTS")
    assert not editing.enabled()


def test_a_file_is_written_over_the_version_read(folder):
    path = folder / "a.yml"
    path.write_text("title: Été\n", encoding="utf-8")
    text, version = editing.read(path)
    assert text == "title: Été\n"
    new = editing.save(path, "title: Hiver\n", version)
    assert editing.read("a.yml") == ("title: Hiver\n", new) and files(folder) == ["a.yml"]
    with pytest.raises(editing.Changed, match="changed by someone else"):
        editing.save(path, "title: Late\n", version)
    path.unlink()
    with pytest.raises(editing.Changed, match="no longer there"):
        editing.save(path, "title: Late\n", new)
    assert files(folder) == []


def test_a_read_only_file_is_not_replaced(folder, monkeypatch):
    version = editing.save("a.yml", "a: 1\n", None)
    monkeypatch.setattr(os, "access", lambda *_: False)  # the tests may run as root, whom no mode stops
    with pytest.raises(editing.EditError, match="read-only"):
        editing.save("a.yml", "a: 2\n", version)
    assert (folder / "a.yml").read_text() == "a: 1\n"


def test_a_new_file_never_replaces_one(folder):
    version = editing.save("dashboards/mine.json", "{}\n", None)
    assert editing.read(folder / "dashboards" / "mine.json") == ("{}\n", version)
    with pytest.raises(editing.Changed, match="already exists"):
        editing.save("dashboards/mine.json", "[]\n", None)
    assert editing.read("dashboards/mine.json")[0] == "{}\n" and files(folder) == ["mine.json"]


def test_a_new_file_on_a_disk_without_hard_links(folder, monkeypatch):
    monkeypatch.setattr(os, "link", lambda *_: (_ for _ in ()).throw(OSError("not supported")))
    editing.save("a.yml", "a: 1\n", None)
    with pytest.raises(editing.Changed):
        editing.save("a.yml", "a: 2\n", None)
    assert (folder / "a.yml").read_text() == "a: 1\n" and files(folder) == ["a.yml"]


@pytest.mark.parametrize("path", ["../out.yml", "a/../../out.yml", "/etc/out.yml", "link/out.yml", "linked.yml"])
def test_nothing_is_written_outside_the_folder(folder, path):
    outside = folder.parent / "elsewhere"
    outside.mkdir()
    (outside / "kept.yml").write_text("kept: 1\n")
    try:
        (folder / "link").symlink_to(outside, target_is_directory=True)
        (folder / "linked.yml").symlink_to(outside / "kept.yml")
    except OSError:
        pytest.skip("no symbolic links here")
    for call in (lambda: editing.save(path, "x: 1\n", None), lambda: editing.read(path)):
        with pytest.raises(editing.EditError, match="outside"):
            call()
    assert files(outside) == ["kept.yml"] and (outside / "kept.yml").read_text() == "kept: 1\n"


@pytest.mark.parametrize("path", ["x.py", "x", ".git/config", "access.yml"])
def test_only_reports_and_dashboards_are_written(folder, path):
    with pytest.raises(editing.EditError):
        editing.save(path, "x", None)
    assert files(folder) == []


def test_a_link_inside_the_folder_stays_one(folder):
    (folder / "real.yml").write_text("a: 1\n")
    try:
        (folder / "alias.yml").symlink_to("real.yml")
    except OSError:
        pytest.skip("no symbolic links here")
    editing.save("alias.yml", "a: 2\n", editing.read("alias.yml")[1])
    assert (folder / "alias.yml").is_symlink() and (folder / "real.yml").read_text() == "a: 2\n"


@pytest.mark.parametrize(("before", "typed", "after"), [
    (b"a: 1\r\nb: 2\r\n", "a: 1\nb: 3\nc: 4\n", b"a: 1\r\nb: 3\r\nc: 4\r\n"),
    (b"a: 1\nb: 2\r\nc: 3\r\nd: 4", "a: 1\nb: 2\nx: 0\nc: 3\nd: 4", b"a: 1\nb: 2\r\nx: 0\r\nc: 3\r\nd: 4"),
    (b"\xef\xbb\xbfa: 1\n", "a: 2\n", b"\xef\xbb\xbfa: 2\n"),
])
def test_line_endings_and_the_mark_are_kept(folder, before, typed, after):
    path = folder / "a.yml"
    path.write_bytes(before)
    text, version = editing.read(path)
    assert "\r" not in text and "\ufeff" not in text
    assert editing.save(path, text, version) == version and path.read_bytes() == before  # nothing typed: byte for byte
    editing.save(path, typed, version)
    assert path.read_bytes() == after


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_the_mode_is_kept(folder):
    path = folder / "a.yml"
    path.write_text("a: 1\n")
    path.chmod(0o640)
    editing.save(path, "a: 2\n", editing.read(path)[1])
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_a_failed_write_leaves_the_file(folder, monkeypatch):
    path = folder / "a.yml"
    path.write_text("a: 1\n")
    monkeypatch.setattr(os, "replace", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        editing.save(path, "a: 2\n", editing.read(path)[1])
    assert path.read_text() == "a: 1\n" and files(folder) == ["a.yml"]


def test_of_two_saves_at_once_one_wins(folder):
    (folder / "a.yml").write_text("n: 0\n")
    version = editing.read("a.yml")[1]

    def one(i):
        try:
            editing.save("a.yml", f"n: {i}\n", version)
        except editing.Changed:
            return 0
        return 1

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(one, range(1, 17))) == 1


def test_a_file_that_is_not_text_is_refused(folder):
    (folder / "a.yml").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(editing.EditError, match="UTF-8"):
        editing.read("a.yml")
