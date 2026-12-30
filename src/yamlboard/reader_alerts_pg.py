"""The alerts of ``reader_alerts.py`` in the PostgreSQL storage, for the board (``ReaderAlerts``) and for ``yamlboard
alert``. As ``mailings_pg``, they use the store's connections and its handling of failures."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Row

from yamlboard import reader_alerts, store
from yamlboard.mailings_pg import CLAIM
from yamlboard.reader_alerts import Kept, Unchecked
from yamlboard.store import Person
from yamlboard.store_pg import PostgresStore

_SELECT = """SELECT a.id, a.report_id, a.name, a.doc::text AS doc, a.told::text AS told, a.unchecked::text AS unchecked, a.version, p.issuer, p.subject,
  p.email, p.name AS person FROM yamlboard_alerts a JOIN yamlboard_people p ON p.id = a.person_id"""


def _kept(r: Row) -> Kept:
    return Kept(str(r.id), Person(r.issuer, r.subject, r.email or None, r.person), r.report_id, r.name, r.doc,
                json.loads(r.told), r.version, Unchecked(**json.loads(r.unchecked)) if r.unchecked else None)


class PostgresAlerts:
    """For ``yamlboard alert``, one a run: an alert it claims is its own while it writes to its person."""

    def __init__(self, kept: PostgresStore) -> None:
        self._store, self._run = kept, str(uuid.uuid4())

    # --- the board
    def mine(self, who: Person) -> list[Kept]:
        with self._store._work() as conn:
            return [_kept(r) for r in conn.execute(text(
                f"{_SELECT} WHERE p.issuer = :iss AND p.subject = :sub ORDER BY a.created_at, a.id"),
                {"iss": who.issuer, "sub": who.subject})]

    def add(self, who: Person, report: str, name: str, doc: str) -> Kept:
        store.checked_state(report, doc)
        id = str(uuid.uuid4())
        with self._store._work() as conn:
            me = self._store._person(conn, who, alone=True)
            self._store._room(conn, "yamlboard_alerts WHERE person_id", me, reader_alerts.MAX_ALERTS, "alerts")
            conn.execute(text("INSERT INTO yamlboard_alerts (id, person_id, report_id, name, doc) VALUES "
                              "(:id, :me, :report, :name, CAST(:doc AS json))"),
                         {"id": id, "me": me, "report": report, "name": store.label(name, "Alert"), "doc": doc})
            return _kept(conn.execute(text(f"{_SELECT} WHERE a.id = :id"), {"id": id}).one())

    def remove(self, who: Person, id: str) -> None:
        with self._store._work() as conn:
            conn.execute(text("DELETE FROM yamlboard_alerts WHERE id = :id AND person_id = :me"),
                         {"id": store.valid_id(id), "me": self._store._person(conn, who)})

    # --- `yamlboard alert`
    def everything(self) -> list[Kept]:
        """Person by person, those written to the longest ago first: when they are too many for one run, each has a turn."""
        with self._store._work() as conn:
            return [_kept(r) for r in conn.execute(text(
                f"{_SELECT} ORDER BY max(a.tried_at) OVER (PARTITION BY a.person_id) NULLS FIRST, "
                "min(a.created_at) OVER (PARTITION BY a.person_id), a.person_id, a.created_at, a.id"))]

    def claim(self, a: Kept) -> bool:
        """Before a message: False when it was deleted, or when another run told its person since ``a`` was read, or is
        about to."""
        return self._change("SET claimed_by = :run, claimed_at = now(), tried_at = now()", a,
                            f"(claimed_at IS NULL OR claimed_at < now() - interval '{CLAIM}')")

    def release(self, a: Kept) -> None:
        self._change("SET claimed_by = NULL, claimed_at = NULL", a, "claimed_by = :run")

    def tell(self, a: Kept, told: Mapping[str, Any]) -> None:
        """What its person knows from now on."""
        self._change("SET told = CAST(:told AS json), version = version + 1, claimed_by = NULL, claimed_at = NULL", a,
                     "(claimed_by = :run OR claimed_by IS NULL)", told=json.dumps(told, ensure_ascii=False))

    def note(self, a: Kept, unchecked: Unchecked | None) -> None:
        """Why it is not checked, or that it is again. Not a new version: a message about it can still follow."""
        self._change("SET unchecked = CAST(:unchecked AS json)", a, "true", unchecked=unchecked and unchecked.dump())

    def mailed(self, a: Kept, unchecked: Unchecked) -> None:
        """Its person knows that it is not checked."""
        self._change("SET unchecked = CAST(:unchecked AS json), version = version + 1, claimed_by = NULL, claimed_at = NULL",
                     a, "(claimed_by = :run OR claimed_by IS NULL)", unchecked=unchecked.dump())

    def _change(self, change: str, a: Kept, only: str, **binds: object) -> bool:
        with self._store._work() as conn:
            return bool(conn.execute(text(f"UPDATE yamlboard_alerts {change} WHERE id = :id AND version = :version AND {only}"),
                                     {"id": a.id, "version": a.version, **({"run": self._run} if ":run" in change + only else {}),
                                      **binds}).rowcount)
