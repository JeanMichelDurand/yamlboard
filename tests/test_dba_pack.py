"""``examples/dba``: the reports against made-up situations on a real server, read with the account of ``setup.sql``.

Each situation has a healthy twin the report must leave alone: an index whose columns are in another order than the
key's, a table that is full, a session that waits for nothing."""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.exc import DBAPIError

from tests.conftest import _required, db_url
from yamlboard import dashboards
from yamlboard import query as q
from yamlboard.engine import Workspace, columns_for, dialect_of, engine_for, run
from yamlboard.settings import restore

PACK = Path(__file__).parents[1] / "examples" / "dba"
FOLDERS = [d for d in ("postgresql", "oracle") if (PACK / d).is_dir()]
PG = PACK / "postgresql"
PASSWORD = "yb_dba_test"


def reports(folder: Path) -> dict:
    ws = Workspace.open(str(folder))
    assert not ws.errors
    return ws.reports


# --- without a server ------------------------------------------------------------

@pytest.mark.parametrize("folder", FOLDERS)
def test_every_report_is_restricted_and_explains_itself(folder):
    found = reports(PACK / folder)
    assert found
    for r in found.values():
        assert r.rights == ["dba"] or r.rights == ("dba",), r.id
        assert r.readme and r.description, r.id


@pytest.mark.parametrize("folder", FOLDERS)
def test_the_dashboard_opens_on_views_the_reports_allow(folder):
    found = reports(PACK / folder)
    boards, errors = dashboards.load_dir(PACK / folder / "dashboards")
    assert boards and not errors
    for board in boards:
        for cell in board.cells:
            assert not cell.error and cell.report in found, cell.title
            _, skipped = restore(json.dumps({"yamlboard_settings": 1, "reports": {cell.report: dict(cell.view)}}), found)
            assert not skipped, cell.title


# --- PostgreSQL --------------------------------------------------------------------

PG_SITUATION = """
create table parent (id int primary key, a int not null, b int not null, unique (a, b));
insert into parent select i, i, i from generate_series(1, 2000) i;

create table fk_none (id int primary key, parent_id int references parent, pad text);
create table fk_ok (id int primary key, parent_id int references parent);
create index fk_ok_i on fk_ok (parent_id);
create table fk_ok_order (a int, b int, c int, constraint fk_ok_order_fk foreign key (a, b) references parent (a, b));
create index fk_ok_order_i on fk_ok_order (b, a, c);
create table fk_late (a int, b int, c int, constraint fk_late_fk foreign key (a, b) references parent (a, b));
create index fk_late_i on fk_late (c, a, b);
create table fk_some (a int, b int, c int, constraint fk_some_fk foreign key (a, b) references parent (a, b));
create index fk_some_i on fk_some (a, c, b);
create table fk_partial (id int, parent_id int constraint fk_partial_fk references parent);
create index fk_partial_i on fk_partial (parent_id) where id > 10;
create table fk_not_null (id int, parent_id int constraint fk_not_null_fk references parent);
create index fk_not_null_i on fk_not_null (parent_id) where parent_id is not null;
create table fk_hash (id int, parent_id int constraint fk_hash_fk references parent);
create index fk_hash_i on fk_hash using hash (parent_id);
create table fk_part (id int, parent_id int constraint fk_part_fk references parent) partition by range (id);
create table fk_part_1 partition of fk_part for values from (0) to (100);
create table fk_part_2 partition of fk_part for values from (100) to (200);
create index fk_part_1_i on fk_part_1 (parent_id);
create table part_parent (id int primary key) partition by range (id);
create table part_parent_1 partition of part_parent for values from (0) to (100);
create table part_parent_2 partition of part_parent for values from (100) to (200);
create table fk_to_part (id int, parent_id int constraint fk_to_part_fk references part_parent);
insert into fk_none select i, i % 2000 + 1, repeat('x', 100) from generate_series(1, 20000) i;

create table ix (id int primary key, a int, b int, c int, t text, u int);
insert into ix select i, i, i % 10, i % 7, 'v' || i, i % 100 from generate_series(1, 5000) i;
create index ix_used on ix (c, b);
create index ix_unused on ix (t);
create index ix_a on ix (a);
create index ix_a_again on ix (a);
create index ix_ab on ix (a, b);
create index ix_a_desc on ix (a desc);
create index ix_a_some on ix (a) where b = 1;
create index ix_b_lower on ix (lower(t));
create unique index ix_unique on ix (t, id);

create table full_table (id bigint, name text, at timestamptz, amount numeric(12, 2), note text)
  with (autovacuum_enabled = off);
insert into full_table select i, 'name ' || i, now(), i * 1.5, case when i % 3 = 0 then 'note ' || i end
  from generate_series(1, 60000) i;
create table bloated (like full_table) with (autovacuum_enabled = off);
insert into bloated select * from full_table;
delete from bloated where id % 10 <> 0;
create table dead (like full_table) with (autovacuum_enabled = off);
insert into dead select * from full_table;
create table moved (id int, v int) with (autovacuum_enabled = off);
insert into moved select i, i from generate_series(1, 10000) i;
create table unseen (id int) with (autovacuum_enabled = off);
insert into unseen select generate_series(1, 500);
"""


