"""A shared dashboard posted to Slack or Teams: its link, never a figure. ``yamlboard send`` on a real PostgreSQL
(YAMLBOARD_TEST_PG_URL), with the webhooks' transport replaced."""

import json
import urllib.error

import pytest
import yaml

from tests.test_send import (  # noqa: F401 — fixtures
    FILE,
    ISSUER,
    NOW,
    address,
    dashboard,
    folder,
    own_log,
    page,
    person,
    pg,
    smtp,
    to,
    world,
)
from yamlboard import channels, kept_dashboards, send_cmd
from yamlboard.channels import Channels
from yamlboard.cli import main
from yamlboard.dashboard_mail import DashboardPost
from yamlboard.dashboards import load as load_dashboard
from yamlboard.engine import Workspace
from yamlboard.mailings import Every, When
from yamlboard.senders import _common
from yamlboard.store import Person

SLACK, TEAMS = "https://hooks.example.com/slack/T0", "https://hooks.example.com/teams/T1"
CHATS = {"team": {"type": "slack", "webhook": SLACK}, "Shops": {"type": "teams", "webhook": TEAMS}}


@pytest.fixture
def chat(folder):  # noqa: F811
    path = folder / "channels.yml"
    raw = yaml.safe_load(path.read_text())
    raw["channels"] |= CHATS
    path.write_text(yaml.safe_dump(raw | {"dashboards": ["team", "Shops"]}))
    return path


@pytest.fixture
def posts(monkeypatch):
    """What is posted, as (address, JSON); ``down``: the addresses that answer 500."""
    sent, down = [], set()

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def open_(request, timeout):
        if request.full_url in down:
            raise urllib.error.URLError("down")
        sent.append((request.full_url, json.loads(request.data)))
        return Answer()

    monkeypatch.setattr(_common._OPENER, "open", open_)
    sent_and_down = type("Posts", (), {"sent": sent, "down": down})
    return sent_and_down


# --- channels.yml and the message ----------------------------------------------------------------------------------

def test_dashboards_names_slack_and_teams_channels(chat, capsys):
    good = chat.read_text()
    assert channels.load(chat).posts_to() == ("team", "Shops") and channels.load(chat).problems() == []
    chat.write_text(good.replace("- Shops", "- mail\n- nobody"))
    found = channels.load(chat)
    assert found.posts_to() == ("team",) and sum("slack or teams" in p for p in found.problems()) == 2
    assert main(["validate", str(chat.parent)]) == 1
    raw = yaml.safe_load(good)
    del raw["url"]
    chat.write_text(yaml.safe_dump(raw))
    assert channels.load(chat).posts_to() == () and any("`url`" in p for p in channels.load(chat).problems())
    chat.write_text(yaml.safe_dump(raw | {"dashboards": "team"}))
    with pytest.raises(channels.ChannelError, match="list"):
        channels.load(chat)
    assert Channels({}).posts_to() == ()


def test_the_post_in_each_format(posts):
    message = DashboardPost("dashboard", "", "Sales <!channel>", "", (), note="All & more\nShared by ana@example.com",
                            link="https://board.example.com/dashboard?dashboard=Sales")
    c = Channels(CHATS)
    c.deliver("team", message)
    c.deliver("Shops", message)
    (_, slack), (_, teams) = posts.sent
    assert slack["text"].splitlines() == [
        "*Sales &lt;!channel&gt;*", "All &amp; more", "Shared by ana@example.com",
        "<https://board.example.com/dashboard?dashboard=Sales|Open the dashboard>"]
    card = teams["attachments"][0]["content"]
    assert [b["inlines"][0]["text"] for b in card["body"]] == ["Sales <!channel>", "All & more", "Shared by ana@example.com"]
    assert card["actions"] == [{"type": "Action.OpenUrl", "title": "Open the dashboard", "url": message.link}]


def test_a_dashboard_that_only_some_may_see_is_not_for_a_channel(folder):  # noqa: F811
    reports = Workspace.open(folder).reports
    for cells, expected in (([{"report": "pay"}], False), ([{"report": "pay"}, {"report": "sales"}], True),
                            ([{"report": "gone"}], False)):
        assert kept_dashboards.open_to_all(load_dashboard(dashboard(*cells)), reports) is expected


# --- `yamlboard send` ----------------------------------------------------------------------------------------------

