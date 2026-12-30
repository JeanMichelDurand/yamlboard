"""``yamlboard send DIR --store URL``: send the dashboards that people asked for on the board, by email or, as
a link, to Slack and Teams (docs/design/send-dashboards.md). The operator's cron starts it; the board only writes what is asked for.

Each person is written to alone, with what their own rights and row-level values let them see, computed here from
``access.yml`` as it is now and their last sign-in. When that cannot be done, they are not written to.

Exit codes, as ``yamlboard alert``'s: 0; 1 a query failed, or nothing could be checked; 3 a delivery failed, or someone
was not written to; 4 both.
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from yamlboard import access, audit, channels, dashboards, kept_dashboards, logs, mailings, store
from yamlboard.channels import AddressRefused, Channels, DeliveryError, Line, Message
from yamlboard.dashboard_figures import Reads, panels, seen_by
from yamlboard.dashboard_mail import DashboardMail, DashboardPost
from yamlboard.dashboards import Dashboard, DashboardError
from yamlboard.engine import Workspace, redact
from yamlboard.i18n import mailed, spoken, tr
from yamlboard.mailings import Mailing, Rights
from yamlboard.schema import CHANNELS_FILE

if TYPE_CHECKING:
    from yamlboard.mailings_pg import PostgresMailings
    from yamlboard.store import Store

QUERY_FAILED, NOT_DELIVERED, BOTH = 1, 3, 4
FAILURES_IN_A_ROW = 3  # then the server is taken as down, and the rest waits for the next run


def add_parser(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("send", help="send the dashboards people asked for on the board, by email, each with the rights of "
                       "who receives it, or their link to Slack and Teams; exit 1 if a query failed, 3 if someone was not written to, 4 if both")
    p.add_argument("reports", help="directory of report YAML files, with its access.yml")
    p.add_argument("--store", metavar="URL", help="the board's storage (default: $YAMLBOARD_STORE)")
    p.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    p.add_argument("--channels", help="channels file (default: <reports>/channels.yml)")
    p.add_argument("--log-dir", help="directory of the run log, yamlboard-send.log (default: $YAMLBOARD_LOG_DIR, else logs/ here); "
                   "'-': standard output")
    p.add_argument("--audit", metavar="FILE", help="record who is sent which report, as JSON lines added to FILE (- for standard "
                   "output); default: $YAMLBOARD_AUDIT, else no record. Nothing is sent that it cannot record")
    p.add_argument("--dry-run", action="store_true", help="run the queries of what is due and show what would be sent: send "
                   "nothing, note nothing")
    p.add_argument("--send-people-to", metavar="ADDRESS", help="a test: send every message, due or not, to this address, "
                   "and note nothing")


class Stop(Exception):
    """Nothing can be sent; its text says why."""


def _about(m: Mailing, name: str) -> dict[str, str | None]:
    return {"dashboard": name, "dashboard_id": None if m.file else m.dashboard}


@dataclass(frozen=True)
class Shown:
    """A dashboard as one person may open it."""

    dashboard: Dashboard
    label: str  # the name of the page's address
    shared: bool


@dataclass
class Run:
    ws: Workspace
    rules: access.Access
    channels: Channels
    folder: Path
    kept: Store
    mailings: PostgresMailings
    now: datetime
    dry_run: bool = False
    test_to: str | None = None
    query_failed: bool = False
    not_delivered: bool = False
    left_out: int = 0  # people not written to, for `operations`
    waiting: int = 0  # people left for the next run
    in_a_row: int = 0
    unposted: set[str] = field(default_factory=set)  # the mailings to try again, whoever was written to: a channel, or an error
    tried: dict[str, set[str]] = field(default_factory=dict)  # by mailing, who this run tried to reach: only they are given up

    @property
    def notes(self) -> bool:
        """Whether this run writes in the storage what it did."""
        return not self.dry_run and self.test_to is None

    # --- what each person may see
    def rights(self, known: mailings.Known | None) -> Rights | str:
        people = self.channels.sends_dashboards()
        return mailings.rights(self.rules, known, self.now, people.sign_in_days if people else mailings.SIGN_IN_DAYS)

    def opened(self, m: Mailing, who: Rights) -> Shown | None:
        """The dashboard as ``who`` finds it on the board; None: they cannot open it, or it shows them nothing."""
        hidden = {k for k, r in self.ws.reports.items() if not access.can_see(r.rights, who.held)}
        files = {d.label: d for d in dashboards.load_dir(self.folder / "dashboards")[0]}
        if m.file is not None:
            found = next((d for d in files.values() if d.file == m.file), None)
            if found is None:
                return None
            label, shared = found.label, True
        else:
            try:
                stored = self.kept.dashboard(who.person, m.dashboard)
                found = kept_dashboards.load(stored)
            except (store.Missing, DashboardError):
                return None
            listed = kept_dashboards.options(self.kept.dashboards(who.person), who.person, hidden, self.ws.reports, files)
            label = next((n for n, e in listed.items() if e.id == stored.entry.id), found.name)
            shared = stored.entry.shared
            hidden |= kept_dashboards.hidden_in((c.report for c in found.cells), stored.entry, who.person, hidden,
                                                self.ws.reports)
        mine = seen_by(found, self.ws, hidden)
        return Shown(mine, label, shared) if mine.cells else None

    # --- one mailing
    def left(self, m: Mailing, email: str, why: str) -> None:
        print(f"FAIL   {m.name} to {email}: {why}", file=sys.stderr)
        self.not_delivered = True
        self.left_out += 1

    def pending(self, m: Mailing) -> list[tuple[str, Rights]] | None:
        """Who of ``m`` can be written to, with their rights; None: its owner may not send it, so nobody is. The others
        are said, and dealt with."""
        sender = self.rights(self.mailings.owner(m.owner))
        if isinstance(sender, str):
            if self.mailings.passed(m.owner):
                sender = mailings.PASSED_ON
            self.left(m, "everyone", f"{m.owner.shown}, who sends it, {sender}")
            return None
        shown = self.opened(m, sender)
        why = "its sender cannot open it any more" if shown is None else mailings.may_send(sender.person, m.to, shown.shared)
        if why:
            self.left(m, "everyone", why)
            return None
        allowed, out = self.channels.sends_dashboards(), []
        for email in m.to:
            if email in m.done and self.test_to is None:
                continue
            if email.startswith(mailings.CHANNEL):
                with spoken(mailed()):
                    posted = self.test_to is not None or self.post(m, email, sender, shown)
                if not posted:
                    self.unposted.add(m.id)
                continue
            if allowed is None:
                self.left(m, email, f"{CHANNELS_FILE} has no `people` any more")
                self.deal(m, email)
                continue
            try:
                allowed.allowed(email)
                who: Rights | str = self.rights(self.mailings.known(email))
            except ValueError as e:
                who = str(e)
            if isinstance(who, str):
                self.left(m, email, who)
                self.deal(m, email)
            else:
                out.append((email, who))
        return out

    def post(self, m: Mailing, to: str, sender: Rights, shown: Shown) -> bool:
        """Post the dashboard's link to a channel. False: to be tried again."""
        name = to.removeprefix(mailings.CHANNEL)
        why = ("" if name in self.channels.posts_to() else f"{CHANNELS_FILE} does not list it under `dashboards`") or (
            "" if kept_dashboards.open_to_all(shown.dashboard, self.ws.reports) else "its reports are not for everyone on the board")
        if why:
            self.left(m, f"the channel {name!r}", why)
            self.deal(m, to)
            return True
        by = tr("Shared by {owner}", owner=sender.person.shown) + (
            "" if m.when.every is mailings.Every.ONCE else f", {m.when.text()}")
        message = DashboardPost("dashboard", "", shown.dashboard.name, "", (), link=self.link(shown), note="\n".join(
            x for x in (" ".join(shown.dashboard.description.split()), f"{by}. " + tr("Each person sees what their own rights allow.")) if x))
        if self.dry_run:
            print(f"would post to {name}: {message.subject()}")
            print("".join(f"    {line}\n" for line in message.text().splitlines()), end="")
            return True
        if not self.mailings.wanted(m, to):
            return True
        self.trying(m, to)
        about = {**_about(m, message.title), "channel": "command", "format": self.channels.entries[name]["type"]}
        audit.write("send", **about)
        try:
            self.channels.deliver(name, message)
        except DeliveryError as e:
            audit.write("send", "failed", reason="delivery", **about)
            print(f"FAIL   {e}", file=sys.stderr)
            self.not_delivered = True
            return False
        print(f"sent   {name}: {message.subject()}")
        self.deal(m, to)
        return True

    def trying(self, m: Mailing, *to: str) -> None:
        if m.id not in self.tried and self.notes:
            self.mailings.trying(m, self.now)
        self.tried.setdefault(m.id, set()).update(to)

    def link(self, shown: Shown) -> str | None:
        url = self.channels.url
        return f"{url.rstrip('/')}/dashboard?{urlencode({'dashboard': shown.label})}" if url else None

    def deal(self, m: Mailing, email: str) -> None:
        if self.notes:
            self.mailings.dealt_with(m, email)

    def message(self, m: Mailing, email: str, who: Rights, read: Reads) -> DashboardMail | str | None:
        """What ``email`` is sent; the reason when there is nothing to send; None when their queries failed."""
        shown = self.opened(m, who)
        if shown is None:
            return "it shows them nothing, or is not shared any more"
        found = panels(shown.dashboard, self.ws, who.values, read)
        failed = [p.title for p in found if p.failed]
        if failed:
            self.query_failed = True
            print(f"FAIL   {m.name} to {email}: could not be read: {', '.join(failed)}", file=sys.stderr)
        if len(failed) == len(found):
            return None
        d, mine = shown.dashboard, email == (m.owner.email or "").lower()
        why = (tr("You asked for this dashboard to be sent to you, {when}.", when=m.when.text()) if mine else
               tr("{owner} asked for this dashboard to be sent to you, {when}.", owner=m.owner.shown, when=m.when.text()))
        return DashboardMail("dashboard", "", d.name, "", (), to=self.test_to or email, test_for=email if self.test_to else "",
                             link=self.link(shown),
                             description=d.description, why=why, repeats=m.when.every is not mailings.Every.ONCE,
                             panels=tuple(found))

    def one(self, m: Mailing, people: Iterable[tuple[str, Rights]]) -> bool:
        """Write to ``people``; whether everyone is dealt with."""
        read, whole = Reads(), True
        for email, who in people:
            if self.in_a_row >= FAILURES_IN_A_ROW:
                return False
            self.trying(m, email)
            try:
                with spoken(mailed()):
                    whole &= self.write(m, email, who, read)
            except (store.StoreError, audit.AuditError):
                raise
            except Exception as e:  # noqa: BLE001 — whatever it is, it is this message's: the others still leave
                self.broke(f"{m.name} to {email}", e)
                whole = False
        return whole

    def write(self, m: Mailing, email: str, who: Rights, read: Reads) -> bool:
        """Compute what ``email`` gets, and send it; whether they are dealt with."""
        with logs.context(sub=who.person.subject, email=who.person.email):
            message = self.message(m, email, who, read)
        if message is None:
            return False
        if isinstance(message, str):
            self.left(m, email, message)
        elif self.notes and not self.mailings.wanted(m, email):
            return True  # stopped while the queries ran, or taken over by another run
        elif not self.still_theirs(email, who):
            self.left(m, email, "this address stopped being theirs while the queries ran")
        elif not self.recorded(m, who, message):
            return False
        self.deal(m, email)
        return True

    def still_theirs(self, email: str, who: Rights) -> bool:
        """What was computed for ``who`` is for them alone, and ``email`` can pass to another account during a long run."""
        now = self.mailings.known(email)
        return now is not None and (now.person.issuer, now.person.subject) == (who.person.issuer, who.person.subject)

    def recorded(self, m: Mailing, who: Rights, message: DashboardMail) -> bool:
        """Deliver ``message`` once the audit trail has it, a line for each query of each report in it: ``AuditError``, and nothing is sent,
        when it cannot be written."""
        if self.dry_run or not audit.active():
            return self.deliver(message)
        to = {"email": message.to} if message.test_for else {
            "sub": who.person.subject, "tid": who.known.reader.tenant or None, "email": message.to}
        about = {**to, **_about(m, message.title), "view": "Dashboard", "format": "email"}
        read = [{"report": p.report, "rows": rows, "run_id": run} for p in message.panels if p.report for run, rows in p.runs]
        for known in read or [{}]:
            audit.write("send", channel="command", **about, **known)
        if self.deliver(message):
            return True
        audit.write("send", "failed", reason="delivery", channel="command", **about)
        return False

    def broke(self, what: str, e: Exception) -> None:
        """An error nobody foresaw: where it was, not its text, which can hold a value of someone's rows."""
        at = traceback.extract_tb(e.__traceback__)[-1]
        print(f"FAIL   {what}: {type(e).__name__} at {Path(at.filename).name}:{at.lineno}", file=sys.stderr)
        self.query_failed = True

    def deliver(self, message: DashboardMail) -> bool:
        if self.dry_run:
            print(f"would send to {message.to}: {message.subject()}")
            print("".join(f"    {line}\n" for line in message.text().splitlines()), end="")
            return True
        try:
            self.channels.deliver(self.channels.send_with, message)
        except DeliveryError as e:
            print(f"FAIL   {message.test_for or message.to}: {e}", file=sys.stderr)
            self.not_delivered = True
            self.in_a_row = 0 if isinstance(e, AddressRefused) else self.in_a_row + 1
            if self.in_a_row >= FAILURES_IN_A_ROW:
                print(f"FAIL   {self.in_a_row} failures in a row: the rest waits for the next run", file=sys.stderr)
            return False
        self.in_a_row = 0
        print(f"sent   {message.to}: {message.subject()}")
        return True

    # --- the whole run
    def all(self) -> int:
        taken = self.take()
        try:
            self.send(taken)
        finally:
            if self.notes:
                for m in taken.values():
                    self.mailings.release(m)  # what is finished is not claimed any more: nothing changes for it
        self.tell()
        return (BOTH if self.query_failed and self.not_delivered else QUERY_FAILED if self.query_failed else
                NOT_DELIVERED if self.not_delivered else 0)

    def take(self) -> dict[str, Mailing]:
        if self.test_to is not None:
            return {m.id: m for m in self.mailings.everything()}
        # Those tried the longest ago first: one that always fails, and stops the run, does not keep the others waiting.
        due = sorted(self.mailings.due(self.now), key=lambda m: (m.last_tried is not None, m.last_tried or m.due, m.due))
        if self.dry_run:
            return {m.id: m for m in due}
        return {m.id: mine for m in due if (mine := self.mailings.claim(m)) is not None}

    def send(self, taken: Mapping[str, Mailing]) -> None:
        todo: dict[str, list[tuple[str, Rights]] | None] = {}
        for id, m in taken.items():
            try:
                todo[id] = self.pending(m)
            except (store.StoreError, audit.AuditError):
                raise
            except Exception as e:  # noqa: BLE001 — as in ``one``: the other mailings still leave
                self.broke(m.name, e)
                self.trying(m, *m.to)
                todo[id] = []
                self.unposted.add(id)
        turn = self.turn(todo)
        for id, those in todo.items():
            self.finish(taken[id], those, turn)

    def turn(self, todo: Mapping[str, list[tuple[str, Rights]] | None]) -> frozenset[str]:
        """Who is written to in this run: `max_people` of them, those of the mailings tried the longest ago first."""
        people = self.channels.sends_dashboards()
        everyone = list(dict.fromkeys(email for those in todo.values() for email, _ in those or ()))
        most = people.max_people if people else 0
        self.waiting = len(everyone[most:])
        if self.waiting:
            print(f"FAIL   {len(everyone)} people to write to, more than `max_people` ({most}): {self.waiting} wait for the next "
                  "run", file=sys.stderr)
            self.not_delivered = True
        return frozenset(everyone[:most])

    def finish(self, m: Mailing, those: list[tuple[str, Rights]] | None, turn: Collection[str]) -> None:
        """Write to those of ``m`` whose turn it is, and note what is left of it. ``those`` None: nobody is to be."""
        later = {email for email, _ in those or () if email not in turn}
        whole = self.one(m, [(e, who) for e, who in those or () if e in turn]) and m.id not in self.unposted
        if not self.notes:
            return
        tried = self.tried.get(m.id, set())
        if not whole and tried and m.tried and self.now - m.tried > mailings.GIVE_UP:
            now = self.found(m.id)
            left = [e for e in now.to if e not in now.done] if now else []
            missing = [e for e in left if e in tried]
            later = set(left) - tried
            print(f"FAIL   {m.name}: given up for this time, {len(missing)} people were not written to", file=sys.stderr)
            self.left_out += len(missing)
            for email in missing:
                self.deal(m, email)
            whole = True
        if whole and later:
            self.mailings.next_people(m)
        elif whole:
            self.mailings.finish(m, self.now)

    def found(self, id: str) -> Mailing | None:
        return next((m for m in self.mailings.everything() if m.id == id), None)

    def tell(self) -> None:
        """How many were left out or wait, to `operations`: not who."""
        said = [f"{self.left_out} people were not written to"] if self.left_out else []
        said += [f"{self.waiting} people wait for the next run, as there are more than `max_people`"] if self.waiting else []
        if not said or self.channels.operations is None or not self.notes:
            return
        message = Message("failure", "", "dashboards sent by email", "", (Line("start", None, "", ""),),
                          error=f"{'; '.join(said)}: see the output of `yamlboard send`")
        try:
            self.channels.deliver(self.channels.operations, message)
        except DeliveryError as e:
            print(f"FAIL   {e}", file=sys.stderr)


