"""packaging/winget/make_manifests.py: the three manifests of a release, from a built executable."""

import hashlib
import importlib.util
from datetime import date
from pathlib import Path

import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "packaging" / "winget" / "make_manifests.py"
spec = importlib.util.spec_from_file_location("make_manifests", SCRIPT)
make_manifests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_manifests)


def test_project_reads_pyproject():
    meta = make_manifests.project()
    assert meta["license"] == "MIT"
    assert meta["version"].count(".") == 2
    assert ":" not in meta["version"] and meta["description"]


def test_manifests_from_a_local_executable(tmp_path):
    exe = tmp_path / "yamlboard-windows-x86_64.exe"
    exe.write_bytes(b"MZ not really an executable")
    assert make_manifests.main(["--exe", str(exe), "--version", "9.8.7", "--date", "2026-12-23",
                                "--out", str(tmp_path / "out")]) == 0

    folder = tmp_path / "out" / "manifests" / "j" / "JeanMichelDurand" / "yamlboard" / "9.8.7"
    files = {p.name: yaml.safe_load(p.read_text(encoding="utf-8")) for p in folder.iterdir()}
    version = files["JeanMichelDurand.yamlboard.yaml"]
    installer = files["JeanMichelDurand.yamlboard.installer.yaml"]
    locale = files["JeanMichelDurand.yamlboard.locale.en-US.yaml"]

    for manifest in files.values():                  # every file names the same package and version
        assert manifest["PackageIdentifier"] == "JeanMichelDurand.yamlboard"
        assert manifest["PackageVersion"] == "9.8.7"
        assert manifest["ManifestVersion"] == make_manifests.SCHEMA
    assert version["DefaultLocale"] == locale["PackageLocale"] == "en-US"
    assert installer["InstallerType"] == "portable" and installer["Commands"] == ["yamlboard"]
    assert installer["ReleaseDate"] == date(2026, 12, 23)
    [x64] = installer["Installers"]
    assert x64["InstallerUrl"].endswith("/releases/download/v9.8.7/yamlboard-windows-x86_64.exe")
    assert x64["InstallerSha256"] == hashlib.sha256(exe.read_bytes()).hexdigest().upper()
    assert locale["ShortDescription"] == make_manifests.project()["description"]
    assert len(locale["Tags"]) <= 16                  # winget-pkgs' limit