@pg
def test_a_link_and_no_figure(world, chat, smtp, posts):  # noqa: F811
    ana = world.sign_in(person("ana", "g-pay", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["channel:team", "channel:Shops", "ana@example.com"], When(Every.WEEK, 10, 2))
    world.now = NOW.replace(hour=10)
    assert world.send() == 0 and to(smtp) == ["ana@example.com"]
    assert [a for a, _ in posts.sent] == [SLACK, TEAMS]
    for _, payload in posts.sent:
        said = json.dumps(payload)
        assert "Week & month" in said or "Week &amp; month" in said
        assert "every Wednesday at 10:00 UTC" in said and "dashboard=Week+%26+month" in said
        assert not any(x in said for x in ("North", "8,010", "regions", "Pay per region"))
    assert world.send() == 0 and len(posts.sent) == 2


@pg
def test_a_channel_that_is_down_is_tried_again_alone(world, chat, smtp, posts):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["channel:team", "channel:Shops", "ana@example.com"], When())
    posts.down.add(SLACK)
    assert world.send() == 3 and [a for a, _ in posts.sent] == [TEAMS] and len(smtp.sent) == 1
    posts.down.clear()
    assert world.send() == 0 and [a for a, _ in posts.sent] == [TEAMS, SLACK] and len(smtp.sent) == 1
    assert world.kept.sent_by(ana) == []


@pg
def test_the_channel_has_its_post_when_the_emails_cannot_leave(world, chat, smtp, posts, monkeypatch):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    world.sign_in(person("ben"))
    broken, real = {"on": True}, send_cmd.panels
    monkeypatch.setattr(send_cmd, "panels", lambda *args: {}["x"] if broken["on"] else real(*args))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com", "channel:team"], When())
    assert world.send() == 1 and [a for a, _ in posts.sent] == [SLACK] and not smtp.sent
    broken["on"], smtp.down = False, True
    assert world.send() == 3 and len(posts.sent) == 1  # once
    smtp.down = False
    chat.write_text(chat.read_text().replace("- example.com", "- example.com\n    max_people: 1", 1))
    world.kept.ask(ana, FILE, "Week", ["channel:Shops", "ben@example.com"], When())
    assert world.send() == 3 and [a for a, _ in posts.sent] == [SLACK, TEAMS]


@pg
def test_what_is_not_posted(world, chat, smtp, posts, capsys):  # noqa: F811
    ana, ben = world.sign_in(person("ana", "g-pay", "g-all")), world.sign_in(person("ben"))
    (world.folder / "dashboards" / "pay.json").write_text(dashboard({"report": "pay"}, name="Pay"))
    e = world.store.save_dashboard(ana, dashboard({"report": "sales"}, name="Own")).entry
    world.kept.ask(ana, "file:pay.json", "Pay", ["channel:team"], When())  # its name is for some only
    world.kept.ask(ana, FILE, "Week", ["channel:ops"], When())  # not a channel the operator lists
    world.kept.ask(ana, e.id, "Own", ["channel:team"], When())  # not shared
    world.kept.ask(ben, FILE, "Week", ["channel:team"], When())  # a reader
    assert world.send() == 3 and posts.sent == []
    said = capsys.readouterr().err
    assert "not for everyone" in said and "does not list it" in said and "share it" in said and "yourself only" in said
    assert world.kept.sent_by(ana) == [] == world.kept.sent_by(ben)


@pg
def test_trying_it_posts_nothing(world, chat, smtp, posts, capsys):  # noqa: F811
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["channel:team"], When())
    assert world.send("--dry-run") == 0 and "would post to team: Week & month" in capsys.readouterr().out
    assert world.send("--send-people-to", "me@test.example.org") == 0
    assert posts.sent == [] and smtp.sent == [] and world.kept.sent_by(ana)


@pg
def test_channels_without_people(world, chat, smtp, posts, page):  # noqa: F811
    """No email from this board: the form offers the channels alone, and to those who may share."""
    raw = yaml.safe_load(chat.read_text())
    del raw["people"]
    chat.write_text(yaml.safe_dump(raw))
    iat = int((NOW - type(NOW)(1970, 1, 1)).total_seconds())
    assert not [b for b in page(person("ben", iat=iat)).button if (b.key or "").startswith("dashboard:mail")]
    at = page(person("ana", "g-all", iat=iat))
    assert "dashboard:mail:to" not in [t.key for t in at.text_area]
    at.button(key="dashboard:mail:ask").click().run()
    assert "Say who" in at.error[0].value
    at.multiselect(key="dashboard:mail:channels").set_value(["Shops"]).run()
    at.button(key="dashboard:mail:ask").click().run()
    assert not at.exception and world.kept.sent_by(Person(ISSUER, "ana"))[0].to == ("channel:Shops",)
    assert world.send() == 0 and [a for a, _ in posts.sent] == [TEAMS]
