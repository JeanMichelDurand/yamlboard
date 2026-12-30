"""The mailings of ``mailings.py`` in the PostgreSQL storage, for the board (``Mailings``) and for ``yamlboard send``.

They use the store's connections and its handling of failures (``store_pg.PostgresStore``): the same pause, the same
words for a reader.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Row

from yamlboard import access, mailings, store
from yamlboard.mailings import Every, Known, Mailing, When
from yamlboard.store import Person
from yamlboard.store_pg import PostgresStore

CLAIM = "1 hour"  # a run that died lets go of what it was sending after as long; one that goes on renews its claim
ADDRESS = 0x79616D6C  # the first number of the advisory locks on an address: "yaml"
_OTHERS = "id <> :id AND lower(identity->>'email') = :email"
_FIELDS = """m.id, m.dashboard, m.name, m.recipients, m.every, m.at_hour, m.on_day, m.zone, m.done,
  m.due_at AT TIME ZONE 'UTC' AS due, m.tried_at AT TIME ZONE 'UTC' AS tried,
  m.last_tried_at AT TIME ZONE 'UTC' AS last_tried, p.issuer, p.subject, p.email, p.name AS person"""
_FROM = "FROM yamlboard_mailings m JOIN yamlboard_people p ON p.id = m.owner_id"


def _mailing(r: Row) -> Mailing:
    return Mailing(str(r.id), Person(r.issuer, r.subject, r.email or None, r.person), r.dashboard, r.name,
                   tuple(r.recipients), When(Every(r.every), r.at_hour, r.on_day, r.zone), r.due, tuple(r.done), r.tried, r.last_tried)


def _known(r: Row) -> Known:
    reader = mailings.load_reader(r.identity)
    return Known(Person(r.issuer, r.subject, reader.email, r.name), reader, r.signed_in)


class PostgresMailings:
    """For ``yamlboard send``, one a run: what it claims is its own until another run takes it over (``CLAIM``)."""

    def __init__(self, kept: PostgresStore) -> None:
        self._store, self._run = kept, str(uuid.uuid4())

    # --- the board
    def signed_in(self, who: Person, reader: access.Reader, at: datetime) -> None:
        """Unless a later sign-in is known: another browser, still open on an older one, would bring back rights taken since.

        An address belongs to the last account that signed in with it. The others lose what their sign-in said, and keep the
        date from which a new one counts: so it holds when the last account is deleted (``passed``)."""
        email = (reader.email or "").lower()
        with self._store._work() as conn:
            if email:  # one sign-in at a time for an address: two would each take it from the other, and wait on each other
                conn.execute(text("SELECT pg_advisory_xact_lock(:lock, hashtext(:email))"), {"lock": ADDRESS, "email": email})
            binds = {"id": self._store._person(conn, who), "identity": mailings.dump_reader(reader), "at": at, "email": email}
            later = conn.execute(text(f"SELECT max(signed_in_at) AT TIME ZONE 'UTC' FROM yamlboard_people WHERE {_OTHERS} AND "
                                      "signed_in_at > CAST(:at AS timestamp) AT TIME ZONE 'UTC'"), binds).scalar() if email else None
            noted = conn.execute(text("UPDATE yamlboard_people SET identity = CASE WHEN :passed THEN NULL ELSE CAST(:identity AS json) END, "
                              "signed_in_at = CAST(:since AS timestamp) AT TIME ZONE 'UTC' WHERE id = :id AND "
                              "(signed_in_at IS NULL OR signed_in_at < CAST(:at AS timestamp) AT TIME ZONE 'UTC' OR "
                              "(identity IS NOT NULL AND signed_in_at = CAST(:at AS timestamp) AT TIME ZONE 'UTC'))"),
                         {**binds, "passed": later is not None, "since": later or at}).rowcount
            if email and later is None and noted:
                conn.execute(text("UPDATE yamlboard_people SET identity = NULL, signed_in_at = CAST(:at AS timestamp) AT TIME ZONE "
                                  f"'UTC' WHERE {_OTHERS} AND signed_in_at <= CAST(:at AS timestamp) AT TIME ZONE 'UTC'"), binds)

    def passed(self, who: Person) -> bool:
        """Whether another account signed in with ``who``'s address after them, and they have not signed in since."""
        with self._store._work() as conn:
            return bool(conn.execute(text("SELECT identity IS NULL AND signed_in_at IS NOT NULL FROM yamlboard_people "
                                          "WHERE issuer = :iss AND subject = :sub"),
                                     {"iss": who.issuer, "sub": who.subject}).scalar())

    def sent_by(self, who: Person) -> list[Mailing]:
        return self._list("p.issuer = :iss AND p.subject = :sub", iss=who.issuer, sub=who.subject)

    def sent_to(self, who: Person) -> list[Mailing]:
        if not who.email:
            return []
        return self._list("NOT (p.issuer = :iss AND p.subject = :sub) AND :email = ANY(m.recipients)", iss=who.issuer,
                          sub=who.subject, email=who.email.lower())

    def _list(self, where: str, **binds: object) -> list[Mailing]:
        with self._store._work() as conn:
            return [_mailing(r) for r in conn.execute(
                text(f"SELECT {_FIELDS} {_FROM} WHERE {where} ORDER BY m.name, m.created_at, m.id"), binds)]

    def ask(self, who: Person, dashboard: str, name: str, to: Iterable[str], when: When) -> Mailing:
        found = mailings.checked(who, name, to)
        id = str(uuid.uuid4())
        with self._store._work() as conn:
            me = self._store._person(conn, who, alone=True)
            self._store._room(conn, "yamlboard_mailings WHERE owner_id", me, mailings.MAX_MAILINGS, "dashboards to send")
            conn.execute(text(
                "INSERT INTO yamlboard_mailings (id, owner_id, dashboard, name, recipients, every, at_hour, on_day, zone, due_at) "
                "VALUES (:id, :me, :dashboard, :name, CAST(:to AS text[]), :every, :hour, :day, :zone, "
                "CAST(:due AS timestamp) AT TIME ZONE 'UTC')"),
                {"id": id, "me": me, "dashboard": dashboard, "name": store.label(name, "Dashboard"), "to": list(found),
                 "every": when.every.value, "hour": when.hour, "day": when.day, "zone": when.zone, "due": mailings.first(when)})
            row = conn.execute(text(f"SELECT {_FIELDS} {_FROM} WHERE m.id = :id"), {"id": id}).one()
        self._store._log(who, f"mailing {id} of the dashboard {dashboard} to {len(found)} people is asked for")
        return _mailing(row)

    def stop(self, who: Person, id: str) -> None:
        with self._store._work() as conn:
            me = self._store._person(conn, who)
            binds = {"id": store.valid_id(id), "me": me, "email": (who.email or "").lower()}
            conn.execute(text("DELETE FROM yamlboard_mailings WHERE id = :id AND (owner_id = :me OR recipients = "
                              "ARRAY[CAST(:email AS text)])"), binds)
            conn.execute(text("UPDATE yamlboard_mailings SET recipients = array_remove(recipients, :email), "
                              "done = array_remove(done, :email) "
                              "WHERE id = :id AND owner_id <> :me"), binds)

    # --- `yamlboard send`
    def everything(self) -> list[Mailing]:
        return self._list("true")

    def due(self, now: datetime) -> list[Mailing]:
        return self._list("m.due_at <= CAST(:now AS timestamp) AT TIME ZONE 'UTC'", now=now)

    def claim(self, m: Mailing) -> Mailing | None:
        """``m`` as it is now, for this run alone; None: another run has it, or it is no longer to be sent then."""
        with self._store._work() as conn:
            got = conn.execute(text(
                "UPDATE yamlboard_mailings SET claimed_at = now(), claimed_by = :run WHERE id = :id AND "
                f"due_at = CAST(:due AS timestamp) AT TIME ZONE 'UTC' AND (claimed_at IS NULL OR claimed_at < now() - interval '{CLAIM}')"),
                {"id": m.id, "due": m.due, "run": self._run}).rowcount
            row = conn.execute(text(f"SELECT {_FIELDS} {_FROM} WHERE m.id = :id"), {"id": m.id}).first() if got else None
        return _mailing(row) if row else None

    def _claimed(self, change: str, m: Mailing, **binds: object) -> bool:
        """Change ``m``, if it is still this run's."""
        with self._store._work() as conn:
            return bool(conn.execute(text(f"{change} AND id = :id AND claimed_by = :run"),
                                     {"id": m.id, "run": self._run, **binds}).rowcount)

    def dealt_with(self, m: Mailing, email: str) -> None:
        """``email`` needs no message more for this time, and the claim lasts longer. Even when another run has taken it
        over meanwhile, which then writes to the others only. Not when they left the mailing: their address is not kept."""
        with self._store._work() as conn:
            conn.execute(text("UPDATE yamlboard_mailings SET done = CASE WHEN :email = ANY(recipients) THEN "
                              "array_append(array_remove(done, :email), :email) ELSE array_remove(done, :email) END, "
                              "claimed_at = CASE WHEN claimed_by = :run THEN now() ELSE claimed_at END WHERE id = :id"),
                         {"id": m.id, "email": email, "run": self._run})

    def trying(self, m: Mailing, now: datetime) -> None:
        """Before the first attempt of a run, so that one that kills the run is not first again at the next."""
        self._claimed("UPDATE yamlboard_mailings SET last_tried_at = CAST(:now AS timestamp) AT TIME ZONE 'UTC', tried_at = "
                      "COALESCE(tried_at, CAST(:now AS timestamp) AT TIME ZONE 'UTC') WHERE true", m, now=now)

    def wanted(self, m: Mailing, email: str) -> bool:
        """Nobody stopped it since the run began, and it is still this run's, for longer."""
        return self._claimed("UPDATE yamlboard_mailings SET claimed_at = now() WHERE :email = ANY(recipients) AND NOT "
                             ":email = ANY(done)", m, email=email)

    def release(self, m: Mailing) -> None:
        """Let another run finish it."""
        self._claimed("UPDATE yamlboard_mailings SET claimed_at = NULL, claimed_by = NULL WHERE true", m)

    def next_people(self, m: Mailing) -> None:
        """Those tried until now are dealt with: the others have as long, from their own first attempt."""
        self._claimed("UPDATE yamlboard_mailings SET tried_at = NULL WHERE true", m)

    def finish(self, m: Mailing, now: datetime) -> None:
        """This time is over: the next one, or nothing more."""
        if (after := m.when.next(now)) is None:
            self._claimed("DELETE FROM yamlboard_mailings WHERE true", m)
        else:
            self._claimed("UPDATE yamlboard_mailings SET due_at = CAST(:due AS timestamp) AT TIME ZONE 'UTC', done = '{}', "
                          "tried_at = NULL, claimed_at = NULL, claimed_by = NULL WHERE true", m, due=after)

    def known(self, email: str) -> Known | None:
        """Whose last sign-in has this address: the rights kept came with it. Not the column ``email``, which a visit writes."""
        return self._who("lower(identity->>'email') = :email", email=email.lower())

    def owner(self, who: Person) -> Known | None:
        return self._who("issuer = :iss AND subject = :sub", iss=who.issuer, sub=who.subject)

    def _who(self, where: str, **binds: object) -> Known | None:
        with self._store._work() as conn:
            row = conn.execute(text(
                "SELECT issuer, subject, name, identity::text AS identity, signed_in_at AT TIME ZONE 'UTC' AS signed_in "
                f"FROM yamlboard_people WHERE {where} AND identity IS NOT NULL AND signed_in_at IS NOT NULL "
                "ORDER BY signed_in_at DESC LIMIT 1"), binds).first()
        return _known(row) if row else None
