import os

import pytest

from tests.conftest import EXAMPLES
from yamlboard import uploads


def test_a_folder_is_copied_without_its_own_name():
    root = uploads.write([("reports/sales.yml", b"a"), ("reports/dashboards/d.json", b"b"), ("reports/x.csv", b"c")])
    try:
        assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()) == [
            "dashboards/d.json", "sales.yml", "x.csv"]
    finally:
        uploads.remove(root)
    assert not root.exists()


def test_files_dropped_without_a_common_folder_keep_their_names():
    root = uploads.write([("a.yml", b""), ("sub/b.yml", b"")])
    try:
        assert (root / "a.yml").exists() and (root / "sub" / "b.yml").exists()
    finally:
        uploads.remove(root)


@pytest.mark.parametrize("name", ["reports/../escape.yml", "/etc/x.yml", "C:/x.yml", "..\\x.yml"])
def test_nothing_is_written_outside_the_copy(name, tmp_path, monkeypatch):
    monkeypatch.setattr(uploads.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(uploads.UploadError, match="not a path inside the folder"):
        uploads.write([("reports/ok.yml", b""), (name, b"")])
    assert list(tmp_path.iterdir()) == []  # the half-made copy is gone


def test_a_folder_without_a_report_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(uploads.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(uploads.UploadError, match="no report"):
        uploads.write([("data/x.csv", b"1")])
    assert list(tmp_path.iterdir()) == []


def test_a_datasources_file_alone_is_not_a_report(tmp_path, monkeypatch):
    monkeypatch.setattr(uploads.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(uploads.UploadError, match="no report"):
        uploads.write([("r/datasources.yml", b"{}"), ("r/x.csv", b"1")])
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="a colon names an alternate data stream on Windows")
def test_a_colon_in_a_file_name_is_kept():
    root = uploads.write([("r/a.yml", b""), ("r/data/run-12:00.csv", b"1")])
    try:
        assert (root / "data" / "run-12:00.csv").exists()
    finally:
        uploads.remove(root)


def test_remove_leaves_other_folders_alone(tmp_path):
    uploads.remove(tmp_path)
    assert tmp_path.exists()


def test_the_examples_load_from_a_copy():
    from yamlboard.engine import Workspace

    files = [(f"reports/{p.relative_to(EXAMPLES).as_posix()}", p.read_bytes()) for p in EXAMPLES.rglob("*") if p.is_file()]
    root = uploads.write(files)
    try:
        assert Workspace.open(root).reports.keys() == Workspace.open(EXAMPLES).reports.keys()
    finally:
        uploads.remove(root)


@pytest.mark.parametrize("name", ["board.yml", "board.yaml"])
def test_the_board_s_settings_alone_are_not_a_report(tmp_path, monkeypatch, name):
    monkeypatch.setattr(uploads.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(uploads.UploadError, match="no report"):
        uploads.write([(f"r/{name}", b"region: fr-FR"), ("r/x.csv", b"1")])
    root = uploads.write([(f"r/{name}", b"id: board\ntitle: B\nsql: select 1 as n"), ("r/x.csv", b"1")])  # a report of that name
    uploads.remove(root)
