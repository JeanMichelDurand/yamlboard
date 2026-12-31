"""Write what conda-forge and winget need for one release: its version and the sha256 of its files, filled in. Nothing is sent
anywhere: packaging/README.md says what a maintainer does with the result. Standard library only, Python 3.10+:

    python packaging/make_packages.py --version 1.16.0                    # downloads the release's files, and PyPI's sdist
    python packaging/make_packages.py --version 1.16.0 --files release/   # those files, already downloaded: no network

    packaging/out/conda/recipe.yaml                                       # the recipe, for conda-forge/staged-recipes
    packaging/out/winget/manifests/j/JeanMichelDurand/yamlboard/1.16.0/   # the manifests, for microsoft/winget-pkgs

The recipe's dependencies are those of the checked-out pyproject.toml: check out the release's tag first.
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
import urllib.request
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SDIST = "https://pypi.org/packages/source/y/yamlboard/yamlboard-{version}.tar.gz"
CONDA_NAMES = {"duckdb": "python-duckdb"}  # those that conda-forge calls otherwise

_spec = importlib.util.spec_from_file_location("make_manifests", HERE / "winget" / "make_manifests.py")
winget = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(winget)


def dependencies(path: Path = ROOT / "pyproject.toml") -> list[str]:
    """The runtime dependencies, as pyproject.toml has them (no tomllib on Python 3.10)."""
    text = path.read_text(encoding="utf-8")
    block = re.search(r"^dependencies = \[\n(.*?)^\]", text, re.MULTILINE | re.DOTALL)[1]
    return re.findall(r'^\s*"([^"]+)"', block, re.MULTILINE)


def conda_requirement(requirement: str) -> str:
    """``duckdb>=1.5`` as ``python-duckdb >=1.5``. An extra or a marker has no equal: it stops, to be looked at."""
    m = re.fullmatch(r"([A-Za-z0-9_.-]+?)\s*([<>=!~][^;\[\]]*)?", requirement)
    if not m:
        raise SystemExit(f"{requirement!r}: write by hand what conda-forge needs for it")
    name = m[1].lower()
    return f"{CONDA_NAMES.get(name, name)} {m[2] or ''}".strip()


def recipe(version: str, sha: str) -> str:
    run = "".join(f"    - {conda_requirement(d)}\n" for d in dependencies())
    text = (HERE / "conda" / "recipe.template.yaml").read_text(encoding="utf-8")
    text = text[text.index("# yaml-language-server"):]  # without the note to who reads the template
    return (text.replace("@VERSION@", version).replace("@SHA256@", sha.lower())
            .replace("    - @DEPENDENCIES@\n", run).replace("@SUMMARY@", winget.project()["description"]))


def content(name: str, url: str, files: Path | None) -> bytes:
    """A file of the release: that of ``files``, else downloaded."""
    if files is not None:
        path = files / name
        if not path.is_file():
            raise SystemExit(f"{path} is not there: download the release's files, or leave --files out")
        return path.read_bytes()
    try:
        with urllib.request.urlopen(url, timeout=300) as response:
            return response.read()
    except OSError as e:
        raise SystemExit(f"{url}: {e}") from e


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", required=True, help="the release, without its v: 1.16.0")
    parser.add_argument("--files", type=Path, help="the folder of the release's files; default: download them")
    parser.add_argument("--only", choices=["conda", "winget"], help="one of the two; default: both")
    parser.add_argument("--date", type=date.fromisoformat, default=date.today(), help="the release's date, YYYY-MM-DD, for winget")
    parser.add_argument("--out", type=Path, default=HERE / "out")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.version):
        parser.error(f"--version {args.version}: write it as 1.16.0")
    here = winget.project()["version"]
    if here != args.version:
        raise SystemExit(f"this checkout is {here}: its dependencies and description would go with {args.version}. "
                         f"git checkout v{args.version} first")

    if args.only != "winget":
        name = f"yamlboard-{args.version}.tar.gz"
        sha = winget.sha256(content(name, SDIST.format(version=args.version), args.files)).lower()
        path = args.out / "conda" / "recipe.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(recipe(args.version, sha), encoding="utf-8", newline="\n")
        print(f"{path}\n  {name}  sha256 {sha}")
    if args.only != "conda":
        sha = winget.sha256(content(winget.ASSET, winget.installer_url(args.version), args.files))
        folder = winget.write(args.out / "winget", args.version, winget.manifests(args.version, sha, args.date, winget.project()))
        print(f"{folder}\n  {winget.ASSET}  sha256 {sha.lower()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
