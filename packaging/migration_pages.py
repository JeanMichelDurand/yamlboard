"""The docs' pages on moving from another BI tool, ``docs/how-to/migrate*.md``: the text the AI assistants get
(``skills/yamlboard/references``), with a title, links that MkDocs checks, and without the lines that are for an assistant alone.

One text, so that people and assistants are told the same: ``uv run python packaging/migration_pages.py`` after a change to it;
``tests/test_assistant.py`` fails until then. Standard library only."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "yamlboard" / "skills" / "yamlboard" / "references"
OUT = ROOT / "docs" / "how-to"
SITE = "https://jeanmicheldurand.github.io/yamlboard/docs/"

PAGES = {  # the page's title and description, for search engines
    "migrate": (
        "Move from another BI tool to yamlboard",
        ("How to move dashboards from another BI tool to yamlboard: take stock, turn each question into a report, set the rights, compare "
         "the figures, then turn the old tool off.")),
    "migrate-power-bi": (
        "Move from Power BI to yamlboard",
        ("Power BI to yamlboard: what to collect, how relationships, DAX measures, slicers and roles map to SQL and YAML, what does "
         "not carry over, and how to compare the figures.")),
    "migrate-tableau": (
        "Move from Tableau to yamlboard",
        ("Tableau to yamlboard: what to collect, how calculated fields, filters and permissions map to SQL and YAML, what does not "
         "carry over, and how to compare the figures.")),
    "migrate-superset": (
        "Move from Apache Superset to yamlboard",
        ("Superset to yamlboard: read its export, turn datasets, metrics, native filters and row-level security into reports, and "
         "compare the figures despite its row limits.")),
    "migrate-python-app": (
        "Move a Dash or Streamlit app to yamlboard",
        ("An in-house Dash or Streamlit app to yamlboard: which pages are reports, how widgets and pandas steps map to SQL and "
         "YAML, and where pandas and SQL disagree.")),
}
# Where a page of the assistants' instructions is told to people.
ELSEWHERE = {"datasources.md": "../concepts/datasources.md", "report.md": "../concepts/reports.md", "dashboard.md": "../concepts/dashboards.md",
             "report.md#the-sql": "../concepts/reports.md", "report.md#who-sees-it": "../concepts/row-level-security.md"}


def _link(target: str) -> str:
    if target.startswith(SITE):
        path, _, anchor = target.removeprefix(SITE).partition("#")
        page = path.strip("/") + ".md"
        page = page.removeprefix("how-to/") if page.startswith("how-to/") else f"../{page}"
        return page + (f"#{anchor}" if anchor else "")
    if target.startswith(("http", "#")) or target.partition("#")[0].removesuffix(".md") in PAGES:
        return target
    return ELSEWHERE[target]  # a new one needs its place there


def render(name: str) -> str:
    title, description = PAGES[name]
    text = (SOURCE / f"{name}.md").read_text(encoding="utf-8")
    text = re.sub(r"<!-- assistant -->\n.*?<!-- /assistant -->\n", "", text, flags=re.DOTALL)
    text = re.sub(r"\]\(([^)\s]+)\)", lambda m: f"]({_link(m[1])})", text)
    heading, _, body = text.partition("\n")
    return (f'---\ntitle: "{title}"\ndescription: "{description}"\n---\n\n'
            f"<!-- Written by packaging/migration_pages.py from src/yamlboard/skills/yamlboard/references/{name}.md: edit that file. -->\n\n"
            f"{heading}\n\n*An [AI assistant](ai-assistants.md) can do this work with you: `yamlboard assistant` gives it this same text.*\n{body}")


def main() -> int:
    for name in PAGES:
        (OUT / f"{name}.md").write_text(render(name), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
