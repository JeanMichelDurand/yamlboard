"""Dashboards sent by email: when they are due, whose rights they are computed with, and ``yamlboard send`` on a real
PostgreSQL (YAMLBOARD_TEST_PG_URL) with a fake SMTP server."""

import json
import logging
import os
import smtplib
import uuid
from datetime import datetime, timedelta
from itertools import pairwise

import duckdb
import pytest
import yaml
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from yamlboard import (
    access,
    board,
    channels,
    dashboard_figures,
    dashboard_mail,
    i18n,
    logs,
    mailings,
    send_cmd,
    theme,
    times,
)
from yamlboard.channels import Channels
from yamlboard.cli import main
from yamlboard.dashboard_figures import Panel, Reads, panels, seen_by
from yamlboard.dashboard_mail import DashboardMail
from yamlboard.dashboards import load as load_dashboard
from yamlboard.engine import Workspace
from yamlboard.mailings import Every, Known, When
from yamlboard.store import Person, Profile, Refused

NOW = datetime(2026, 12, 30, 9, 30)  # a Wednesday
ISSUER = "https://login.example.com"

ACCESS = {
    "providers": ["google"], "allow": {"domains": ["example.com"]},
    "rights": {"pay": {"groups": ["g-pay"]}},
    "profiles": {"editor": {"emails": ["ana@example.com"]}},
    "reader": {"regions": [{"values": ["North"], "emails": ["ben@example.com"]},
                           {"values": ["North", "South"], "groups": ["g-all"]}]}}


def person(name: str, *groups: str, **more) -> dict:
    """An ID token's claims."""
    return {"iss": ISSUER, "sub": name, "email": f"{name}@example.com", "email_verified": True, "name": name.title(),
            "groups": list(groups), **more}


# --- when -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("when, expected", [
    (When(), None),
    (When(Every.DAY, 9), "2026-12-31 09:00"), (When(Every.DAY, 10), "2026-12-30 10:00"),
    (When(Every.WEEKDAY, 7), "2026-12-31 07:00"),
    (When(Every.WEEK, 9, 2), "2027-01-06 09:00"), (When(Every.WEEK, 10, 2), "2026-12-30 10:00"),
    (When(Every.WEEK, 0, 0), "2027-01-04 00:00"),
    (When(Every.MONTH, 6, 1), "2027-01-01 06:00"), (When(Every.MONTH, 6, 28), "2027-01-28 06:00")])
def test_the_next_time(when, expected):
    found = when.next(NOW)
    assert (found and f"{found:%Y-%m-%d %H:%M}") == expected


def test_no_sending_at_the_weekend():
    assert When(Every.WEEKDAY, 7).next(datetime(2027, 1, 1, 8)) == datetime(2027, 1, 4, 7)  # a Friday


PARIS = "Europe/Paris"


@pytest.mark.parametrize("when, after, expected", [
    (When(Every.DAY, 7, zone=PARIS), "2026-12-30 05:59", "2026-12-30 06:00"),  # 7 in Paris, in winter
    (When(Every.DAY, 7, zone=PARIS), "2026-07-01 05:00", "2026-07-02 05:00"),  # and in summer
    (When(Every.DAY, 2, zone=PARIS), "2026-03-28 12:00", "2026-03-29 01:00"),  # 02:00 is skipped: as the clock jumps, 03:00
    (When(Every.DAY, 2, zone=PARIS), "2026-03-29 01:00", "2026-03-30 00:00"),
    (When(Every.DAY, 2, zone=PARIS), "2026-10-24 12:00", "2026-10-25 00:00"),  # 02:00 comes twice: the first
    (When(Every.DAY, 2, zone=PARIS), "2026-10-25 00:00", "2026-10-26 01:00"),  # and not the second
    (When(Every.DAY, 0, zone="America/Sao_Paulo"), "2018-11-03 12:00", "2018-11-04 03:00"),  # a midnight that does not exist
    (When(Every.WEEK, 23, 0, zone="America/New_York"), "2026-12-28 12:00", "2026-12-29 04:00"),  # a Monday there, a Tuesday in UTC
    (When(Every.WEEKDAY, 22, zone="America/New_York"), "2026-12-26 03:30", "2026-12-29 03:00"),  # after a Friday evening
    (When(Every.MONTH, 1, 1, zone="Asia/Tokyo"), "2026-12-15 00:00", "2026-12-31 16:00"),
    (When(Every.DAY, 7, zone="Asia/Kolkata"), "2026-12-30 00:00", "2026-12-30 01:30")])
def test_the_next_time_on_the_clock_of_a_zone(when, after, expected):
    assert when.next(datetime.fromisoformat(after)) == datetime.fromisoformat(expected)


@pytest.mark.parametrize("zone", [None, PARIS, "America/New_York", "Australia/Lord_Howe", "Asia/Beirut", "America/Havana"])
@pytest.mark.parametrize("hour", range(4))
def test_once_a_day_all_year(zone, hour):
    when, at, days = When(Every.DAY, hour, zone=zone), datetime(2026, 1, 1), []
    while at < datetime(2027, 1, 1):
        at = when.next(at)
        days.append(times.wall(at, zone).date())
    assert all((b - a).days == 1 for a, b in pairwise(days))


def test_the_words_of_a_time():
    assert When(Every.DAY, 7).text() == "every day at 07:00 UTC"
    assert When(Every.WEEK, 7, 2, "America/New_York").text() == "every Wednesday at 07:00 New York"


@pytest.mark.parametrize("every, hour, day", [(Every.DAY, 24, 0), (Every.WEEK, 1, 7), (Every.MONTH, 1, 29),
                                              (Every.MONTH, 1, 0), (Every.DAY, 1, 3)])
def test_a_time_that_does_not_exist(every, hour, day):
    with pytest.raises(Refused):
        When(every, hour, day)


# --- whose rights ------------------------------------------------------------------------------------------------

def known(claims, at=NOW, rules=None):
    rules = rules or access.Access.model_validate(ACCESS)
    who = mailings.load_reader(mailings.dump_reader(rules.reader(claims)))  # through what the storage keeps
    return Known(Person(claims["iss"], claims["sub"], who.email, claims.get("name", "")), who, at)


def test_the_rights_are_the_board_s():
    rules = access.Access.model_validate(ACCESS)
    ana = mailings.rights(rules, known(person("ana", "g-pay", "g-all")), NOW)
    assert (ana.held, ana.values, ana.person.profile) == (
        {"pay"}, {"email": ("ana@example.com",), "regions": ("North", "South")}, Profile.EDITOR)
    ben = mailings.rights(rules, known(person("ben")), NOW)
    assert (ben.held, ben.values["regions"], ben.person.profile) == (frozenset(), ("North",), Profile.READER)


def test_rights_that_cannot_be_known():
    rules = access.Access.model_validate(ACCESS)
    assert "not signed in" in mailings.rights(rules, None, NOW)
    old = NOW - timedelta(days=mailings.SIGN_IN_DAYS)
    assert not isinstance(mailings.rights(rules, known(person("ben"), old), NOW), str)
    assert "30 days" in mailings.rights(rules, known(person("ben"), old - timedelta(seconds=1)), NOW)
    week = NOW - timedelta(days=7, seconds=1)
    assert "7 days" in mailings.rights(rules, known(person("ben"), week), NOW, 7)
    out = person("eve") | {"email": "eve@elsewhere.com"}
    assert "may not open the board" in mailings.rights(rules, known(out), NOW)


