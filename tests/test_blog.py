"""The blog's RSS feed (packaging/blog_feed.py), on the posts of docs/blog/posts and on made-up ones."""

import importlib.util
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
URL = "https://example.org/docs/"
spec = importlib.util.spec_from_file_location("blog_feed", ROOT / "packaging" / "blog_feed.py")
blog_feed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(blog_feed)


def items(xml: bytes) -> list[dict[str, str]]:
    channel = ET.fromstring(xml).find("channel")
    return [{child.tag: child.text for child in item} for item in channel.findall("item")]


def test_the_feed_of_our_posts():
    headers = blog_feed.posts(ROOT / "docs" / "blog" / "posts")
    xml = blog_feed.feed(URL, "yamlboard", "About", headers)
    found = items(xml)
    assert len(found) == len(list((ROOT / "docs" / "blog" / "posts").glob("*.md"))) >= 4
    for item in found:
        assert item["link"] == item["guid"] and item["link"].startswith(f"{URL}blog/") and item["link"].endswith("/")
        assert item["title"] and item["description"]
        assert parsedate_to_datetime(item["pubDate"]).tzinfo is not None
    dates = [parsedate_to_datetime(i["pubDate"]) for i in found]
    assert dates == sorted(dates, reverse=True)     # the newest first
    self_link = ET.fromstring(xml).find(f"channel/{{{blog_feed.ATOM}}}link")
    assert self_link.get("href") == f"{URL}blog/feed.xml" and self_link.get("rel") == "self"


def test_no_post_names_a_person():
    for header in blog_feed.posts(ROOT / "docs" / "blog" / "posts"):
        assert header["authors"] == ["yamlboard"]


def test_a_title_is_escaped_and_a_draft_left_out(tmp_path):
    post = "---\ntitle: \"{}\"\ndescription: d\nslug: {}\ndate: 2026-12-30\n{}---\n\ntext\n"
    (tmp_path / "a.md").write_text(post.format("Cost < 5 & <b>fast</b>", "a", ""), encoding="utf-8")
    (tmp_path / "b.md").write_text(post.format("Not yet", "b", "draft: true\n"), encoding="utf-8")
    assert [i["title"] for i in items(blog_feed.feed(URL, "n", "d", blog_feed.posts(tmp_path)))] == ["Cost < 5 & <b>fast</b>"]


def test_a_date_without_a_time_is_midnight_utc():
    assert blog_feed.moment(date(2026, 12, 30)) == datetime(2026, 12, 30, tzinfo=timezone.utc)
    paris = timezone(timedelta(hours=1))
    assert blog_feed.moment(datetime(2026, 12, 30, 9, tzinfo=paris)) == datetime(2026, 12, 30, 8, tzinfo=timezone.utc)


def test_a_post_without_a_slug_stops_the_build(tmp_path):
    (tmp_path / "a.md").write_text("---\ntitle: t\ndescription: d\ndate: 2026-12-30\n---\n\ntext\n", encoding="utf-8")
    with pytest.raises(ValueError, match="slug"):
        blog_feed.posts(tmp_path)
