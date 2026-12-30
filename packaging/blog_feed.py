"""The blog's RSS feed, ``blog/feed.xml``: a hook of MkDocs (``hooks`` in mkdocs.yml), standard library and MkDocs' own YAML.

mkdocs-rss-plugin does more, for seven packages more, GitPython among them, and reads dates in Git's history, which the job that
publishes the site does not fetch. Here a post's date, title, description and slug are those of its header.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timezone
from email.utils import format_datetime
from pathlib import Path

import yaml

FEED = "blog/feed.xml"
ATOM = "http://www.w3.org/2005/Atom"


def posts(folder: Path) -> list[dict]:
    """The header of each post that is not a draft, the newest first."""
    found = []
    for path in sorted(folder.glob("*.md")):
        header = yaml.safe_load(re.match(r"---\n(.*?)\n---\n", path.read_text(encoding="utf-8"), re.DOTALL).group(1))
        if missing := [k for k in ("title", "description", "slug", "date") if not header.get(k)]:
            raise ValueError(f"{path}: the feed needs {', '.join(missing)} in its header")
        if not header.get("draft"):
            found.append(header)
    return sorted(found, key=lambda h: moment(h["date"]), reverse=True)


def moment(day: date | datetime) -> datetime:
    """A header's date as an instant: UTC when it names no zone, midnight when it has no time."""
    at = day if isinstance(day, datetime) else datetime.combine(day, time())
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def feed(site_url: str, name: str, about: str, headers: list[dict]) -> bytes:
    ET.register_namespace("atom", ATOM)
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    def add(parent: ET.Element, tag: str, text: str) -> None:
        ET.SubElement(parent, tag).text = text

    add(channel, "title", f"{name} blog")
    add(channel, "link", f"{site_url}blog/")
    add(channel, "description", about)
    add(channel, "language", "en")
    ET.SubElement(channel, f"{{{ATOM}}}link", href=site_url + FEED, rel="self", type="application/rss+xml")
    for header in headers:
        item = ET.SubElement(channel, "item")
        link = f"{site_url}blog/{header['slug']}/"
        add(item, "title", header["title"])
        add(item, "link", link)
        add(item, "guid", link)
        add(item, "pubDate", format_datetime(moment(header["date"])))
        add(item, "description", header["description"])
    ET.indent(rss)
    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def on_post_page(output: str, page, config, **_) -> str:
    """Each page names the feed, for the readers that look for it."""
    link = f'<link rel="alternate" type="application/rss+xml" title="{config.site_name} blog" href="{config.site_url}{FEED}">'
    return output.replace("</head>", f"{link}</head>", 1)


def on_post_build(config, **_) -> None:
    headers = posts(Path(config.docs_dir) / "blog" / "posts")
    (Path(config.site_dir) / FEED).write_bytes(feed(config.site_url, config.site_name, config.site_description, headers))