def test_a_tenant_no_longer_listed():
    claims = {"iss": ISSUER, "sub": "x", "tid": "T-1", "preferred_username": "x@example.com"}
    then = access.Access.model_validate(ACCESS | {"tenants": ["t-1"]})
    kept = known(claims, rules=then)
    assert kept.reader.email == "x@example.com" and not isinstance(mailings.rights(then, kept, NOW), str)
    for tenants in (["t-2"], []):
        assert "may not open" in mailings.rights(access.Access.model_validate(ACCESS | {"tenants": tenants}), kept, NOW)


def test_who_may_send_to_others():
    ana, ben = (Person(ISSUER, n, f"{n}@example.com", n, p) for n, p in (("ana", Profile.EDITOR), ("ben", Profile.READER)))
    assert mailings.may_send(ben, ["Ben@example.com"], False) is None
    assert "yourself only" in mailings.may_send(ben, ["ana@example.com"], True)
    assert "share it" in mailings.may_send(ana, ["ben@example.com"], False)
    assert mailings.may_send(ana, ["ben@example.com", "ana@example.com"], True) is None


@pytest.mark.parametrize("iat", [None, True, "1", float("nan"), 1e30])
def test_a_token_without_a_date_gives_no_rights(iat):
    assert mailings.signed_in_at({"iat": iat}) is None
    assert mailings.signed_in_at({"iat": 1798624297}) == datetime(2026, 12, 30, 9, 51, 37)


# --- the figures -------------------------------------------------------------------------------------------------

@pytest.fixture
def folder(tmp_path):
    out = tmp_path / "reports"
    (out / "dashboards").mkdir(parents=True)
    db = tmp_path / "shop.duckdb"
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE TABLE sale AS SELECT ['North', 'South'][1 + i % 2] AS region, 'Shop ' || lpad((i % 30)::text, 2, '0') "
                    "AS shop, DATE '2026-01-01' + (i % 90)::int AS day, i::double AS amount FROM range(180) t(i)")
    (out / "datasources.yml").write_text(f"default: duckdb:///{db}\n")
    (out / "access.yml").write_text(yaml.safe_dump(ACCESS))
    (out / "channels.yml").write_text(yaml.safe_dump({
        "url": "https://board.example.com/", "people": "mail", "operations": "ops", "channels": {
            "mail": {"type": "email", "host": "smtp.example.com", "sender": "board@example.com", "security": "none",
                     "domains": ["example.com"]},
            "ops": {"type": "email", "host": "smtp.example.com", "sender": "board@example.com", "security": "none",
                    "to": ["ops@example.com"]}}}))
    fields = [{"name": "region", "groupable": True, "filterable": True}, {"name": "shop", "groupable": True},
              {"name": "day", "type": "date", "groupable": True, "filterable": True, "grains": ["month", "day"]},
              {"name": "amount", "type": "number", "measures": ["sum", "avg"]}]
    view = {"rows": ["region"], "measures": [{"field": "amount", "aggregation": "sum"}]}
    for id, more in {"sales": {}, "mine": {"sql": "SELECT * FROM sale WHERE region IN (:reader_regions)"},
                     "pay": {"rights": ["pay"], "title": "Payroll"}}.items():
        (out / f"{id}.yml").write_text(yaml.safe_dump({
            "id": id, "title": id.title(), "sql": "SELECT * FROM sale", "result_columns": fields, "view": view} | more))
    (out / "dashboards" / "week.json").write_text(dashboard(
        {"report": "mine", "title": "My <regions>"}, {"report": "pay", "title": "Pay per region"}))
    return out


def dashboard(*cells, name="Week & month", **more) -> str:
    return json.dumps({"yamlboard_dashboard": 1, "name": name, "cells": list(cells), **more})


def shown(folder, *cells, regions=("North",), hidden=(), **more) -> list[Panel]:
    ws = Workspace.open(folder)
    d = seen_by(load_dashboard(dashboard(*cells, **more)), ws, hidden)
    return panels(d, ws, {"regions": regions, "email": ()}, Reads())


def test_a_chart_says_which_filter_it_cannot_take(folder):
    path = folder / "sales.yml"
    path.write_text(path.read_text().replace("filterable: true", "filterable: false").replace("id: sales", "id: whole"))
    here, whole = shown(folder, {"report": "mine"}, {"report": "whole"}, variables=[{"field": "region", "values": ["North"]}])
    assert "not applied" not in here.about and "Dashboard filter not applied: region" in whole.about


def test_a_chart_says_that_it_cannot_take_the_period(folder):
    [p] = shown(folder, {"report": "mine"}, settings={"period": "last_hour"})
    assert "Period not applied: Last hour" in p.about
    [p] = shown(folder, {"report": "mine"}, settings={"period": "last_month"})
    assert "not applied" not in p.about


def test_a_chart_as_a_table_with_the_reader_s_rows(folder):
    [p] = shown(folder, {"report": "mine"})
    assert (p.title, p.header, p.rows) == ("Mine", ("region", "Sum of amount"), (("North", "8,010"),))
    assert p.about.startswith("Sum of amount by region") and "as of" in p.about
    [p] = shown(folder, {"report": "mine"}, regions=())
    assert p.note == "No data." and not p.rows


def test_two_people_do_not_share_rows(folder):
    ws, read = Workspace.open(folder), Reads()
    d = load_dashboard(dashboard({"report": "mine"}, {"report": "sales"}))
    rows = [[p.rows for p in panels(d, ws, {"regions": r, "email": ()}, read)] for r in (("North",), ("South",))]
    assert rows[0][0] == (("North", "8,010"),) and rows[1][0] == (("South", "8,100"),)
    assert rows[0][1] == rows[1][1] and len([k for k in read.kept if k[1] == "run"]) == 3  # the common one, once


def test_the_reports_someone_may_not_see_are_not_named(folder):
    found = shown(folder, {"report": "pay", "title": "Pay per region"}, {"report": "sales"}, hidden={"pay"})
    assert [p.title for p in found] == ["Sales"]


def test_a_split_goes_across_and_long_lists_are_cut(folder):
    split = {"report": "sales", "view": {"row": "day", "column": "region", "grains": {"day": "month"}}}
    [p] = shown(folder, split)
    assert p.header[1:] == ("North", "South") and [r[0] for r in p.rows] == ["2026-01", "2026-02", "2026-03"]
    [p] = shown(folder, {"report": "sales", "view": {"row": "shop"}})
    assert len(p.rows) == 20 and p.note == "The highest 20 of 30." and p.rows[0][0] == "Shop 29"
    [p] = shown(folder, split, settings={"grain": "day"})
    assert len(p.rows) == 20 and p.note == "The last 20 of 90." and p.rows[-1][0] == "2026-03-31"


