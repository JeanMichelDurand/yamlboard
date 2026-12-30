"""``yamlboard alert`` for the alerts people set on the board (docs/design/reader-alerts.md): each is checked with the
rights and the row-level values of whoever set it, and written to them alone. When these cannot be known, it is not checked.
"""

from __future__ import annotations

import sys
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from yamlboard import access, alerts, audit, mailings, reader_alerts, snippets, times
from yamlboard import query as q
from yamlboard.channels import AddressRefused, Channels, DeliveryError, Line, Message
from yamlboard.engine import TimeLimit, Workspace, error_text, redact
from yamlboard.mailings import Rights
from yamlboard.reader_alerts import (
    ABSENT,
    CHANGED,
    GONE,
    LASTING,
    PASSED,
    UNREAD,
    AlertMail,
    Kept,
    StoppedMail,
    Unchecked,
)
from yamlboard.schema import Report

if TYPE_CHECKING:
    from yamlboard.mailings_pg import PostgresMailings
    from yamlboard.reader_alerts_pg import PostgresAlerts
    from yamlboard.store import Person


_PASSED_ON = "another account signed in with their address after them"


@dataclass(frozen=True)
class _Due:
    alert: Kept
    to: str
    message: AlertMail | StoppedMail
    told: dict[str, dict[str, Any]] = field(default_factory=dict)  # what they know once it is delivered
    tenant: str | None = None  # theirs, for the audit trail
    runs: tuple[tuple[str | None, int], ...] = ()  # its queries: the run's id, and the rows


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
    stopped: dict[str, Unchecked] = field(default_factory=dict)  # by alert, those this run did not check
    unloaded: set[str] = field(default_factory=set)  # the reports whose file may be one that does not load

    def all(self, selected: Collection[str] = ()) -> None:
        """Check every alert (of the ``selected`` reports), then write to those they are about."""
        at, now = times.now(), mailings.clock()
        known: dict[tuple[str, str], Rights | str] = {}
        due, seen = [], []
        days = self.channels.sends_dashboards().sign_in_days
        for a in self.kept.everything():
            if selected and a.report not in selected:
                continue
            key = (a.owner.issuer, a.owner.subject)
            if key not in known:
                known[key] = self.rights(a.owner, now, days)
            who, was = known[key], a.unchecked
            if was and was.kind == PASSED and isinstance(who, Rights) and who.known.signed_in <= times.parse_timestamp(was.since):
                who = _PASSED_ON  # even if the other account is no longer kept: only their own sign-in takes the address back
            seen.append(a)
            if (found := self.check(a, who, at)) is not None:
                due.append(found)
            if self.notes and a.unchecked != (now_ := self.stopped.get(a.id)):
                self.kept.note(a, now_)
        self.tell_operations(seen)
        self.send(due)

    def rights(self, owner: Person, now: datetime, days: int) -> Rights | str:
        """With what ``owner``'s alerts are checked, or why not: their address can be someone else's by now, who must not
        get their rows. As for a dashboard by email, it belongs to the last account that signed in with it."""
        who = mailings.rights(self.rules, self.people.owner(owner), now, days)
        if isinstance(who, Rights) and who.known.reader.email and not self.holds(owner, who.known.reader.email):
            return _PASSED_ON
        return who

    def holds(self, who: Person, email: str) -> bool:
        last = self.people.known(email)
        return last is not None and (last.person.issuer, last.person.subject) == (who.issuer, who.subject)

    def stop(self, a: Kept, kind: str, why: str, at: datetime, to: str = "") -> _Due | None:
        """Keep why ``a`` is not checked; the message its person gets the first time, at ``to``, when it will not pass."""
        old = None if self.test_to else a.unchecked  # a test sends what was said already
        since = times.iso(mailings.clock() if kind == PASSED else at)  # compared with a sign-in: the real time
        if old and (old.kind == PASSED or kind != PASSED):
            since = old.since
        new = Unchecked(kind, why, since, bool(old and old.mailed), bool(old and old.operations))
        self.stopped[a.id] = new
        if kind not in LASTING or new.mailed or not to:
            return None
        return _Due(a, to, StoppedMail("alert", "", "", f"Not checked any more: {a.name}", (), note=why, link=self.channels.url,
                                       to=self.test_to or to, test_for=to if self.test_to else ""))

    def tell_operations(self, seen: list[Kept]) -> None:
        """That alerts of a report cannot be checked, once, and that they are again: not whose, nor what they watch."""
        name = self.channels.operations
        if name is None or self.test_to is not None:
            return
        failing: dict[str, list[Kept]] = {}
        known = {a.report for a in seen if a.unchecked and a.unchecked.operations}
        for a in seen:
            if (s := self.stopped.get(a.id)) and s.kind in (CHANGED, UNREAD):
                failing.setdefault(a.report, []).append(a)
        for id in sorted(set(failing) | known):
            if id in self.unloaded or (id in failing) == (id in known):
                continue  # a file that does not load: the alerts of the files say it
            n, report = len(failing.get(id, ())), self.ws.reports.get(id)
            if not n and (report is None or not report.active):
                continue  # gone: nothing works again
            message = Message("failure", id, report.title if report else id, "",
                              (Line("start" if n else "end", None, "", ""),),
                              error=f"{n} alert{'s' if n > 1 else ''} that people set on the board cannot be checked: see the "
                                    "output of `yamlboard alert`" if n else "")
            if self.dry_run:
                print(f"would send to {name}: {message.subject()}")
                continue
            try:
                self.channels.deliver(name, message)
            except DeliveryError as e:
                print(f"FAIL   {e}", file=sys.stderr)
                self.delivery_failed = True
                failing.pop(id, None)
                continue
            print(f"sent   {name}: {message.subject()}")
        for a in seen:
            told = a.report in failing if a.report not in self.unloaded else a.report in known
            if self.notes and (s := self.stopped.get(a.id)) and s.operations != told:
                self.stopped[a.id] = replace(s, operations=told)
                self.kept.note(a, self.stopped[a.id])

    @staticmethod
    def _name(a: Kept) -> str:
        return f"{a.report} / {a.name} ({a.owner.shown})"

    def check(self, a: Kept, who: Rights | str, at: datetime) -> _Due | None:
        """What its person is to be told; None: nothing."""
        report = self.ws.reports.get(a.report)
        people = self.channels.sends_dashboards()
        # What is skipped is not a failure: people leave, and each run would fail for them.
        if isinstance(who, str):
            print(f"skip   {self._name(a)}: {who}")
            if who == _PASSED_ON:
                return self.stop(a, PASSED, "another account signed in with your address since. Sign in again with this one", at)
            return self.stop(a, ABSENT, f"your rights were not known. Sign in to the board at least every {people.sign_in_days} "
                             "days", at)
        try:
            to = people.allowed(who.known.reader.email or "")
        except ValueError as e:
            print(f"skip   {self._name(a)}: their address: {e}")
            return self.stop(a, ABSENT, "this board cannot write to your address", at)
        if report is None and _may_be(a.report, self.ws):
            print(f"FAIL   {self._name(a)}: its report does not load", file=sys.stderr)
            self.check_failed = True
            self.unloaded.add(a.report)
            return self.stop(a, UNREAD, "its report could not be read", at)
        if report is None or not report.active or not access.can_see(report.rights, who.held):
            print(f"skip   {self._name(a)}: the report is gone, or is not one they may see")
            return self.stop(a, GONE, "its report is gone, or is not one you may see", at, to)
        try:
            alert, asker = reader_alerts.load(report, a.doc, who.values)
        except ValueError as e:
            print(f"FAIL   {self._name(a)}: {redact(str(e))}", file=sys.stderr)
            self.check_failed = True
            return self.stop(a, CHANGED, str(e) if isinstance(e, reader_alerts.NotAllowed) else
                             "the report does not allow what it watches", at, to)
        try:
            told = {} if self.test_to else dict(a.told)  # a test sends what was told already
            # Not the groups told before, as for a channel: one that neither period returns may be one they lost the right to.
            runs: list[tuple[str | None, int]] = []
            readings = alerts.evaluate(report, alert, self.ws.url(report), {}, asker, runs)
            window = alerts.windows(alert.period)[0] if alert.period else None
            period = window.text() if window else ""
            events, over = alerts.people_changes({k: r.on for k, r in readings.items()}, told, alert, period, at)
            url = self.channels.url
            lines = tuple(Line(e, alerts._Run._label(report, alert, readings[k].group), readings[k].value, "")
                          for k, e in events.items())
            message = AlertMail("alert", report.id, report.title, a.name, lines, alerts.limit_text(alert), period,
                                link=alerts.link(report, alert, url, window, asker=asker),
                                to=self.test_to or to, test_for=to if self.test_to else "",
                                filters=reader_alerts.filter_texts(report, asker.filters),
                                what=reader_alerts.measured(alert, report))
        except Exception as e:  # noqa: BLE001 — any failure is this alert's; the others still run
            print(f"FAIL   {self._name(a)}: {_reason(e, report)}", file=sys.stderr)
            self.check_failed = True
            return self.stop(a, UNREAD, "its figures could not be read", at)
        print(f"ok     {self._name(a)}: {sum(bool(r.on) for r in readings.values())} of {len(readings)} on")
        told = {k: v for k, v in told.items() if k not in over}
        if not events:
            if over and self.notes:
                self.kept.tell(a, told)
            return None
        for k, event in events.items():
            before = told.get(k, {}) if event == "reminder" else {}
            told[k] = {"since": before.get("since", times.iso(at)), "sent": alerts._sent(event, before, alert.remind, at),
                       "period": period, "reminders": before.get("reminders", 0) + (event == "reminder"),
                       "group": times.iso(readings[k].group)}
        return _Due(a, to, message, told, who.known.reader.tenant or None, tuple(runs))

    def record(self, d: _Due, outcome: str = "ok", reason: str | None = None) -> None:
        """What holds figures is in the audit trail before it leaves; ``AuditError`` when it cannot be."""
        if isinstance(d.message, AlertMail):
            person = {} if d.message.test_for else {"sub": d.alert.owner.subject, "tid": d.tenant}
            about = {**person, "email": d.message.to, "report": d.alert.report, "view": "Alert", "format": "email"}
            for run, rows in (d.runs if outcome == "ok" else ()) or [(None, None)]:
                audit.write("send", outcome, reason=reason, channel="command", **about, run_id=run, rows=rows)

    @property
    def notes(self) -> bool:
        return not self.dry_run and self.test_to is None

    def send(self, due: list[_Due]) -> None:
        most, people = self.channels.sends_dashboards().max_people, list(dict.fromkeys(d.to.lower() for d in due))
        if later := people[most:]:
            print(f"FAIL   readers' alerts: {len(people)} people to write to, more than `max_people` ({most}): {len(later)} wait "
                  "for the next check", file=sys.stderr)
            self.delivery_failed = True
            due = [d for d in due if d.to.lower() not in later]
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
            if not self.holds(d.alert.owner, d.to):
                print(f"skip   {self._name(d.alert)}: {_PASSED_ON}")  # while the checks ran
                continue
            if self.notes and not self.kept.claim(d.alert):
                continue  # deleted meanwhile, or another run's
            try:
                self.record(d)
            except audit.AuditError:
                if self.notes:
                    self.kept.release(d.alert)
                raise
            try:
                self.channels.deliver(self.channels.send_with, d.message)
            except DeliveryError as e:
                print(f"FAIL   {d.to}: {e}", file=sys.stderr)
                self.delivery_failed = True
                in_a_row = 0 if isinstance(e, AddressRefused) else in_a_row + 1
                if self.notes:
                    self.kept.release(d.alert)
                self.record(d, "failed", "delivery")  # after: one that cannot be written stops the run
                continue
            in_a_row = 0
            print(f"sent   {d.message.to}: {d.message.subject()}")
            if self.notes and isinstance(d.message, StoppedMail):
                self.kept.mailed(d.alert, replace(self.stopped[d.alert.id], mailed=True))
            elif self.notes:
                self.kept.tell(d.alert, d.told)


