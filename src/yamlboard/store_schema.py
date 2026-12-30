"""The tables of the PostgreSQL storage, and the numbered steps that make them (docs/design/storage.md, "Migrations").

A step adds: replicas of the version before keep running on the new tables. What that version still uses is removed
one release later, by a step whose ``compatible_from`` leaves it out.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Connection

LOCK = 0x79616D6C_0001  # an advisory lock is a number: "yaml", then what it is for
TABLES = ("yamlboard_schema", "yamlboard_people", "yamlboard_report_states", "yamlboard_dashboards",
          "yamlboard_worklist")


@dataclass(frozen=True)
class Step:
    version: int
    compatible_from: int  # the oldest version whose code can use the tables once this step is done
    up: tuple[str, ...]
    down: tuple[str, ...]
    deletes: str  # by its ``down``, in words


# json, not jsonb: it keeps the text as it was, keys in order, and takes "\u0000" (measured on PostgreSQL 16.16).
STEPS = (
    Step(1, 1, up=(
        """CREATE TABLE yamlboard_schema (
             only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
             version integer NOT NULL,
             compatible_from integer NOT NULL,
             applied_at timestamptz NOT NULL DEFAULT now(),
             purged_at timestamptz,
             used_at timestamptz,
             back_at timestamptz)""",
        """CREATE TABLE yamlboard_people (
             id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
             issuer text NOT NULL,
             subject text NOT NULL,
             email text NOT NULL DEFAULT '',
             name text NOT NULL DEFAULT '',
             last_report text,
             advanced boolean,
             last_seen timestamptz NOT NULL DEFAULT now(),
             UNIQUE (issuer, subject))""",
        """CREATE TABLE yamlboard_report_states (
             person_id bigint NOT NULL REFERENCES yamlboard_people ON DELETE CASCADE,
             report_id text NOT NULL,
             state json NOT NULL,
             updated_at timestamptz NOT NULL DEFAULT now(),
             PRIMARY KEY (person_id, report_id))""",
        """CREATE TABLE yamlboard_dashboards (
             id uuid PRIMARY KEY,
             owner_id bigint REFERENCES yamlboard_people ON DELETE SET NULL,
             name text NOT NULL,
             reports text[] NOT NULL,
             doc json NOT NULL,
             shared boolean NOT NULL DEFAULT false,
             version integer NOT NULL DEFAULT 1,
             updated_by bigint REFERENCES yamlboard_people ON DELETE SET NULL,
             updated_at timestamptz NOT NULL DEFAULT now())""",
        "CREATE INDEX yamlboard_dashboards_owner ON yamlboard_dashboards (owner_id)",
        "CREATE INDEX yamlboard_dashboards_updated_by ON yamlboard_dashboards (updated_by)",
        """CREATE TABLE yamlboard_worklist (
             id uuid PRIMARY KEY,
             person_id bigint NOT NULL REFERENCES yamlboard_people ON DELETE CASCADE,
             report_id text NOT NULL,
             title text NOT NULL,
             cell json NOT NULL,
             added_at timestamptz NOT NULL DEFAULT clock_timestamp())""",
        "CREATE INDEX yamlboard_worklist_person ON yamlboard_worklist (person_id)",
    ), down=tuple(f"DROP TABLE {t}" for t in reversed(TABLES)),
         deletes="everything: people, their report states, their worklists and all the dashboards made on the board"),
    # What `yamlboard send` needs. `identity` and `signed_in_at` stay empty unless channels.yml has `people`.
    Step(2, 1, up=(
        "ALTER TABLE yamlboard_people ADD COLUMN identity json, ADD COLUMN signed_in_at timestamptz",
        """CREATE TABLE yamlboard_mailings (
             id uuid PRIMARY KEY,
             owner_id bigint NOT NULL REFERENCES yamlboard_people ON DELETE CASCADE,
             dashboard text NOT NULL,
             name text NOT NULL,
             recipients text[] NOT NULL,
             every text NOT NULL,
             at_hour integer NOT NULL,
             on_day integer NOT NULL,
             due_at timestamptz NOT NULL,
             done text[] NOT NULL DEFAULT '{}',
             tried_at timestamptz,
             last_tried_at timestamptz,
             claimed_by uuid,
             claimed_at timestamptz,
             created_at timestamptz NOT NULL DEFAULT now())""",
        "CREATE INDEX yamlboard_mailings_owner ON yamlboard_mailings (owner_id)",
    ), down=("DROP TABLE yamlboard_mailings", "ALTER TABLE yamlboard_people DROP COLUMN identity, DROP COLUMN signed_in_at"),
         deletes="the dashboards to send by email, and what each person's last sign-in said of them"),
    Step(3, 1, up=(
        """CREATE TABLE yamlboard_alerts (
             id uuid PRIMARY KEY,
             person_id bigint NOT NULL REFERENCES yamlboard_people ON DELETE CASCADE,
             report_id text NOT NULL,
             name text NOT NULL,
             doc json NOT NULL,
             told json NOT NULL DEFAULT '{}',
             unchecked json,
             tried_at timestamptz,
             version integer NOT NULL DEFAULT 1,
             claimed_by uuid,
             claimed_at timestamptz,
             created_at timestamptz NOT NULL DEFAULT now())""",
        "CREATE INDEX yamlboard_alerts_person ON yamlboard_alerts (person_id)",
    ), down=("DROP TABLE yamlboard_alerts",), deletes="the alerts that people set on the board"),
    # NULL: UTC, as every hour was before. An older `yamlboard send` still works on it, and takes every hour for UTC's.
    Step(4, 1, up=("ALTER TABLE yamlboard_mailings ADD COLUMN zone text",),
         down=("ALTER TABLE yamlboard_mailings DROP COLUMN zone",),
         deletes="the time zone of each dashboard sent by email: its hour is then UTC's"),
)
LATEST = STEPS[-1].version


@dataclass(frozen=True)
class Installed:
    version: int = 0  # 0: no tables
    compatible_from: int = 0

    def usable_by(self, version: int) -> bool:
        """Whether code whose newest step is ``version`` can work on these tables."""
        return self.compatible_from <= version <= self.version


class SchemaError(Exception):
    """The tables cannot be moved to the version asked for."""


def installed(conn: Connection) -> Installed:
    # Not to_regclass: on a connection that looked before, it went on saying "no table" after a wait for LOCK during
    # which another replica had made it (seen with 8 replicas, PostgreSQL 17). Reading pg_class does not.
    # In the connection's own schema only: further down its search_path are another board's tables.
    if not conn.execute(text("SELECT count(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = "
                             "c.relnamespace WHERE c.relname = 'yamlboard_schema' AND n.nspname = current_schema()"
                             )).scalar():
        return Installed()
    row = conn.execute(text("SELECT version, compatible_from FROM yamlboard_schema")).one()
    return Installed(row.version, row.compatible_from)


def _locked(conn: Connection) -> Installed:
    """What is installed, once no other migration runs: replicas starting together wait for one another here. The
    lock goes with the transaction, which the caller opened."""
    conn.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": LOCK})
    return installed(conn)


def upgrade(conn: Connection, steps: Sequence[Step] = STEPS) -> list[int]:
    """Apply in ``conn``'s transaction the steps that are missing; their versions, none when it was up to date.
    Tables newer than ``steps`` are left as they are: the caller checks ``usable_by``."""
    now = _locked(conn)
    todo = [s for s in steps if s.version > now.version]
    for step in todo:
        for sql in step.up:
            conn.exec_driver_sql(sql)
        conn.execute(text("INSERT INTO yamlboard_schema (version, compatible_from) VALUES (:v, :c) ON CONFLICT "
                          "(only_row) DO UPDATE SET version = :v, compatible_from = :c, applied_at = now()"),
                     {"v": step.version, "c": step.compatible_from})
    return [s.version for s in todo]


def to_undo(now: Installed, to: int, steps: Sequence[Step] = STEPS) -> list[Step]:
    """The steps a downgrade to version ``to`` undoes, the newest first."""
    newest = steps[-1].version
    if now.version > newest:
        raise SchemaError(f"the tables are at version {now.version}, made by a newer yamlboard: this one knows "
                          f"version {newest}. Run the downgrade with the newer one")
    if to not in (0, *(s.version for s in steps)):
        raise SchemaError(f"there is no version {to}: 0 (no tables) to {newest}")
    return [s for s in reversed(steps) if to < s.version <= now.version]


def downgrade(conn: Connection, to: int, steps: Sequence[Step] = STEPS) -> list[int]:
    """Undo in ``conn``'s transaction the steps after version ``to`` (0: every table goes); their versions."""
    undone = to_undo(_locked(conn), to, steps)
    for step in undone:
        for sql in step.down:
            conn.exec_driver_sql(sql)
    if undone and to:
        conn.execute(text("UPDATE yamlboard_schema SET version = :v, compatible_from = :c, applied_at = now()"),
                     {"v": to, "c": next(s.compatible_from for s in steps if s.version == to)})
    return [s.version for s in undone]