def test_the_partial_periods_left_out_are_said(folder, monkeypatch):
    report = yaml.safe_load((folder / "sales.yml").read_text())
    by_month = {"report": "sales", "view": {"row": "day", "grains": {"day": "month"}}, "settings": {"hide_partial": True}}
    assert "partial" not in shown(folder, by_month)[0].note
    (folder / "sales.yml").write_text(yaml.safe_dump(report | {"sql": "SELECT * FROM sale WHERE day >= '2026-01-10'"}))
    [p] = shown(folder, by_month)
    assert [r[0] for r in p.rows] == ["2026-02", "2026-03"] and p.note == "1 partial hidden."
    with i18n.spoken("fr"):
        assert shown(folder, by_month)[0].note == "1 incomplète(s) masquée(s)."
    (folder / "sales.yml").write_text(yaml.safe_dump(report | {"sql": "SELECT * FROM sale WHERE day < '2026-01-20'"}))
    monkeypatch.setenv(times.TODAY_VAR, "2026-01-20")
    [p] = shown(folder, by_month)
    assert p.note == "No data. 1 partial hidden." and not p.rows


def test_cards_and_what_has_no_table(folder):
    [p] = shown(folder, {"report": "sales", "settings": {"chart": "kpi"}})
    assert p.header[:2] == ("", "Value") and p.rows[0][:2] == ("Sum of amount", "16,110")
    report = yaml.safe_load((folder / "sales.yml").read_text())
    twice = [f | {"label": "Same"} for f in report["result_columns"] if f["name"] == "amount"]
    (folder / "sales.yml").write_text(yaml.safe_dump(report | {
        "sql": "SELECT *, amount * 2 AS double FROM (" + report["sql"].rstrip("; \n") + ")",
        "result_columns": [f for f in report["result_columns"] if f["name"] != "amount"] + twice + [f | {"name": "double"} for f in twice],
        "view": {"chart": "kpi", "measures": [{"field": n, "aggregation": "sum"} for n in ("amount", "double")]}}))
    [p] = shown(folder, {"report": "sales"})
    assert [r[0] for r in p.rows] == ["Sum of Same (amount)", "Sum of Same (double)"]
    (folder / "sales.yml").write_text(yaml.safe_dump(report))
    [a, b] = shown(folder, {"report": "gone"}, {"report": "sales"})
    assert (a.note, a.failed, b.failed) == ("This chart cannot be shown.", True, False)


def test_a_database_s_error_is_not_in_the_message(folder):
    report = yaml.safe_load((folder / "sales.yml").read_text())
    (folder / "sales.yml").write_text(yaml.safe_dump(report | {"sql": "SELECT error('secret of ' || region) AS region, shop, "
                                                                      "day, amount FROM sale"}))
    [p] = shown(folder, {"report": "sales"})
    assert p.failed and p.note == "This chart could not be read from its database."


def test_the_message_escapes_everything():
    evil = '<img src=x onerror=1> & "q"'
    m = DashboardMail("dashboard", "", evil, "", (), to="ben@example.com", link='https://b.example.com/?a="1"&b=2',
                      description=evil, why=evil, panels=(Panel(evil, evil, (evil, evil), ((evil, evil),), evil),))
    assert "<img" not in m.html() and m.html().count("&lt;img") == 11 and 'href="https://b.example.com/?a=&quot;1&quot;&amp;b=2"' in m.html()
    assert evil in m.text() and m.subject() == evil


def test_a_name_with_line_breaks_adds_no_header(smtp):
    evil = "Week\r\nBcc: spy@elsewhere.com\r\n\r\n<script>x</script>"
    c = Channels({"mail": {"type": "email", "host": "h", "sender": "b@example.com", "security": "none", "domains": ["example.com"]}})
    c.deliver("mail", DashboardMail("dashboard", "", evil, "", (), to="ben@example.com", description=evil, why=evil))
    [mail] = smtp.sent
    assert mail["Subject"] == "Week Bcc: spy@elsewhere.com <script>x</script>" and mail["Bcc"] is None
    assert set(mail.keys()) == {"Subject", "From", "To", "Auto-Submitted", "MIME-Version", "Content-Type"}
    assert "<script" not in mail.get_body(("html",)).get_content()


