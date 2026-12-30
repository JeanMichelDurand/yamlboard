"""``yamlboard alert`` for the alerts people set on the board (docs/design/reader-alerts.md): each is checked with the
rights and the row-level values of whoever set it, and written to them alone. When these cannot be known, it is not checked.
"""

from __future__ import annotations

import sys
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from yamlboard import access, alerts, mailings, reader_alerts, times
from yamlboard.channels import AddressRefused, Channels, DeliveryError, Line
from yamlboard.engine import Workspace, error_text, redact
from yamlboard.mailings import Rights
from yamlboard.reader_alerts import AlertMail, Kept

if TYPE_CHECKING:
    from yamlboard.mailings_pg import PostgresMailings
    from yamlboard.reader_alerts_pg import PostgresAlerts


@dataclass(frozen=True)
class _Due:
    alert: Kept
    to: str
    message: AlertMail
    told: dict[str, dict[str, Any]]  # what they know once it is delivered


@dataclass
class Run:
    ws: Workspace
    rules: access.Access
    channels: Channels
    kept: PostgresAlerts
    people: PostgresMailings
    dry_run: bool = False
    test_to: str | None = None
    check_failed: bool = False
    delivery_failed: bool = False

    def all(self, selected: Collection[str] = ()) -> None:
        """Check every alert (of the ``selected`` reports), then write to those they are about."""
        at, now = times.now(), mailings.clock()
        known: dict[tuple[str, str], Rights | str] = {}
        due = []
        for a in self.kept.everything():
            if selected and a.report not in selected:
                continue
            key = (a.owner.issuer, a.owner.subject)
            if key not in known:
                known[key] = mailings.rights(self.rules, self.people.owner(a.owner), now)
            if (found := self.check(a, known[key], at)) is not None:
                due.append(found)
        self.send(due)

    @staticmethod
    def _name(a: Kept) -> str:
        return f"{a.report} / {a.name} ({a.owner.shown})"

    def check(self, a: Kept, who: Rights | str, at: datetime) -> _Due | None:
        """What its person is to be told; None: nothing."""
        report = self.ws.reports.get(a.report)
        why = who if isinstance(who, str) else ""
        if not why and report is None and self.ws.errors:
            print(f"FAIL   {self._name(a)}: its report does not load", file=sys.stderr)
            self.check_failed = True
            return None
        if not why and (report is None or not report.active or not access.can_see(report.rights, who.held)):
            why = "the report is gone, or is not one they may see"
        if not why:
            try:
                to = self.channels.sends_dashboards().allowed(who.known.reader.email or "")
            except ValueError as e:
                why = f"their address: {e}"
        if why:  # not a failure: people leave, and each run would fail for them
            print(f"skip   {self._name(a)}: {why}")
            return None
        try:
            alert, asker = reader_alerts.load(report, a.doc, who.values)
            readings = alerts.evaluate(report, alert, self.ws.url(report), {k: v.get("group") for k, v in a.told.items()}, asker)
            window = alerts.windows(alert.period)[0] if alert.period else None
            period = window.text() if window else ""
            events, over = alerts.people_changes({k: r.on for k, r in readings.items()}, a.told, alert, period, at)
            url = self.channels.url
            lines = tuple(Line(e, alerts._Run._label(report, alert, readings[k].group), readings[k].value, "")
                          for k, e in events.items())
            message = AlertMail("alert", report.id, report.title, a.name, lines, alerts.limit_text(alert), period,
                                link=alerts.link(report, alert, url, window, asker=asker),
                                to=self.test_to or to, test_for=to if self.test_to else "",
                                filters=reader_alerts.filter_texts(report, asker.filters),
                                what=reader_alerts.measured(alert, report))
        except Exception as e:  # noqa: BLE001 — any failure is this alert's; the others still run
            print(f"FAIL   {self._name(a)}: {redact(error_text(e))}", file=sys.stderr)
            self.check_failed = True
            return None
        print(f"ok     {self._name(a)}: {sum(bool(r.on) for r in readings.values())} of {len(readings)} on")
        told = {k: v for k, v in a.told.items() if k not in over}
        if not events:
            if over and self.notes:
                self.kept.tell(a, told)
            return None
        for k, event in events.items():
            before = told.get(k, {}) if event == "reminder" else {}
            told[k] = {"since": before.get("since", times.iso(at)), "sent": alerts._sent(event, before, alert.remind, at),
                       "period": period, "reminders": before.get("reminders", 0) + (event == "reminder"),
                       "group": times.iso(readings[k].group)}
        return _Due(a, to, message, told)

    @property
    def notes(self) -> bool:
        return not self.dry_run and self.test_to is None

    def send(self, due: list[_Due]) -> None:
        most, people = self.channels.sends_dashboards().max_people, {d.to for d in due}
        if len(people) > most:
            print(f"FAIL   readers' alerts: {len(people)} people to write to, more than `max_people` ({most}): nobody was",
                  file=sys.stderr)
            self.delivery_failed = True
            return
        in_a_row = 0
        for i, d in enumerate(due):
            if in_a_row == alerts._FAILURES_IN_A_ROW:
                print(f"FAIL   readers' alerts: {in_a_row} failures in a row, {len(due) - i} messages left for the next check",
                      file=sys.stderr)
                return
            if self.dry_run:
                print(f"would send to {d.message.to}: {d.message.subject()}")
                print("".join(f"    {line}\n" for line in d.message.text().splitlines()), end="")
                continue
            if self.notes and not self.kept.claim(d.alert):
                continue  # deleted meanwhile, or another run's
            try:
                self.channels.deliver(self.channels.send_with, d.message)
            except DeliveryError as e:
                print(f"FAIL   {d.to}: {e}", file=sys.stderr)
                self.delivery_failed = True
                in_a_row = 0 if isinstance(e, AddressRefused) else in_a_row + 1
                if self.notes:
                    self.kept.release(d.alert)
                continue
            in_a_row = 0
            print(f"sent   {d.message.to}: {d.message.subject()}")
            if self.notes:
                self.kept.tell(d.alert, d.told)


def run(ws: Workspace, channels: Channels, folder: str, url: str, dry_run: bool = False,
        selected: Collection[str] = (), test_to: str | None = None) -> tuple[bool, bool]:
    """Whether a check failed, and whether a delivery did."""
    from yamlboard import mailings_pg, reader_alerts_pg, store, store_pg

    try:
        rules = access.load(folder)
        if rules is None:
            raise ValueError(f"no {access.ACCESS_FILE}: without sign-in nobody's rights are known")
        kept = store_pg.PostgresStore(url)
    except ValueError as e:
        print(f"FAIL   readers' alerts: {redact(str(e))}", file=sys.stderr)
        return True, False
    try:
        kept.prepare()
        this = Run(ws, rules, channels, reader_alerts_pg.PostgresAlerts(kept), mailings_pg.PostgresMailings(kept), dry_run, test_to)
        this.all(selected)
        return this.check_failed, this.delivery_failed
    except store.StoreError as e:
        print(f"FAIL   readers' alerts: the storage: {getattr(e, 'why', e)}", file=sys.stderr)
        return True, False
    finally:
        kept.close()