def execute(url, *statements: str) -> None:
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    with engine.connect() as con:
        for s in statements:
            con.connection.driver_connection.cursor().execute(s)  # the driver's own: a % in the SQL is a %
    engine.dispose()


def rows(engine, report, **params) -> list[dict]:
    """The report's own rows, by its fields' names, through yamlboard's query builder."""
    cmap = columns_for(engine, report, params)
    n = int(run(engine, q.count(report, dialect_of(engine), params, columns_map=cmap))["n"].iloc[0])
    if not n:
        return []
    df = run(engine, q.detail(report, dialect_of(engine), params, limit=q.MAX_PAGE, columns_map=cmap))
    return df.astype(object).where(df.notna(), None).to_dict("records")


def wait_until(check, seconds: float = 20):
    end = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < end, "the situation did not come up"
        time.sleep(0.1)
    return found


@pytest.fixture(scope="module")
def pg():
    """A database of its own with the situations, and an engine signed in as the pack's account."""
    admin = make_url(db_url("postgres"))
    ours = admin.set(database="yb_dba_pack")
    # the role is the server's: it stays when another database still uses it
    gone = ["drop database if exists yb_dba_pack with (force)",
            "do $$ begin drop role if exists yamlboard_dba; exception when dependent_objects_still_exist then null; end $$"]
    execute(admin, *gone, "create database yb_dba_pack")
    setup = (PG / "setup.sql").read_text("utf-8")
    execute(ours, setup, setup, f"alter role yamlboard_dba password '{PASSWORD}'", PG_SITUATION)  # twice: it can run again
    with pytest.raises(Exception, match="could not create unique index"):
        execute(ours, "create unique index concurrently ix_invalid on ix (u)")
    execute(ours, "vacuum analyze", "update dead set amount = amount + 1 where id % 2 = 0",
            "update moved set v = v + 1", "analyze fk_none")
    execute(ours, "set enable_seqscan = off; select count(*) from ix where c = 3 and b = 2")
    engine = engine_for(ours.set(username="yamlboard_dba", password=PASSWORD).render_as_string(hide_password=False))
    found = reports(PG)
    wait_until(lambda: any(r["table_name"] == "public.moved" and r["changed_rows"] >= 10000
                           for r in rows(engine, found["pg_stale_statistics"])))
    wait_until(lambda: any(r["index_name"] == "ix_used" and r["scans"] for r in rows(engine, found["pg_indexes"])))
    yield engine, found, ours
    engine.dispose()
    execute(admin, *gone)


def loaded(pg) -> bool:
    with create_engine(pg[2]).connect() as con:
        return "pg_stat_statements" in con.execute(text("show shared_preload_libraries")).scalar()


@pytest.mark.db("postgres")
def test_the_account_reads_no_table_and_writes_nothing(pg):
    engine, _, _ = pg
    for sql, why in [("select * from fk_none", "permission denied"), ("create table t (i int)", "read-only|permission denied"),
                     ("select * from pg_statistic", "permission denied")]:
        with engine.connect() as con, pytest.raises(Exception, match=why):
            con.execute(text(sql))


@pytest.mark.db("postgres")
def test_every_report_opens_with_the_packs_account(pg):
    engine, found, _ = pg
    for r in found.values():
        if r.id == "pg_statements" and not loaded(pg):
            continue  # its own test says so
        if r.id == "pg_bloat_measured":
            continue  # its own test: it needs an extension setup.sql does not create
        run(engine, q.default_view(r, dialect_of(engine), {}, columns_map=columns_for(engine, r, {})))


