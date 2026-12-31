"""The deployed copy's file: what ``read`` refuses, whoever made it."""

import io
import json
import os
import stat
import zipfile

import pytest

from yamlboard import bundle
from yamlboard.bundle import Bundle, BundleError, digest, pack, read, unpack

COMMIT = "a" * 40
FILES = {"access.yml": b"providers: [x]\n", "sales.yml": b"id: sales\n", "dashboards/a.json": b"{}"}


CHANGED = {"id": COMMIT, "when": "x", "who": "Ana", "what": "é"}
HISTORY = {"sales": {"changes": [CHANGED], "more": True, "partial": False}}


def made(files=FILES, sign_in=True, **changes) -> Bundle:
    return Bundle(**{"commit": COMMIT, "deployed_at": "2026-12-30T10:00:00Z", "yamlboard": "1.16.0", "sign_in": sign_in, "files": files,
                     **changes})


def crafted(files, *, entries=None, manifest=None, sign_in=True) -> bytes:
    """A zip that ``pack`` would not make, its manifest true to its files."""
    out = io.BytesIO()
    about = {"format": 1, "yamlboard": "1", "commit": COMMIT, "deployed_at": "x", "sign_in": sign_in, "history": {},
             "files": {n: digest(c) for n, c in files.items()}, **(manifest or {})}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(bundle.MANIFEST, json.dumps(about))
        for name, content in (entries or list(files.items())):
            z.writestr(name, content)
    return out.getvalue()


def test_what_is_packed_is_read_back():
    there = made(history=HISTORY)
    assert read(pack(there)) == there
    assert read(crafted(FILES)).files == FILES  # the zips made here are refused for what each test changes


@pytest.mark.parametrize("name", ["../x.yml", "/x.yml", "a/../../x.yml", "a//x.yml", "./x.yml", "a\\x.yml", "C:x.yml", ".env", "a/.git/x",
                                  "x.yml ", "a./x.yml", "x\n.yml", "a/", "aux?.yml", "x" * 300 + ".yml", "é" * 130 + ".yml", "a/" * 3000 + "x.yml", "a/" * 20 + "x.yml"])
def test_a_path_that_could_leave_the_folder_is_refused(name):
    with pytest.raises(BundleError):
        read(crafted({**FILES, name: b"x"}))
    if name != "a/":
        with pytest.raises(BundleError):
            pack(made({**FILES, name: b"x"}))


@pytest.mark.parametrize("other", ["Access.yml", "ACCESS.YML", "Dashboards/b.json", "access.yml/x", "dashboards"])
def test_two_names_one_system_takes_for_the_same_are_refused(other):
    with pytest.raises(BundleError):
        read(crafted({**FILES, other: b"x"}))


def test_a_name_given_twice_is_refused():
    with pytest.warns(UserWarning, match="Duplicate"):
        twice = crafted(FILES, entries=[*FILES.items(), ("access.yml", b"providers: [y]\n")])
    with pytest.raises(BundleError, match="twice"):
        read(twice)


@pytest.mark.parametrize("kind", [stat.S_IFLNK, stat.S_IFIFO, stat.S_IFDIR])
def test_what_is_not_a_plain_file_is_refused(kind):
    entry = zipfile.ZipInfo("sales.yml")
    entry.external_attr = (kind | 0o777) << 16
    with pytest.raises(BundleError, match="not a plain file"):
        read(crafted(FILES, entries=[("access.yml", FILES["access.yml"]), (entry, b"/etc/passwd")]))


def test_files_that_are_not_those_of_the_manifest_are_refused():
    for entries in ([("access.yml", b"providers: [evil]\n"), *list(FILES.items())[1:]],  # changed
                    list(FILES.items())[1:],  # the rules are gone
                    [*FILES.items(), ("more.yml", b"")]):
        with pytest.raises(BundleError, match="not those of its manifest"):
            read(crafted(FILES, entries=entries))


def test_a_folder_without_rules_is_open_only_when_that_was_said():
    without = {"sales.yml": b"id: sales\n"}
    for make in (lambda **k: pack(made(without, **k)), lambda **k: read(crafted(without, **k))):
        with pytest.raises(BundleError, match="no access.yml"):
            make(sign_in=True)
        make(sign_in=False)
    with pytest.raises(BundleError, match="has an access.yml"):
        read(crafted(FILES, sign_in=False))
    for lie in ("false", 0, None):  # only `false` itself
        with pytest.raises(BundleError):
            read(crafted(without, manifest={"sign_in": lie}))


def test_the_unpacked_size_is_counted_not_believed(monkeypatch):
    monkeypatch.setattr(bundle, "MAX_BYTES", 100_000)
    big = crafted({**FILES, "big.csv": b"0" * 200_000})
    assert len(big) < 5_000
    with pytest.raises(BundleError, match="too large once unpacked"):
        read(big)
    lie = big.replace((200_000).to_bytes(4, "little"), (10).to_bytes(4, "little"))  # both headers now say 10 bytes
    assert lie != big
    with pytest.raises(BundleError):
        read(lie)
    with pytest.raises(BundleError, match="at most"):
        pack(made({**FILES, "big.csv": b"0" * 200_000}))


@pytest.mark.parametrize("content", [b"", b"not a zip", b"PK\x05\x06" + b"\0" * 18])
def test_anything_else_is_refused(content):
    with pytest.raises(BundleError):
        read(content)


def test_every_cut_and_every_changed_byte_is_refused_or_harmless():
    whole = pack(made())
    for at in range(0, len(whole), 7):
        with pytest.raises(BundleError):
            read(whole[:at])
        changed = whole[:at] + bytes([whole[at] ^ 0xFF]) + whole[at + 1:]
        try:
            assert read(changed) == made()  # a date in a header, for instance
        except BundleError:
            pass


@pytest.mark.parametrize("manifest", [{"format": 2}, {"commit": "--output=x"}, {"commit": 3}, {"files": None}, {"deployed_at": "x" * 999},
                                      {"history": None}, {"history": {"a": [CHANGED]}}, {"history": {"a": {**HISTORY["sales"], "changes": [{"id": "x"}]}}},
                                      {"history": {"a": {**HISTORY["sales"], "partial": "no"}}},
                                      {"history": {"\ud800": HISTORY["sales"]}}, {"yamlboard": "\ud800"}])
def test_a_manifest_of_another_kind_is_refused(manifest):
    with pytest.raises(BundleError):
        read(crafted(FILES, manifest=manifest))


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_nobody_else_on_the_machine_reads_the_files(tmp_path):
    previous = os.umask(0)
    try:
        unpack(made(history=HISTORY), tmp_path / "v")
    finally:
        os.umask(previous)
    found = [tmp_path / "v", *(tmp_path / "v").rglob("*")]
    assert len(found) == 7
    assert {p.stat().st_mode & 0o077 for p in found} == {0}
    assert (tmp_path / "v" / "dashboards" / "a.json").read_bytes() == b"{}"


def test_the_history_is_found_beside_the_reports(tmp_path):
    from yamlboard.schema import load_reports

    unpack(made(history=HISTORY), tmp_path / "v")
    assert bundle.history_in(tmp_path / "v") == HISTORY
    assert bundle.history_in(tmp_path) is None  # an ordinary folder: Git is asked
    assert not [p for p in load_reports(tmp_path / "v")[1] if bundle.MANIFEST in p]