def _brand(tmp_path, logo: str, **more) -> theme.Look:
    from PIL import Image

    Image.new("RGB", (64, 32), "#0b6b63").save(tmp_path / "logo.png")
    (tmp_path / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0h9"/></svg>')
    (tmp_path / "theme.yml").write_text(yaml.safe_dump({"title": "North & co", "logo": logo, "footer": "<Internal>"} | more))
    return send_cmd._look(tmp_path)


def _mail(look) -> DashboardMail:
    return DashboardMail("dashboard", "", "Week", "", (), to="ben@example.com", link="https://b.example.com/", look=look,
                         panels=(Panel("Sales", "", ("Shop", "Sum"), (("A", "1"),), ""),))


def test_an_email_has_the_boards_logo_and_colours(tmp_path, smtp, monkeypatch):
    monkeypatch.delenv(theme.VAR, raising=False)
    look = _brand(tmp_path, "logo.png", light={"primary": "#0b6b63", "text": "#102030", "panels": "#f0f5f4", "borders": "#334455"})
    c = Channels({"mail": {"type": "email", "host": "h", "sender": "b@example.com", "security": "none", "domains": ["example.com"]}})
    c.deliver("mail", _mail(look))
    [mail] = smtp.sent
    assert mail.get_content_type() == "multipart/alternative" and mail.get_body(("plain",)).get_content().startswith("Week")
    assert mail.get_body(("plain",)).get_content().rstrip().endswith("<Internal>")
    html = mail.get_body(("html",)).get_content()
    for part in ('src="cid:logo@yamlboard" alt="North &amp; co"', "background:#0b6b63;color:#ffffff", "color:#102030", "background:#f0f5f4",
                 "solid #334455", "&lt;Internal&gt;"):
        assert part in html, part
    assert "http" not in html.replace("https://b.example.com/", "")  # nothing is loaded from elsewhere
    [logo] = [p for p in mail.walk() if p.get_content_maintype() == "image"]
    assert (logo["Content-ID"], logo.get_content_type(), logo.get_content_disposition()) == ("<logo@yamlboard>", "image/png", "inline")
    assert logo.get_content() == (tmp_path / "logo.png").read_bytes()


def test_a_logo_mail_programs_do_not_show_is_the_boards_title(tmp_path, monkeypatch):
    monkeypatch.delenv(theme.VAR, raising=False)
    mail = _mail(_brand(tmp_path, "logo.svg"))
    assert not mail.images() and "<img" not in mail.html() and ">North &amp; co</p>" in mail.html()
    monkeypatch.setattr(dashboard_mail, "LOGO_BYTES", 10)
    assert not _mail(_brand(tmp_path, "logo.png")).images()


def test_a_dark_theme_colours_the_block_the_text_is_in(tmp_path, monkeypatch):
    monkeypatch.delenv(theme.VAR, raising=False)
    look = _brand(tmp_path, "logo.png", dark={"primary": "#5eead4"})
    assert f'<div style="padding:16px;background:{look.background};color:{look.text}">' in _mail(look).html() and look.mode == "dark"


def test_without_a_theme_or_with_a_broken_one_an_email_is_yamlboards(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(theme.VAR, raising=False)
    assert send_cmd._look(tmp_path) is None and not capsys.readouterr().err
    assert "cid:" not in _mail(None).html() and "#174d98" in _mail(None).html()
    assert _brand(tmp_path, "gone.png") is None and "the emails have yamlboard's colours" in capsys.readouterr().err
    (tmp_path / "other.yml").write_text("title: Other\n")
    monkeypatch.setenv(theme.VAR, str(tmp_path / "other.yml"))  # as `yamlboard run` does
    assert send_cmd._look(tmp_path).title == "Other"


# --- channels.yml ------------------------------------------------------------------------------------------------

def test_people_names_a_channel_with_domains(folder, capsys, own_log):
    assert channels.load(folder / "channels.yml").sends_dashboards().domains == ["example.com"]
    assert Channels({}).sends_dashboards() is None
    text_ = (folder / "channels.yml").read_text()
    for wrong in ("ops", "nobody"):
        (folder / "channels.yml").write_text(text_.replace("people: mail", f"people: {wrong}"))
        assert any("people:" in p for p in channels.load(folder / "channels.yml").problems())
        assert main(["validate", str(folder)]) == 1
        assert main(["send", str(folder), "--store", "postgresql://nowhere/x", "--log-dir", "-"]) == 1
        assert "people:" in capsys.readouterr().err


def test_a_wrong_board_yml_sends_nothing(folder, capsys, own_log):
    """Its week could start on another day: no email with other totals than the page's."""
    (folder / "board.yml").write_text("first_day: friday")
    assert main(["send", str(folder), "--store", "postgresql://nowhere/x", "--log-dir", "-"]) == 1
    said = capsys.readouterr().err
    assert "board.yml" in said and "first_day" in said and "nowhere" not in said  # before the storage is asked anything


def test_an_empty_option_sends_nothing(folder, capsys, own_log):
    assert main(["send", str(folder), "--send-people-to", ""]) == 1
    assert "is empty" in capsys.readouterr().err


# --- `yamlboard send` ---------------------------------------------------------------------------------------------

class SMTP:
    sent: list
    down = False
    refuse: set
    reject: dict  # by subject, the error

    def __init__(self, *args, **kw):
        if type(self).down:
            raise ConnectionRefusedError("no server")

    def quit(self):
        pass

    close = quit

    def send_message(self, mail, to_addrs):
        if refused := set(to_addrs) & type(self).refuse:
            raise smtplib.SMTPRecipientsRefused(dict.fromkeys(refused, (550, b"no")))
        if error := type(self).reject.get(mail["Subject"]):
            raise error
        type(self).sent.append(mail)
        return {}


@pytest.fixture
def smtp(monkeypatch):
    fake = type("Fake", (SMTP,), {"sent": [], "refuse": set(), "reject": {}, "down": False})
    monkeypatch.setattr(smtplib, "SMTP", fake)
    return fake


@pytest.fixture
def address(monkeypatch):
    server, name = os.environ["YAMLBOARD_TEST_PG_URL"], f"yb_send_{uuid.uuid4().hex}"
    engine = create_engine(server)
    with engine.begin() as c:
        c.execute(text(f"CREATE SCHEMA {name}"))
    url = make_url(server).update_query_dict({"options": f"-csearch_path={name}"}).render_as_string(hide_password=False)
    monkeypatch.setenv("YAMLBOARD_STORE", url)
    yield url
    with engine.begin() as c:
        c.execute(text(f"DROP SCHEMA {name} CASCADE"))
    engine.dispose()


class World:
    """The board's side: people sign in, ask, and the clock moves."""

    def __init__(self, folder, url, monkeypatch):
        from yamlboard import mailings_pg, store_pg

        self.folder, self.now = folder, NOW
        self.store = store_pg.PostgresStore(url)
        self.kept = mailings_pg.PostgresMailings(self.store)
        monkeypatch.setattr(mailings, "clock", lambda: self.now)
        self.rules = access.load(folder)

    def sign_in(self, claims) -> Person:
        who = self.rules.reader(claims)
        p = Person(claims["iss"], claims["sub"], who.email, claims["name"], self.rules.profile_of(who))
        self.open(p, who, self.now)
        return p

    def open(self, p, who, at) -> None:
        """Open the board in a browser that signed in at ``at``."""
        self.store.visit(p, at)
        self.kept.signed_in(p, who, at)

    def send(self, *options) -> int:
        return main(["send", str(self.folder), "--log-dir", str(self.folder.parent / "logs"), *options])


@pytest.fixture
def world(folder, address, monkeypatch, smtp, own_log):
    w = World(folder, address, monkeypatch)
    yield w
    w.store.close()


def with_french(folder):
    path = folder / "mine.yml"
    path.write_text(yaml.safe_dump(yaml.safe_load(path.read_text()) | {"translations": {"fr": {
        "title": "Les miennes", "fields": {"region": {"label": "Région"}, "amount": {"label": "Montant"}}}}}))


def body(mail) -> str:
    return mail.get_body(("plain",)).get_content()


def to(smtp) -> list[str]:
    return [m["To"] for m in smtp.sent]


pg = pytest.mark.db("postgres")
FILE = "file:week.json"


@pg
@pytest.mark.parametrize("lang, label", [("fr", "Région"), ("en", "region")])
def test_an_email_has_the_reports_texts_in_its_language(world, smtp, monkeypatch, lang, label):
    with_french(world.folder)
    monkeypatch.setenv(i18n.VAR, lang)
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When())
    assert world.send() == 0
    assert label in body(smtp.sent[0]) and ("Montant" in body(smtp.sent[0])) is (lang == "fr")


@pg
def test_yamlboard_send_takes_the_theme_of_the_folder(world, smtp, monkeypatch):
    monkeypatch.delenv(theme.VAR, raising=False)
    (world.folder / "theme.yml").write_text('title: Northwind\nlight: {primary: "#0b6b63"}\n')
    world.kept.ask(world.sign_in(person("ana", "g-pay", "g-all")), FILE, "Week", ["ana@example.com"], When())
    assert world.send() == 0
    html = smtp.sent[0].get_body(("html",)).get_content()
    assert ">Northwind</p>" in html and "background:#0b6b63" in html


@pg
def test_each_person_receives_their_own_rows(world, smtp, capsys):
    ana, _ = world.sign_in(person("ana", "g-pay", "g-all")), world.sign_in(person("ben"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com", "Ben@Example.com"], When())
    assert world.send() == 0
    first, second = smtp.sent
    assert to(smtp) == ["ana@example.com", "ben@example.com"] and first["Subject"] == "Week & month"
    assert "South" in body(first) and "Pay per region" in body(first)
    assert "North" in body(second) and "South" not in body(second) and "Pay" not in body(second)
    html = second.get_body(("html",)).get_content()
    assert "My &lt;regions&gt;" in html and "South" not in html and "Pay" not in html
    assert "https://board.example.com/dashboard?dashboard=Week+%26+month" in body(second)
    assert "ana@example.com asked" in body(second) and "stop these" not in body(second)
    assert world.send() == 0 and len(smtp.sent) == 2 and world.kept.sent_by(ana) == []  # once is once


@pg
def test_an_address_that_passed_does_not_go_back_to_its_first_account(world, smtp, capsys):
    """Ben's address is a newcomer's, who then deletes what is kept of them: Ben's rows are still not for that address."""
    ana, _ = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben", "g-pay", "g-all"))
    world.now += timedelta(minutes=1)
    new = world.sign_in(person("ben2") | {"email": "ben@example.com"})
    world.store.forget(new)
    world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com"], When())
    assert world.send() == 3 and to(smtp) == ["ana@example.com", "ops@example.com"]
    world.now += timedelta(minutes=1)
    world.sign_in(person("ana2") | {"email": "ana@example.com"})
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When())
    assert world.send() == 3 and "ana@example.com" not in to(smtp)[2:] and "another account signed in" in capsys.readouterr().err


@pg
def test_an_address_that_passes_during_the_run_gets_nothing(world, smtp, monkeypatch, capsys):
    ana, _ = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben", "g-pay", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com"], When())
    turn = send_cmd.Run.turn

    def late(run, todo):
        world.now += timedelta(minutes=1)
        world.sign_in(person("ben2") | {"email": "ben@example.com"})
        return turn(run, todo)

    monkeypatch.setattr(send_cmd.Run, "turn", late)
    assert world.send() == 3 and "ben@example.com" not in to(smtp)
    assert "stopped being theirs" in capsys.readouterr().err


