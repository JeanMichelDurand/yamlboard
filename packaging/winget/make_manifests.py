"""Write the winget manifests of one release: the version, installer and default-locale files that a pull request to
microsoft/winget-pkgs adds under manifests/j/JeanMichelDurand/yamlboard/<version>/.

Needed by hand once, for the first submission; after it, release.yml's `winget` job (winget-releaser) derives each new
version from the one already in winget-pkgs. Standard library only, so it runs with any Python 3.10+:

    python packaging/winget/make_manifests.py --exe dist/yamlboard-windows-x86_64.exe   # the built file
    python packaging/winget/make_manifests.py --download                                # the release's asset

The installer is the bare one-file executable, installed as `portable`: winget copies it and puts a command on PATH.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IDENTIFIER = "JeanMichelDurand.yamlboard"
REPO = "https://github.com/JeanMichelDurand/yamlboard"
ASSET = "yamlboard-windows-x86_64.exe"
SCHEMA = "1.10.0"   # a frozen schema version, the one the generated files declare
TAGS = ["yaml", "sql", "reporting", "dashboard", "bi", "streamlit", "duckdb", "postgresql", "csv", "parquet"]


def project() -> dict:
    """version, description and license from pyproject.toml's [project] table (no tomllib on Python 3.10)."""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    table = re.search(r"^\[project\]\n(.*?)(?=^\[)", text, re.MULTILINE | re.DOTALL).group(1)
    keys = ("version", "description", "license")
    return {key: re.search(rf'^{key} = "(.*)"$', table, re.MULTILINE).group(1) for key in keys}


def installer_url(version: str) -> str:
    return f"{REPO}/releases/download/v{version}/{ASSET}"


def sha256(data_or_path: bytes | Path) -> str:
    if isinstance(data_or_path, Path):
        digest = hashlib.sha256()
        with open(data_or_path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest().upper()
    return hashlib.sha256(data_or_path).hexdigest().upper()


def _header(kind: str) -> str:
    return (f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.{kind}.{SCHEMA}.schema.json\n"
            f"# Created by packaging/winget/make_manifests.py\n\n")


def _quoted(text: str) -> str:
    """A YAML double-quoted scalar: the description holds ':' and ';'."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def manifests(version: str, sha: str, release_date: date, meta: dict) -> dict[str, str]:
    """File name → content of the three manifests of `version`."""
    common = f"PackageIdentifier: {IDENTIFIER}\nPackageVersion: {version}\n"
    tags = "".join(f"- {t}\n" for t in TAGS)
    return {
        f"{IDENTIFIER}.yaml": (
            _header("version") + common
            + f"DefaultLocale: en-US\nManifestType: version\nManifestVersion: {SCHEMA}\n"),
        f"{IDENTIFIER}.installer.yaml": (
            _header("installer") + common
            + "InstallerType: portable\n"
            # The alias on PATH. The schema documents PortableCommandAlias for a portable inside a zip only; for a
            # bare .exe, Commands is what winget is expected to use. Check it once with `winget install --manifest`.
            + "Commands:\n- yamlboard\n"
            + "MinimumOSVersion: 10.0.0.0\n"
            + f"ReleaseDate: {release_date.isoformat()}\n"
            + "Installers:\n"
            + "- Architecture: x64\n"
            + f"  InstallerUrl: {installer_url(version)}\n"
            + f"  InstallerSha256: {sha}\n"
            + f"ManifestType: installer\nManifestVersion: {SCHEMA}\n"),
        f"{IDENTIFIER}.locale.en-US.yaml": (
            _header("defaultLocale") + common
            + "PackageLocale: en-US\n"
            + "Publisher: JeanMichelDurand\n"
            + f"PublisherUrl: {REPO.rsplit('/', 1)[0]}\n"
            + f"PublisherSupportUrl: {REPO}/issues\n"
            + "PackageName: yamlboard\n"
            + f"PackageUrl: {REPO}\n"
            + f"License: {meta['license']}\n"
            + f"LicenseUrl: {REPO}/blob/v{version}/LICENSE\n"
            + f"ShortDescription: {_quoted(meta['description'])}\n"
            + "Moniker: yamlboard\n"
            + "Tags:\n" + tags
            + f"ReleaseNotesUrl: {REPO}/releases/tag/v{version}\n"
            + f"ManifestType: defaultLocale\nManifestVersion: {SCHEMA}\n"),
    }


def write(out: Path, version: str, files: dict[str, str]) -> Path:
    """Under `out`, the same path as in winget-pkgs, so the folder can be copied into a clone of it."""
    folder = out / "manifests" / IDENTIFIER[0].lower() / Path(*IDENTIFIER.split(".")) / version
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    return folder


def main(argv: list[str] | None = None) -> int:
    meta = project()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--exe", type=Path, help="the built Windows executable, hashed locally")
    source.add_argument("--download", action="store_true", help="hash the asset of the GitHub release")
    parser.add_argument("--version", default=meta["version"], help="default: pyproject.toml's version")
    parser.add_argument("--date", type=date.fromisoformat, default=date.today(), help="release date, YYYY-MM-DD")
    parser.add_argument("--out", type=Path, default=ROOT / "packaging" / "winget" / "out")
    args = parser.parse_args(argv)

    if args.exe:
        sha = sha256(args.exe)
    else:
        with urllib.request.urlopen(installer_url(args.version), timeout=120) as response:
            sha = sha256(response.read())
    folder = write(args.out, args.version, manifests(args.version, sha, args.date, meta))
    print(f"{folder}\n  {ASSET}  SHA256 {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
