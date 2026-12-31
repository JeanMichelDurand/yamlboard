"""The docs' pages: each has a title and a description (the search engines' snippet) in valid front matter, and
mkdocs.yml lists every page. (`mkdocs build --strict` checks the links; CI's `docs` job runs it.)"""

import importlib.util
import re
from pathlib import Path

import yaml

from yamlboard import dialects
from yamlboard.names import DIALECT_NAMES

ROOT = Path(__file__).resolve().parents[1]
PAGES = sorted(p for p in (ROOT / "docs").rglob("*.md") if "design" not in p.relative_to(ROOT / "docs").parts)   # mkdocs.yml leaves design/ out
POSTS = [p for p in PAGES if p.parent == ROOT / "docs" / "blog" / "posts"]


def front_matter(page: Path) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", page.read_text(encoding="utf-8"), re.DOTALL)
    assert m, f"{page.relative_to(ROOT)}: no front matter"
    data = yaml.safe_load(m.group(1))   # an unquoted `: ` in a description makes this fail, or build a page of text
    assert isinstance(data, dict), f"{page.relative_to(ROOT)}: front matter is not a mapping"
    return data


def test_every_page_has_a_title_and_a_description():
    for page in PAGES:
        data = front_matter(page)
        where = page.relative_to(ROOT)
        assert isinstance(data.get("title"), str) and data["title"].strip(), f"{where}: no title"
        description = data.get("description")
        assert isinstance(description, str) and 40 <= len(description) <= 300, f"{where}: description of 40-300 characters"


def test_every_page_is_in_the_navigation():
    nav = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    for page in (p for p in PAGES if p not in POSTS):     # the blog lists its posts
        assert page.relative_to(ROOT / "docs").as_posix() in nav, f"{page.relative_to(ROOT)} is not in mkdocs.yml's nav"


def test_the_social_preview_card_lists_every_database():
    spec = importlib.util.spec_from_file_location("social_preview", ROOT / "docs" / "images" / "social_preview.py")
    card = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(card)
    assert len(card.DATABASES) == len(dialects.Dialect.__subclasses__())


# How the README and the docs' home page name each dialect: a new one fails here until both pages have it.
DATABASES = {
    "bigquery": "BigQuery", "clickhousedb": "ClickHouse", "databricks": "Databricks SQL", "duckdb": "DuckDB", "mariadb": "MariaDB",
    "mssql": "SQL Server", "mysql": "MySQL", "oracle": "Oracle", "postgresql": "PostgreSQL", "redshift": "Amazon Redshift",
    "snowflake": "Snowflake", "sqlite": "SQLite", "trino": "Trino",
}


def test_the_readme_and_the_home_page_list_every_database():
    assert set(DATABASES) == set(DIALECT_NAMES)
    lists = []
    for name, start in (("README.md", "**Databases:** "), ("docs/index.md", "- **Your database and your files.** ")):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert start in text, f"{name}: no list of databases ({start!r})"
        lists.append(" ".join(text.split(start, 1)[1].split("[what was tested", 1)[0].split()))
        listed = lists[-1].split(". ", 1)[0]     # the list, not the sentence on what was not run on a real service
        assert not [d for d in DATABASES.values() if d not in listed], f"{name}: {listed}"
    assert lists[0] == lists[1], "the README and docs/index.md do not say the same"


PIN = re.compile(r"ghcr\.io/jeanmicheldurand/yamlboard:v?(\d[\w.]*)|JeanMichelDurand/yamlboard@v(\d[\w.]*)"
                 r"|yamlboard(?:\[[\w,]+\])?==(\d[\w.]*)")


def test_the_pinned_versions_are_the_last_release():
    """What a reader copies installs the last version with a date in CHANGELOG.md: the release's pull request dates that
    section, and updates the pins with it."""
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    released = re.findall(r"^## (\d+\.\d+\.\d+) \(\d{4}-\d{2}-\d{2}\)$", changelog, re.MULTILINE)
    latest = max(released, key=lambda v: tuple(map(int, v.split("."))))
    pages = [p for p in PAGES if p not in POSTS]     # an article says what it was run on, and stays so
    files = [ROOT / "README.md", ROOT / "action.yml", *pages, *(p for p in sorted((ROOT / "examples").rglob("*"))
                                            if p.is_file() and (p.suffix in {".md", ".yml", ".yaml", ".txt", ".toml"} or p.name == "Dockerfile"))]
    pins = [(f"{path.relative_to(ROOT)}:{n}", "".join(m.groups(default="")).rstrip("."))
            for path in files for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) for m in PIN.finditer(line)]
    assert len(pins) >= 5, f"the pins are no longer found: {pins}"
    # A page on what the next version brings may name it, and says from which version it works
    ahead = {f"{path.relative_to(ROOT)}": set(re.findall(r"needs yamlboard (\d+\.\d+) or later", path.read_text(encoding="utf-8"))) for path in files}
    old = [f"{where} ({version})" for where, version in pins if version != latest and not (
        [*map(int, re.findall(r"\d+", version))] > [*map(int, re.findall(r"\d+", latest))] and version.rpartition(".")[0] in ahead[where.rpartition(":")[0]])]
    assert not old, f"pins that are not {latest}: {', '.join(old)}"