@pg
def test_a_weekly_one_goes_each_week(world, smtp):
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When(Every.WEEK, 7, 0))
    assert world.send() == 0 and not smtp.sent
    world.now = datetime(2027, 1, 4, 7, 5)
    assert world.send() == 0 and world.send() == 0 and len(smtp.sent) == 1
    world.now = datetime(2027, 1, 13, 7, 5)  # the cron was down: once, not once a week missed
    assert world.send() == 0 and world.send() == 0 and len(smtp.sent) == 2
    assert world.kept.sent_by(ana)[0].due == datetime(2027, 1, 18, 7)


@pg
@pytest.mark.parametrize("day, sent", [("2026-03-28", ["2026-03-28 01:00", "2026-03-29 01:00", "2026-03-30 00:00"]),
                                       ("2026-10-24", ["2026-10-24 00:00", "2026-10-25 00:00", "2026-10-26 01:00"])])
def test_one_message_a_day_when_the_clocks_change(world, smtp, day, sent):
    """02:00 in Paris, with a run each half hour: skipped in March, there twice in October."""
    world.now = datetime.fromisoformat(day) - timedelta(hours=1)
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When(Every.DAY, 2, zone=PARIS))
    found = []
    while world.now < datetime.fromisoformat(day) + timedelta(days=2, hours=12):
        before = len(smtp.sent)
        assert world.send() == 0
        found += [f"{world.now:%Y-%m-%d %H:%M}"] * (len(smtp.sent) - before)
        world.now += timedelta(minutes=30)
    assert found == sent and "every day at 02:00 Paris" in body(smtp.sent[0])


@pg
def test_a_board_that_takes_a_time_zone_moves_no_message(world, smtp):
    """Asked for before, in UTC, by a yamlboard that knew no zone: it leaves at the same time, and says which."""
    world.now = datetime(2026, 6, 1, 6, 30)
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When(Every.DAY, 7))
    world.store.downgrade(3)  # the tables of 1.13, and its row
    world.store.upgrade()
    with world.store._work() as conn:
        assert conn.execute(text("SELECT zone FROM yamlboard_mailings")).scalar() is None
    (world.folder / "board.yml").write_text(f"time_zone: {PARIS}\n")
    assert world.send() == 0 and not smtp.sent
    world.now = datetime(2026, 6, 1, 7, 1)
    assert world.send() == 0 and len(smtp.sent) == 1 and "every day at 07:00 UTC" in body(smtp.sent[0])
    assert world.kept.sent_by(ana)[0].due == datetime(2026, 6, 2, 7)


@pg
def test_who_cannot_be_computed_for_is_not_written_to(world, smtp, capsys):
    world.now = NOW - timedelta(days=31)
    world.sign_in(person("old"))
    world.now = NOW
    ana, _ = world.sign_in(person("ana", "g-all")), world.sign_in(person("cleo"))  # no region: it is not refused
    (world.folder / "dashboards" / "pay.json").write_text(dashboard({"report": "pay"}))
    world.kept.ask(ana, FILE, "Week", ["old@example.com", "never@example.com", "ana@example.com", "x@elsewhere.com"], When())
    assert world.send() == 3
    assert to(smtp) == ["ana@example.com", "ops@example.com"]
    said = capsys.readouterr().err
    assert "old@example.com: has not signed in for 30 days" in said and "never@example.com: has not signed in" in said
    assert "x@elsewhere.com: its domain" in said
    assert "3 people" in body(smtp.sent[1]) and "old@" not in body(smtp.sent[1])


@pg
def test_a_dashboard_that_shows_them_nothing_is_not_sent(world, smtp, capsys):
    ana, _ = world.sign_in(person("ana", "g-pay")), world.sign_in(person("ben"))
    (world.folder / "dashboards" / "pay.json").write_text(dashboard({"report": "pay"}, name="Pay"))
    world.kept.ask(ana, "file:pay.json", "Pay", ["ana@example.com", "ben@example.com"], When())
    assert world.send() == 3 and to(smtp) == ["ana@example.com", "ops@example.com"]
    assert "ben@example.com: it shows them nothing" in capsys.readouterr().err


@pg
def test_rights_are_read_again_at_each_run(world, smtp):
    ana, _ = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    world.kept.ask(ana, FILE, "Week", ["ben@example.com"], When(Every.DAY, 10))
    world.now = NOW + timedelta(hours=1)
    assert world.send() == 0 and "North" in body(smtp.sent[0])
    rules = yaml.safe_load((world.folder / "access.yml").read_text())
    rules["reader"]["regions"][0]["values"] = ["South"]
    (world.folder / "access.yml").write_text(yaml.safe_dump(rules))
    world.now += timedelta(days=1)
    assert world.send() == 0 and "South" in body(smtp.sent[1]) and "North" not in body(smtp.sent[1])
    del rules["profiles"]  # Ana is an editor no more, and writes to nobody else
    (world.folder / "access.yml").write_text(yaml.safe_dump(rules))
    world.now += timedelta(days=1)
    assert world.send() == 3 and to(smtp)[2:] == ["ops@example.com"]


@pg
def test_an_older_browser_does_not_bring_rights_back(world, smtp):
    world.now = NOW - timedelta(days=20)
    world.sign_in(person("ana", "g-pay", "g-all"))
    world.now = NOW
    ana = world.sign_in(person("ana", "g-all"))
    world.now = NOW - timedelta(days=20)
    world.sign_in(person("ana", "g-pay", "g-all"))  # the first browser again, still on its own sign-in
    world.now = NOW
    known = world.kept.owner(ana)
    assert known.signed_in == NOW and known.reader.groups == {"g-all"}
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When())
    assert world.send() == 0 and "Pay" not in body(smtp.sent[0])


@pg
def test_an_older_browser_does_not_bring_an_address_back(world, smtp):
    """An address can pass to someone else: today's rights never go to the one of an earlier sign-in."""
    old = person("cat") | {"email": "cat.old@example.com", "name": "Cat before"}
    new = person("cat", "g-all") | {"email": "cat.new@example.com"}
    world.now = NOW - timedelta(days=20)
    first = world.sign_in(old)
    world.now = NOW
    cat = world.sign_in(new)
    world.open(first, world.rules.reader(old), NOW - timedelta(days=20))
    assert world.kept.known("cat.old@example.com") is None
    known = world.kept.known("cat.new@example.com")
    assert known.reader.groups == {"g-all"} and known.person.email == "cat.new@example.com"
    assert [p.name for p, _ in world.store.people("cat.new@example.com")] == [cat.name]
    assert world.store.people("cat.old@example.com") == []
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["cat.old@example.com", "cat.new@example.com"], When())
    assert world.send() == 3 and to(smtp) == ["cat.new@example.com", "ops@example.com"]
    world.store.visit(first)  # a token without a date
    assert world.kept.known("cat.old@example.com") is None and world.kept.known("cat.new@example.com")