def main(args: argparse.Namespace) -> int:
    for option in ("store", "datasources", "channels", "send_people_to", "audit"):
        given = getattr(args, option)  # as `yamlboard alert`: a script's variable that is not set is not "left out"
        if given is not None and not given.strip():
            return _error(f"--{option.replace('_', '-')} is empty: nothing was sent")
    try:
        if args.log_dir:
            os.environ["YAMLBOARD_LOG_DIR"] = args.log_dir
        logs.setup("yamlboard-send.log", stderr=False)
        audit.start(args.audit)
        return _run(args)
    except (Stop, logs.LogDirError, audit.AuditError) as e:
        return _error(redact(str(e)))


def _error(message: str) -> int:
    print(f"error  {message}", file=sys.stderr)
    return QUERY_FAILED


def _run(args: argparse.Namespace) -> int:
    folder = Path(args.reports)
    url = (args.store or os.environ.get("YAMLBOARD_STORE", "")).strip()
    if not folder.is_dir():
        raise Stop(f"{folder} is not a folder")
    if not url:
        raise Stop("give the board's storage: --store URL, or $YAMLBOARD_STORE")
    from yamlboard import mailings_pg, store_pg

    try:
        found = channels.load(args.channels or folder / CHANNELS_FILE)
        test_to = channels.address(args.send_people_to) if args.send_people_to else None
        if problems := [p for p in found.problems() if p.startswith(("people:", "dashboards:"))]:
            raise Stop(problems[0])
        rules = access.load(folder)
        ws = Workspace.open(folder, args.datasources)
        kept = store_pg.PostgresStore(url)
    except (ValueError, OSError) as e:
        raise Stop(str(e)) from None
    if found.sends_dashboards() is None and not found.posts_to():
        raise Stop(f"{CHANNELS_FILE} has neither `people` nor `dashboards`: this board sends no dashboard")
    if rules is None:
        raise Stop(f"{folder} has no {access.ACCESS_FILE}: without sign-in nobody's rights are known")
    for error in ws.errors.values():
        print(f"warn   {redact(error)}", file=sys.stderr)
    try:
        kept.prepare()
        return Run(ws, rules, found, folder, kept, mailings_pg.PostgresMailings(kept), mailings.clock(), args.dry_run,
                   test_to).all()
    except store.StoreError as e:
        raise Stop(f"the storage: {getattr(e, 'why', e)}") from None
    finally:
        kept.close()