@pytest.mark.db("postgres")
def test_foreign_keys_without_an_index(pg):
    engine, found, _ = pg
    got = {r["foreign_key"] + "@" + r["table_name"]: r for r in rows(engine, found["pg_fk_without_index"])}
    assert {k: r["finding"] for k, r in got.items()} == {
        "fk_none_parent_id_fkey@public.fk_none": "No index",
        "fk_late_fk@public.fk_late": "No index",
        "fk_some_fk@public.fk_some": "Index on some of its columns",
        "fk_partial_fk@public.fk_partial": "Partial index only",
        "fk_part_fk@public.fk_part_2": "No index",
        "fk_to_part_fk@public.fk_to_part": "No index"}
    first = got["fk_none_parent_id_fkey@public.fk_none"]
    assert first["size_rank"] == 1 and first["table_mb"] > 2 and first["table_rows"] == 20000
    assert first["index_to_consider"] == "create index concurrently on public.fk_none (parent_id)"
    assert got["fk_late_fk@public.fk_late"]["key_columns"] == "a, b"


@pytest.mark.db("postgres")
def test_indexes(pg):
    engine, found, _ = pg
    got = {r["index_name"]: r for r in rows(engine, found["pg_indexes"])}
    finding = {k: got[k]["finding"] for k in got if k.startswith("ix")}
    assert finding == {
        "ix_pkey": "Nothing found", "ix_used": "Nothing found", "ix_unique": "Nothing found",
        "ix_unused": "Redundant",  # t is the first column of ix_unique (t, id)
        "ix_a": "Redundant", "ix_a_again": "Duplicate", "ix_ab": "Unused",
        "ix_a_desc": "Unused", "ix_a_some": "Redundant", "ix_b_lower": "Unused", "ix_invalid": "Invalid"}
    assert got["ix_a_again"]["covered_by"] == "ix_a" and got["ix_a"]["covered_by"] == "ix_ab"
    assert got["ix_used"]["scans"] >= 1
    assert got["fk_ok_i"]["backs_foreign_key"] and not got["ix_ab"]["backs_foreign_key"]


@pytest.mark.db("postgres")
def test_dead_rows_bloat_and_statistics(pg):
    engine, found, _ = pg
    dead = {r["table_name"]: r for r in rows(engine, found["pg_vacuum"])}
    assert dead["public.dead"]["finding"] == "Due, autovacuum is off" and dead["public.dead"]["dead_rows"] == 30000
    assert dead["public.full_table"]["finding"] == "Autovacuum is off" and dead["public.ix"]["finding"] == "Nothing found"
    bloat = {r["table_name"]: r for r in rows(engine, found["pg_bloat_estimate"])}
    assert 80 < bloat["public.bloated"]["wasted_percent"] < 95
    for healthy in ("full_table", "fk_none", "ix", "parent"):
        assert bloat[f"public.{healthy}"]["wasted_percent"] < 15, healthy
    stale = {r["table_name"]: r["finding"] for r in rows(engine, found["pg_stale_statistics"])}
    assert stale["public.moved"] == "Out of date" and stale["public.full_table"] == "Nothing found"


@pytest.mark.db("postgres")
def test_measured_bloat_agrees_with_the_estimate(pg):
    engine, found, ours = pg
    execute(ours, "create extension if not exists pgstattuple")
    [r] = rows(engine, found["pg_bloat_measured"], table_name="public.bloated")
    assert 80 < r["free_percent"] < 95 and r["live_rows"] == 6000
    [r] = rows(engine, found["pg_bloat_measured"], table_name="public.full_table")
    assert r["free_percent"] < 5