@pg
def test_an_address_leaves_with_its_person(world):
    ana, ben = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    world.sign_in(person("cat"))
    m = world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com", "cat@example.com"], When(Every.DAY, 10))
    for who in ("ben", "cat"):
        world.kept.dealt_with(m, f"{who}@example.com")
    assert world.kept.everything()[0].done == ("ben@example.com", "cat@example.com")
    world.kept.stop(ben, m.id)
    assert world.kept.everything()[0].done == ("cat@example.com",)
    world.kept.dealt_with(m, "ben@example.com")  # a run that had begun before ends its message
    assert world.kept.everything()[0].done == ("cat@example.com",)
    world.store.forget(Person(ISSUER, "cat"))
    [now] = world.kept.everything()
    assert now.done == () and now.to == ("ana@example.com",)


@pg
def test_an_old_account_does_not_take_the_address_of_the_current_one(world):
    ana, ben = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    other = world.sign_in(person("ben") | {"sub": "ben-2", "email": "Ben@example.com"})
    m = world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com"], When(Every.DAY, 10))
    world.kept.ask(ana, FILE, "Alone", ["ben@example.com"], When(Every.DAY, 10))
    world.kept.dealt_with(m, "ben@example.com")
    world.store.forget(ben)
    kept = {m.name: m for m in world.kept.everything()}
    assert kept["Week"].to == ("ana@example.com", "ben@example.com") and kept["Week"].done == ("ben@example.com",)
    assert kept["Alone"].to == ("ben@example.com",)
    world.store.forget(other)
    [left] = world.kept.everything()
    assert left.to == ("ana@example.com",) and left.done == ()


@pg
def test_a_dashboard_no_longer_shared_goes_to_its_owner_only(world, smtp):
    ana, _ = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    e = world.store.save_dashboard(ana, dashboard({"report": "sales"}, name="Kept")).entry
    e = world.store.share(ana, e.id, True, e.version).entry
    world.kept.ask(ana, e.id, "Kept", ["ben@example.com"], When(Every.DAY, 10))
    world.now = NOW + timedelta(hours=1)
    assert world.send() == 0 and to(smtp) == ["ben@example.com"]
    assert "dashboard=Kept+%28shared%29" in body(smtp.sent[0])
    e = world.store.share(ana, e.id, False, e.version).entry
    world.now += timedelta(days=1)
    assert world.send() == 3 and to(smtp)[1:] == ["ops@example.com"]
    world.store.delete_dashboard(ana, e.id, e.version)
    assert world.kept.sent_by(ana) == []


@pg
def test_a_server_that_is_down_is_tried_again_and_nobody_is_written_to_twice(world, smtp, capsys):
    ana, _ = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com"], When())
    smtp.refuse = {"ana@example.com"}
    assert world.send() == 3 and to(smtp) == ["ben@example.com"]
    smtp.refuse = set()
    assert world.send() == 0 and to(smtp) == ["ben@example.com", "ana@example.com"]
    world.kept.ask(ana, FILE, "Week", ["ana@example.com", "ben@example.com"], When())
    smtp.down = True
    assert world.send() == 3 and world.kept.sent_by(ana)
    world.now += timedelta(hours=25)
    assert world.send() == 3 and "given up" in capsys.readouterr().err and world.kept.sent_by(ana) == []


@pg
def test_a_database_that_is_down_is_tried_again(world, smtp):
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, "file:one.json", "One", ["ana@example.com"], When())
    (world.folder / "dashboards" / "one.json").write_text(dashboard({"report": "sales"}))
    good = (world.folder / "datasources.yml").read_text()
    (world.folder / "datasources.yml").write_text("default: duckdb:////nowhere/x.duckdb?access_mode=read_only\n")
    assert world.send() == 1 and not smtp.sent
    (world.folder / "datasources.yml").write_text(good)
    assert world.send() == 0 and len(smtp.sent) == 1


@pytest.fixture
def own_log(monkeypatch):
    """The logger as a command of its own finds it: ``logs.setup`` works once a process, and ``--log-dir`` stays in its
    environment."""
    monkeypatch.setenv("YAMLBOARD_LOG_DIR", os.environ.get("YAMLBOARD_LOG_DIR", ""))
    log = logging.getLogger(logs.LOGGER)
    monkeypatch.setattr(log, "handlers", [])
    monkeypatch.setattr(log, "propagate", False)  # without a handler, a warning then goes to stderr
    monkeypatch.setattr(log, "_yamlboard_setup", False, raising=False)
    yield
    for h in log.handlers:
        h.close()


@pg
@pytest.mark.parametrize("missing", ["variable", "driver"])
def test_a_datasource_that_cannot_be_opened_stops_only_its_charts(world, smtp, monkeypatch, own_log, capfd, missing):
    path = world.folder / "datasources.yml"
    path.write_text(path.read_text() + "other: duckdb:///${YB_NOT_SET}\n")
    raw = yaml.safe_load((world.folder / "sales.yml").read_text())
    (world.folder / "sales.yml").write_text(yaml.safe_dump(raw | {"datasource": "other"}))
    if missing == "driver":
        real = dashboard_figures.engine_at

        def engine_at(place):
            if "YB_NOT_SET" in str(place):
                raise ModuleNotFoundError("No module named 'YB_NOT_SET'")
            return real(place)
        monkeypatch.setattr(dashboard_figures, "engine_at", engine_at)
    (world.folder / "dashboards" / "bad.json").write_text(dashboard({"report": "sales"}, {"report": "mine"}, name="Bad"))
    ana = world.sign_in(person("ana", "g-all"))
    for file in ("bad.json", "week.json"):
        world.kept.ask(ana, f"file:{file}", file, ["ana@example.com"], When())
    assert world.send() == 1 and [m["Subject"] for m in smtp.sent] == ["Bad", "Week & month"]
    assert "could not be read from its database" in body(smtp.sent[0]) and "South" in body(smtp.sent[0])
    said, log = "".join(capfd.readouterr()), (world.folder.parent / "logs" / "yamlboard-send.log").read_text()
    assert "YB_NOT_SET" in log and "YB_NOT_SET" not in said + body(smtp.sent[0]) and world.kept.sent_by(ana) == []