def _may_be(id: str, ws: Workspace) -> bool:
    """Whether the report ``id``, which is not among those loaded, is one that did not load. When a file cannot be read
    well enough to tell, it may be."""
    for key in ws.errors:
        path = Path(key)
        if path.suffix not in (".yml", ".yaml"):
            found = key  # a report refused once read
        elif path.name == Path(snippets.SOURCES).name:
            return True  # it hides the reports that share it
        else:
            try:
                raw = yaml.safe_load(path.read_text(encoding="utf-8"))
                found = raw.get("id", path.stem) if isinstance(raw, dict) else path.stem
            except (OSError, ValueError, yaml.YAMLError):
                return True
        if str(found) == id:
            return True
    return False


def _reason(e: Exception, report: Report) -> str:
    """Why a check failed, for the command's output: without the database's words when they can quote the row-level
    values of the person it was for."""
    if report.reader_values and not isinstance(e, TimeLimit | q.NotAllowed | q.InvalidParameters | q.ColumnMismatch):
        return f"{type(e).__name__}. The database's message is left out: it can hold this person's row-level values"
    return redact(error_text(e))


def run(ws: Workspace, channels: Channels, folder: str, url: str, dry_run: bool = False,
        selected: Collection[str] = (), test_to: str | None = None, trail: str | None = None) -> tuple[bool, bool]:
    """Whether a check failed, and whether a delivery did."""
    from yamlboard import mailings_pg, reader_alerts_pg, store, store_pg

    try:
        audit.start(trail)
    except audit.AuditError as e:
        print(f"FAIL   readers' alerts: {e}", file=sys.stderr)
        return True, False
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
    except audit.AuditError as e:
        print(f"FAIL   readers' alerts: {e}: the rest was not sent", file=sys.stderr)
        return this.check_failed, True
    except store.StoreError as e:
        print(f"FAIL   readers' alerts: the storage: {getattr(e, 'why', e)}", file=sys.stderr)
        return True, False
    finally:
        kept.close()