@pytest.mark.db("postgres")
def test_who_blocks_whom(pg):
    """Ana holds row 1; Bo holds row 2 and waits for Ana; Cy waits for Bo; Di wants the whole table. The other reports
    answer while a table is locked."""
    engine, found, ours = pg
    admin = create_engine(ours)
    cons = {n: admin.connect() for n in ("ana", "bo", "cy", "di")}
    pids = {n: c.execute(text("select pg_backend_pid()")).scalar() for n, c in cons.items()}
    threads = []

    def later(name: str, sql: str) -> None:
        def go():
            with contextlib.suppress(DBAPIError):  # cancelled at the end of the test
                cons[name].execute(text(sql))
        threads.append(threading.Thread(target=go))
        threads[-1].start()

    def seen(n: int):
        got = rows(engine, found["pg_locks"])
        return got if len({r["blocked_pid"] for r in got}) == n else None
    try:
        assert rows(engine, found["pg_locks"]) == []
        cons["ana"].execute(text("update parent set b = b where id = 1"))
        cons["bo"].execute(text("update parent set b = b where id = 2"))
        later("bo", "update parent set b = b where id = 1")
        wait_until(lambda: seen(1))
        later("cy", "update parent set b = b where id = 2")
        two = wait_until(lambda: seen(2))
        assert {r["blocked_pid"]: r["blocked_role"] for r in two} == {pids["bo"]: "Blocks and waits", pids["cy"]: "Waits"}
        later("di", "lock table parent in access exclusive mode")
        got = wait_until(lambda: seen(3))
        pairs = {(r["blocker_pid"], r["blocked_pid"]): r for r in got}
        chain = pairs[pids["ana"], pids["bo"]], pairs[pids["bo"], pids["cy"]]
        assert [r["blocker_role"] for r in chain] == ["First blocker", "Blocks and waits"]
        assert chain[0]["blocker_state"] == "idle in transaction"
        assert all(r["object_name"] == "public.parent" and r["lock_on"] == "Row" and r["mode_held"] == "ExclusiveLock"
                   for r in chain)
        table = pairs[pids["ana"], pids["di"]]
        assert (table["lock_on"], table["object_name"], table["mode_wanted"]) == ("Table or index", "public.parent", "AccessExclusiveLock")
        assert "RowExclusiveLock" in table["mode_held"] and "where id = 1" in chain[0]["blocked_sql"]
        edges = run(engine, q.graph_edges(found["pg_locks"], dialect_of(engine), {},
                                          columns_map=columns_for(engine, found["pg_locks"], {})))
        assert len(edges) == len(pairs)
        sessions = {r["pid"]: r["activity"] for r in rows(engine, found["pg_sessions"])}
        assert [sessions[pids[n]] for n in ("ana", "bo", "di")] == ["Idle in transaction"] + ["Waiting for a lock"] * 2
        open_now = {r["holder"].split()[0] for r in rows(engine, found["pg_long_transactions"])}
        assert {str(pids["ana"]), str(pids["bo"])} <= open_now

        cons["ana"].rollback()  # Bo, then Cy, then Di go on: Di now holds the whole table
        threads[0].join(20)
        cons["bo"].rollback()
        threads[1].join(20)
        cons["cy"].rollback()
        threads[2].join(20)
        assert rows(engine, found["pg_locks"]) == []
        for r in found.values():  # lock_timeout is 2 s: a report that needs the table's lock would fail
            if r.id not in ("pg_statements", "pg_bloat_measured"):
                assert rows(engine, r) or r.id in ("pg_locks", "pg_replication_slots"), r.id
    finally:
        execute(ours, "select pg_terminate_backend(pid) from pg_stat_activity where pid in "
                      f"({', '.join(map(str, pids.values()))})")
        for t in threads:
            t.join(20)
        for c in cons.values():
            c.invalidate()
        admin.dispose()


@pytest.mark.db("postgres")
def test_what_holds_vacuum_back_and_the_size_of_things(pg):
    engine, found, ours = pg
    execute(ours, "select pg_create_physical_replication_slot('yb_dba_slot', true)")
    try:
        [slot] = rows(engine, found["pg_replication_slots"])
        assert slot["slot_name"] == "yb_dba_slot" and slot["in_use"] == "Not in use" and slot["kept_mb"] is not None
    finally:
        execute(ours, "select pg_drop_replication_slot('yb_dba_slot')")
    sizes = rows(engine, found["pg_largest_objects"])
    kinds = {r["object_name"]: r["kind"] for r in sizes}
    assert kinds["public.full_table"] == "Table" and kinds["public.ix_ab"] == "Index"
    assert {r["object_name"]: r["table_name"] for r in sizes}["public.ix_ab"] == "public.ix"
    dbs = {r["database_name"]: r for r in rows(engine, found["pg_databases"])}
    assert dbs["yb_dba_pack"]["size_mb"] > 10 and 0 <= dbs["yb_dba_pack"]["cache_hit_percent"] <= 100
    ages = rows(engine, found["pg_wraparound"])
    assert {"Database", "Table"} == {r["kind"] for r in ages} and max(r["percent_of_limit"] for r in ages) < 1


@pytest.mark.db("postgres")
def test_heaviest_statements(pg):
    engine, found, ours = pg
    if not loaded(pg):
        why = "the server does not load pg_stat_statements (shared_preload_libraries)"
        pytest.fail(why) if "postgres" in _required() else pytest.skip(why)
    execute(ours, "select pg_sleep(0.6)")
    got = [r for r in rows(engine, found["pg_statements"]) if re.search(r"pg_sleep", r["sql_text"])]
    assert got and got[0]["total_seconds"] >= 0.6 and got[0]["calls"] >= 1
    assert "CPU" not in " ".join(f.title for f in found["pg_statements"].fields)