@pg
def test_an_error_nobody_foresaw_stops_one_message(world, smtp, monkeypatch, capsys):
    real = send_cmd.panels
    monkeypatch.setattr(send_cmd, "panels", lambda d, ws, values, read: real(d, ws, values, read)
                        if "South" in values["regions"] else {}["North"])
    ana = world.sign_in(person("ana", "g-all"))
    world.sign_in(person("ben"))
    m = world.kept.ask(ana, FILE, "Week", ["ben@example.com", "ana@example.com"], When())
    assert world.send() == 1 and to(smtp) == ["ana@example.com"] and world.kept.everything()[0].done == ("ana@example.com",)
    said = capsys.readouterr().err
    assert "Week to ben@example.com: KeyError at test_send.py" in said and "North" not in said
    real_pending = send_cmd.Run.pending
    monkeypatch.setattr(send_cmd.Run, "pending", lambda self, x: {}["x"] if x.id == m.id else real_pending(self, x))
    world.kept.ask(ana, FILE, "Other", ["ana@example.com"], When())
    assert world.send() == 1 and to(smtp) == ["ana@example.com"] * 2
    assert [x.name for x in world.kept.everything()] == ["Week"]


FAILS = "SELECT region, shop, day, error('cannot read ' || region) AS amount FROM sale WHERE region IN (:reader_regions)"


@pg
@pytest.mark.parametrize("options", [(), ("--dry-run",), ("--send-people-to", "me@test.example.org")])
def test_a_row_level_value_is_not_in_the_output_of_a_query_that_fails(world, smtp, capfd, own_log, options):
    raw = yaml.safe_load((world.folder / "mine.yml").read_text())
    (world.folder / "mine.yml").write_text(yaml.safe_dump(raw | {"sql": FAILS}))
    ben = world.sign_in(person("ben"))
    world.kept.ask(ben, FILE, "Week", ["ben@example.com"], When())
    assert world.send(*options) == 1 and not smtp.sent
    said = "".join(capfd.readouterr())
    assert "could not be read" in said and "North" not in said
    logged = (world.folder.parent / "logs" / "yamlboard-send.log").read_text()
    assert "failed after" in logged and "Its text is left out" in logged and "North" not in logged


@pg
def test_a_shorter_sign_in_age(world, smtp, capsys):
    path = world.folder / "channels.yml"
    path.write_text(path.read_text().replace("- example.com", "- example.com\n    sign_in_days: 7", 1))
    assert channels.load(path).problems() == []
    ben = world.sign_in(person("ben"))
    world.kept.ask(ben, FILE, "Week", ["ben@example.com"], When(Every.DAY, 10))
    world.now += timedelta(days=6)
    assert world.send() == 0 and to(smtp) == ["ben@example.com"]
    world.now += timedelta(days=2)
    assert world.send() == 3 and "has not signed in for 7 days" in capsys.readouterr().err
    path.write_text(path.read_text().replace("sign_in_days: 7", "sign_in_days: 31"))
    assert any("sign_in_days" in p for p in channels.load(path).problems())


@pg
def test_giving_up_counts_from_the_first_attempt(world, smtp, capsys, own_log):
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When(Every.DAY, 10))
    world.now += timedelta(days=3)  # nothing ran
    smtp.down = True
    assert world.send() == 3 and "given up for" not in capsys.readouterr().err
    world.now += timedelta(hours=23)
    assert world.send() == 3 and "given up for" not in capsys.readouterr().err
    smtp.down = False
    assert world.send() == 0 and to(smtp) == ["ana@example.com"]
    assert world.kept.everything()[0].tried is None


TOO_LARGE = (552, b"5.3.4 Message size exceeds fixed limit")


@pg
@pytest.mark.parametrize("error, alone", [
    (smtplib.SMTPDataError(*TOO_LARGE), True), (smtplib.SMTPSenderRefused(*TOO_LARGE, "board@example.com"), True),
    (smtplib.SMTPDataError(421, b"closing"), False), (TimeoutError("timed out"), False)])
def test_a_message_never_accepted_does_not_keep_the_others_waiting(world, smtp, capsys, error, alone):
    for name in ("Big", "Late"):
        (world.folder / "dashboards" / f"{name}.json").write_text(dashboard({"report": "sales"}, name=name))
    ana, *_ = [world.sign_in(person(n, "g-all")) for n in ("ana", "ben", "cat", "dan", "eve")]
    world.kept.ask(ana, "file:Big.json", "Big", [f"{n}@example.com" for n in ("ben", "cat", "dan", "ana")], When(Every.DAY, 10))
    world.kept.ask(ana, "file:Late.json", "Late", ["eve@example.com"], When(Every.DAY, 10))
    smtp.reject = {"Big": error}
    world.now = NOW.replace(hour=10, minute=0)
    for run in range(3 * 8):  # three days
        world.send()
        if run == 0:
            assert to(smtp).count("eve@example.com") == alone  # it does not stop the first run
        for n in ("ana", "ben", "cat", "dan", "eve"):
            world.sign_in(person(n, "g-all"))
        world.now += timedelta(hours=3)
    assert to(smtp).count("eve@example.com") == 3
    said = capsys.readouterr().err
    assert "Late: given up" not in said and "Big: given up" in said
    assert "the server refused this message: 552 5.3.4 Message size" in said or not alone


@pg
def test_who_was_not_tried_is_not_given_up(world, smtp):
    ana, *_ = [world.sign_in(person(n, "g-all")) for n in ("ana", "ben", "cat", "dan")]
    world.kept.ask(ana, FILE, "Week", [f"{n}@example.com" for n in ("ana", "ben", "cat", "dan")], When())
    smtp.reject = {"Week & month": TimeoutError("timed out")}
    assert world.send() == 3
    world.now += timedelta(hours=25)
    assert world.send() == 3  # the first three are given up; the run stopped before Dan
    [m] = world.kept.everything()
    assert m.done == ("ana@example.com", "ben@example.com", "cat@example.com") and m.tried is None
    smtp.reject = {}
    assert world.send() == 0 and "dan@example.com" in to(smtp)


@pg
def test_a_run_that_is_killed_does_not_start_with_the_same_one(world, smtp, monkeypatch):
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "A", ["ana@example.com"], When())
    world.kept.ask(ana, FILE, "B", ["ana@example.com"], When())
    monkeypatch.setattr(send_cmd, "panels", lambda *args: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        world.send()
    seen = []
    monkeypatch.setattr(send_cmd.Run, "one", lambda self, m, people: seen.append(m.name) or False)
    world.now += timedelta(minutes=10)
    world.send()
    assert seen == ["B", "A"]


@pg
def test_more_people_than_allowed_wait_for_their_turn(world, smtp, capsys):
    path = world.folder / "channels.yml"
    path.write_text(path.read_text().replace("- example.com", "- example.com\n    max_people: 2", 1))
    ana, *_ = [world.sign_in(person(n, "g-all")) for n in ("ana", "ben", "cat", "dan", "eve")]
    everyone = [f"{n}@example.com" for n in ("ben", "cat", "dan", "eve")]
    world.kept.ask(ana, FILE, "A later one", ["ana@example.com", "ben@example.com"], When(Every.DAY, 11))
    world.kept.ask(ana, FILE, "Week", everyone, When(Every.DAY, 10))
    world.now = NOW.replace(hour=12)
    assert world.send() == 3 and to(smtp) == ["ben@example.com", "cat@example.com", "ben@example.com", "ops@example.com"]
    assert "3 wait for the next run" in capsys.readouterr().err and "3 people wait" in body(smtp.sent[-1])
    smtp.sent.clear()
    world.now += timedelta(hours=25)  # they are not given up: nobody has tried them yet
    smtp.refuse = {"dan@example.com"}
    assert world.send() == 3 and to(smtp) == ["eve@example.com", "ops@example.com"]
    smtp.refuse = set()
    smtp.sent.clear()
    assert world.send() == 0 and to(smtp) == ["ana@example.com", "dan@example.com"]  # Ana was not tried yet
    assert "given up for" not in capsys.readouterr().err


@pg
def test_trying_it_changes_nothing(world, smtp, capsys):
    ana, _ = world.sign_in(person("ana", "g-all")), world.sign_in(person("ben"))
    world.kept.ask(ana, FILE, "Week", ["ben@example.com"], When())
    assert world.send("--dry-run") == 0 and not smtp.sent and "would send to ben@example.com" in capsys.readouterr().out
    assert world.send("--send-people-to", "me@test.example.org") == 0
    assert to(smtp) == ["me@test.example.org"] and smtp.sent[0]["Subject"] == "[test for ben@example.com] Week & month"
    assert "South" not in body(smtp.sent[0])
    assert world.send() == 0 and to(smtp)[1:] == ["ben@example.com"]


@pg
def test_two_runs_at_once_do_not_send_twice(world, smtp):
    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When())
    [m] = world.kept.due(world.now)
    assert world.kept.claim(m) and world.kept.claim(m) is None
    assert world.send() == 0 and not smtp.sent
    world.kept.release(m)
    assert world.send() == 0 and len(smtp.sent) == 1


