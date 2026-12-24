"""The docs' pages: each has a title and a description (the search engines' snippet) in valid front matter, and
mkdocs.yml lists every page. (`mkdocs build --strict` checks the links; CI's `docs` job runs it.)"""

import importlib.util
import re
from pathlib import Path

import yaml

from yamlboard import dialects

ROOT = Path(__file__).resolve().parents[1]
PAGES = sorted(p for p in (ROOT / "docs").rglob("*.md") if "design" not in p.relative_to(ROOT / "docs").parts)   # mkdocs.yml leaves design/ out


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
    for page in PAGES:
        assert page.relative_to(ROOT / "docs").as_posix() in nav, f"{page.relative_to(ROOT)} is not in mkdocs.yml's nav"


def test_the_social_preview_card_lists_every_database():
    spec = importlib.util.spec_from_file_location("social_preview", ROOT / "docs" / "images" / "social_preview.py")
    card = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(card)
    assert len(card.DATABASES) == len(dialects.Dialect.__subclasses__())