@pg
def test_a_run_whose_request_was_taken_over_sends_no_more_of_it(world, smtp):
    from yamlboard.mailings_pg import PostgresMailings

    ana = world.sign_in(person("ana", "g-all"))
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When())
    slow, other = PostgresMailings(world.store), PostgresMailings(world.store)
    [m] = slow.due(world.now)
    assert slow.claim(m) and slow.wanted(m, "ana@example.com")
    with world.store._work() as conn:
        conn.execute(text("UPDATE yamlboard_mailings SET claimed_at = now() - interval '61 minutes'"))
    assert other.claim(m) and not slow.wanted(m, "ana@example.com")
    slow.release(m)
    slow.finish(m, world.now)
    assert other.wanted(m, "ana@example.com") and slow.claim(m) is None


@pg
def test_what_is_received_can_be_stopped_and_forgotten(world):
    ana, ben, cleo = (world.sign_in(person(n, "g-all")) for n in ("ana", "ben", "cleo"))
    m = world.kept.ask(ana, FILE, "Week", ["ben@example.com", "cleo@example.com"], When(Every.DAY, 7))
    assert [x.id for x in world.kept.sent_to(ben)] == [m.id] and world.kept.sent_to(ana) == []
    world.kept.stop(ben, m.id)
    assert world.kept.sent_by(ana)[0].to == ("cleo@example.com",) and world.kept.sent_to(ben) == []
    world.kept.stop(ben, m.id)  # nothing is left to stop
    assert world.kept.sent_by(ana)
    world.store.forget(cleo)
    assert world.kept.sent_by(ana) == [] and world.kept.known("cleo@example.com") is None
    world.kept.ask(ana, FILE, "Week", ["ben@example.com"], When(Every.DAY, 7))
    world.store.forget(ana)
    assert world.kept.sent_to(ben) == []


@pg
def test_limits(world, monkeypatch):
    ana = world.sign_in(person("ana"))
    monkeypatch.setattr(mailings, "MAX_MAILINGS", 1)
    with pytest.raises(Refused, match="at most"):
        world.kept.ask(ana, FILE, "Week", [f"p{i}@example.com" for i in range(51)], When())
    world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When())
    with pytest.raises(Refused, match="You have 1"):
        world.kept.ask(ana, FILE, "Week", ["ana@example.com"], When())


# --- the page ------------------------------------------------------------------------------------------------------

@pytest.fixture
def page(world, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(world.folder))
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "missing_auth_packages", list)
    monkeypatch.setattr(board, "storage", lambda: world.store if board.person().known else None)
    for cached in (board._access, board._workspace, board._channels):
        cached.clear()

    def make(claims):
        monkeypatch.setattr(board, "claims", lambda: claims)
        at = AppTest.from_file(str(board.__file__).replace("board.py", "app.py"), default_timeout=60).run()
        at.switch_page("board_pages/dashboard.py").run()
        assert not at.exception
        return at

    return make


@pg
def test_the_page_asks_and_stops(page, world, smtp):
    iat = int((NOW - datetime(1970, 1, 1)).total_seconds())
    page(person("ben", iat=iat))
    at = page(person("ana", "g-all", iat=iat))
    at.text_area(key="dashboard:mail:to").set_value("ben@example.com\nana@example.com").run()
    at.button(key="dashboard:mail:ask").click().run()
    assert not at.exception and "next sending" in at.success[0].value
    assert world.send() == 0 and to(smtp) == ["ben@example.com", "ana@example.com"]
    at.selectbox(key="dashboard:mail:every").set_value(Every.WEEK).run()
    at.text_area(key="dashboard:mail:to").set_value("x@elsewhere.com").run()
    at.button(key="dashboard:mail:ask").click().run()
    assert "example.com only" in at.error[0].value
    at.text_area(key="dashboard:mail:to").set_value("ben@example.com").run()
    at.button(key="dashboard:mail:ask").click().run()
    [m] = world.kept.sent_by(Person(ISSUER, "ana"))
    assert m.when == When(Every.WEEK, 7, 0)
    at = page(person("ben", iat=iat))
    assert "dashboard:mail:to" not in [t.key for t in at.text_area]
    at.button(key=f"dashboard:mail:stop:{m.id}").click().run()
    assert not at.exception and world.kept.sent_to(Person(ISSUER, "ben", "ben@example.com")) == []


@pg
def test_the_page_asks_on_the_clock_of_the_board(page, world, smtp):
    ana, iat = Person(ISSUER, "ana", "ana@example.com"), int((NOW - datetime(1970, 1, 1)).total_seconds())
    at = page(person("ana", "g-all", iat=iat))
    at.selectbox(key="dashboard:mail:every").set_value(Every.DAY).run()
    assert at.selectbox(key="dashboard:mail:hour").label == "Hour (UTC)"
    at.button(key="dashboard:mail:ask").click().run()
    assert "at 07:00 UTC or soon after" in at.success[0].value
    (world.folder / "board.yml").write_text("time_zone: America/New_York\n")
    at = page(person("ana", "g-all", iat=iat))
    at.selectbox(key="dashboard:mail:every").set_value(Every.DAY).run()
    assert at.selectbox(key="dashboard:mail:hour").label == "Hour (New York)"
    at.button(key="dashboard:mail:ask").click().run()
    assert not at.exception and "at 07:00 New York or soon after" in at.success[0].value
    assert {(m.when.zone, m.due.hour) for m in world.kept.sent_by(ana)} == {(None, 7), ("America/New_York", 12)}
    listed = " ".join(m.value for m in at.markdown).replace("\\", "")
    assert "every day at 07:00 UTC" in listed and "every day at 07:00 New York" in listed


@pg
def test_a_board_without_people_keeps_nothing_of_a_sign_in(page, world):
    (world.folder / "channels.yml").unlink()
    at = page(person("ana", "g-all", iat=1798624297))
    assert not [b for b in at.button if (b.key or "").startswith("dashboard:mail")]
    assert world.kept.known("ana@example.com") is None and world.store.people("ana@example.com")
