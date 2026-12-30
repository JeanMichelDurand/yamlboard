"""``examples/dba``: the reports against made-up situations on a real server, read with the account of ``setup.sql``.

Each situation has a healthy twin the report must leave alone: an index whose columns are in another order than the
key's, a table that is full, a session that waits for nothing."""

from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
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
PG, ORA = PACK / "postgresql", PACK / "oracle"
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


@pytest.mark.db("postgres")
def test_setup_goes_on_when_the_owner_may_not_read_the_statistics(pg):
    """A managed service's administrator is no superuser: the account and its grants are made, the view is not."""
    assert pg  # the account exists on the server
    admin = make_url(db_url("postgres"))
    theirs = admin.set(database="yb_dba_managed")
    gone = ["drop database if exists yb_dba_managed with (force)", "drop role if exists yb_dba_admin"]
    execute(admin, *gone, f"create role yb_dba_admin login createrole password '{PASSWORD}'",
            "grant pg_monitor, yamlboard_dba to yb_dba_admin with admin option", "create database yb_dba_managed owner yb_dba_admin")
    execute(theirs, "create extension if not exists pg_stat_statements")
    try:
        execute(theirs.set(username="yb_dba_admin", password=PASSWORD), (PG / "setup.sql").read_text("utf-8"))
        with create_engine(theirs).connect() as con:
            assert con.execute(text("select to_regclass('yamlboard_dba.row_widths')")).scalar() is None
            assert con.execute(text("select has_database_privilege('yamlboard_dba', current_database(), 'connect')")).scalar()
    finally:
        execute(admin, "drop database yb_dba_managed with (force)", "drop owned by yb_dba_admin cascade", "drop role yb_dba_admin")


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


# --- Oracle ------------------------------------------------------------------------

# The folders apart from the base pack, by the views they need on top of setup.sql's.
EXTRAS = {"ora_cpu_history": ["gv_$sysmetric_history"], "ora_active_sessions": ["gv_$active_session_history"],
          "ora_tablespace_growth": ["dba_hist_tbspc_space_usage", "dba_hist_snapshot", "dba_hist_tablespace"]}
PACK_VIEWS = re.compile(r"active_session_history|dba_hist_|dba_advisor_|dba_addm_|sql_monitor|sysmetric|v[$_]*metric|"
                        r"dbms_(workload|addm|sqltune)", re.IGNORECASE)


def without_comments(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


@pytest.mark.skipif("oracle" not in FOLDERS, reason="no Oracle folder")
def test_the_base_pack_reads_nothing_of_the_diagnostics_pack():
    found = reports(ORA)
    assert {r.id for r in found.values() if PACK_VIEWS.search(without_comments(r.sql))} == set(EXTRAS)
    for i in EXTRAS:
        assert Path(found[i].path).parent.name in ("diagnostics_pack", "licence_to_confirm")
        assert re.search("licence", found[i].description, re.IGNORECASE)
    assert not PACK_VIEWS.search(without_comments((ORA / "setup.sql").read_text("utf-8")))
    boards, _ = dashboards.load_dir(ORA / "dashboards")
    assert not {c.report for b in boards for c in b.cells} & set(EXTRAS)


def test_setup_grants_what_the_oracle_reports_read_and_no_more():
    granted = {v.lower().replace("v_$", "v$") for v in
               re.findall(r"grant read on sys\.(\S+) to", without_comments((ORA / "setup.sql").read_text("utf-8")))}
    sql = " ".join(without_comments(r.sql).lower() for r in reports(ORA).values() if r.id not in EXTRAS)
    assert granted == set(re.findall(r"\b(?:g?v\$\w+|dba_\w+)", sql))


# Newer than 19c, as far as we know: CI runs the reports on 23 only, which takes them all.
AFTER_19C = {
    "a boolean": r"\b(true|false|boolean)\b", "if [not] exists": r"\bif\s+(not\s+)?exists\b",
    "a table value constructor": r"\bvalues\s*\(", "a GROUP BY position": r"\bgroup\s+by\s+\d",
    "except, or all with minus or intersect": r"\bexcept\b|\b(minus|intersect)\s+all\b", "filter": r"\bfilter\s*\(",
    "window or qualify": r"\bwindow\s+\w+\s+as\b|\bqualify\b", "bit aggregates": r"\bbit_(and|or|xor)_agg\b",
    "a CDB_ view": r"\bcdb_\w+"}


def newer_than_19c(sql: str) -> list[str]:
    bare = re.sub(r"'[^']*'", "''", without_comments(sql).lower())
    found = [name for name, pattern in AFTER_19C.items() if re.search(pattern, bare)]
    if len(re.findall(r"\bselect\b", bare)) != len(re.findall(r"\bfrom\b", bare)):
        found.append("a select without from")
    # GROUP BY an alias: every column there is written with its table's
    for columns in re.findall(r"\bgroup\s+by\s+([^()]*?)(?:\)|\border\b|\bhaving\b|\bunion\b|$)", bare, re.DOTALL):
        if any(re.fullmatch(r"\s*\w+\s*", c) for c in columns.split(",")):
            found.append("a GROUP BY alias")
    return found


def test_oracle_sql_is_not_newer_than_19c():
    assert {r.id: n for r in reports(ORA).values() if (n := newer_than_19c(r.sql))} == {}
    assert newer_than_19c((ORA / "setup.sql").read_text("utf-8")) == []


@pytest.mark.parametrize("sql", ["select 1", "select a from t where b = true", "select a.x as y, count(*) from a group by y",
                                 "select * from (values (1, 2)) t", "drop table if exists t", "select a.x from a group by 1"])
def test_the_19c_check_sees_newer_sql(sql):
    assert newer_than_19c(sql)


def test_the_oracle_readme_lists_the_views_each_report_reads():
    listed = dict(re.findall(r"^\| `(\S+\.yml)` \| (.*) \|$", (ORA / "README.md").read_text("utf-8"), re.MULTILINE))
    read = {Path(r.path).relative_to(ORA).as_posix(): set(re.findall(r"\b(?:g?v\$\w+|dba_\w+)", without_comments(r.sql).lower()))
            for r in reports(ORA).values()}
    assert {f: set(re.findall(r"`([^`]+)`", v.lower())) for f, v in listed.items()} == read


ORA_SITUATION = """
create table parent (id number primary key, a number not null, b number not null, unique (a, b));
insert into parent select level, level, level from dual connect by level <= 2000;
create table fk_none (id number primary key, parent_id number constraint fk_none_fk references parent, pad varchar2(100));
insert into fk_none select level, mod(level, 2000) + 1, rpad('x', 100, 'x') from dual connect by level <= 20000;
create table fk_ok (id number, parent_id number constraint fk_ok_fk references parent);
create index fk_ok_i on fk_ok (parent_id);
create table fk_order (a number, b number, c number, constraint fk_order_fk foreign key (a, b) references parent (a, b));
create index fk_order_i on fk_order (b, a, c);
create table fk_late (a number, b number, c number, constraint fk_late_fk foreign key (a, b) references parent (a, b));
create index fk_late_i on fk_late (c, a, b);
create table fk_some (a number, b number, c number, constraint fk_some_fk foreign key (a, b) references parent (a, b));
create index fk_some_i on fk_some (a, c, b);
create table fk_unusable (id number, parent_id number constraint fk_unusable_fk references parent);
create index fk_unusable_i on fk_unusable (parent_id) unusable;
create table fk_invisible (id number, parent_id number constraint fk_invisible_fk references parent);
create index fk_invisible_i on fk_invisible (parent_id) invisible;
create table fk_bitmap (id number, parent_id number constraint fk_bitmap_fk references parent);
create bitmap index fk_bitmap_i on fk_bitmap (parent_id);
create table fk_disabled (id number, parent_id number constraint fk_disabled_fk references parent disable);
create table ix (id number primary key, a number, b number, c number, t varchar2(30), a_b number);
insert into ix select level, level, mod(level, 10), mod(level, 7), 'v' || level, level from dual connect by level <= 5000;
create index ix_unused on ix (c, b);
create index ix_a on ix (a);
create index ix_a_again on ix (a) reverse invisible;
create index ix_ab on ix (a, b);
create index ix_a_desc on ix (a desc);
create index ix_lower on ix (lower(t));
create unique index ix_unique on ix (t, id);
create index ix_bad on ix (b) unusable;
create table full_table (id number, name varchar2(60), amount number, note varchar2(60));
insert into full_table select level, 'name ' || level, level * 1.5, 'note of row ' || level from dual connect by level <= 100000;
create table emptied as select * from full_table;
delete from emptied where mod(id, 10) <> 0;
create table moved (id number, v number);
insert into moved select level, level from dual connect by level <= 10000;
create table unseen (id number);
create view broken as select id from moved;
"""


@pytest.fixture(scope="module")
def ora():
    """A schema with the situations, and an engine signed in as the pack's account. SYS has the URL's password, as in CI's
    container (ORACLE_PASSWORD): only SYS can grant the V_$ views."""
    url = make_url(db_url("oracle"))
    sys = url.set(username="sys").update_query_dict({"mode": "SYSDBA"})
    app = url.set(username="yb_dba_app", password=PASSWORD)
    gone = [f"begin execute immediate 'drop user {u} cascade'; exception when others then "
            "if sqlcode <> -1918 then raise; end if; end;" for u in ("yb_dba_app", "yamlboard_dba")]
    setup = without_comments((ORA / "setup.sql").read_text("utf-8")).replace("&password", PASSWORD)
    setup = re.sub(r"^(set|accept) .*$", "", setup, flags=re.MULTILINE)  # sqlplus's own commands
    execute(sys, *gone, *(s for s in map(str.strip, setup.split(";")) if s),
            f'create user yb_dba_app identified by "{PASSWORD}" quota unlimited on users default tablespace users',
            "grant create session, create table, create view to yb_dba_app")
    execute(app, *(s for s in map(str.strip, ORA_SITUATION.split(";")) if s),
            "begin dbms_stats.gather_schema_stats(user); end;", "begin dbms_stats.delete_table_stats(user, 'UNSEEN'); end;",
            "update moved set v = v + 1", "alter table moved rename column id to id2")
    execute(sys, "begin dbms_stats.flush_database_monitoring_info; end;")
    engine = engine_for(url.set(username="yamlboard_dba", password=PASSWORD).render_as_string(hide_password=False))
    yield engine, reports(ORA), sys, app
    engine.dispose()
    execute(sys, *gone)


def of(got: list[dict], key: str) -> dict[str, dict]:
    """The rows of the situations' schema, by a column without its schema."""
    return {r[key].removeprefix("YB_DBA_APP."): r for r in got if "YB_DBA_APP" in str(r.get("table_name", r[key]))}


@pytest.mark.db("oracle")
def test_oracle_the_account_reads_no_table_and_every_report_opens(ora):
    engine, found, _, _ = ora
    for sql in ("select * from yb_dba_app.parent", "select * from gv$active_session_history", "select * from dba_hist_snapshot"):
        with engine.connect() as con, pytest.raises(Exception, match="ORA-(00942|01031|41900)"):
            con.execute(text(sql))
    for r in found.values():
        if r.id not in EXTRAS:
            run(engine, q.default_view(r, dialect_of(engine), {}, columns_map=columns_for(engine, r, {})))


@pytest.mark.db("oracle")
def test_oracle_foreign_keys_without_an_index(ora):
    engine, found, _, _ = ora
    got = {r["foreign_key"]: r for r in of(rows(engine, found["ora_fk_without_index"]), "table_name").values()}
    assert {k: r["finding"] for k, r in got.items()} == {
        "FK_NONE_FK": "No index", "FK_LATE_FK": "No index", "FK_SOME_FK": "Index on some of its columns",
        "FK_UNUSABLE_FK": "Its index is unusable", "FK_INVISIBLE_FK": "Its index is invisible", "FK_BITMAP_FK": "No index"}
    assert got["FK_NONE_FK"]["table_mb"] > 2 and got["FK_NONE_FK"]["table_rows"] == 20000
    assert got["FK_LATE_FK"]["key_columns"] == "A, B"


@pytest.mark.db("oracle")
def test_oracle_indexes(ora):
    engine, found, _, _ = ora
    got = of(rows(engine, found["ora_indexes"]), "index_name")
    assert {k: r["finding"] for k, r in got.items() if k.startswith("IX")} == {
        "IX_UNUSED": "No use recorded", "IX_A": "Redundant", "IX_A_AGAIN": "Duplicate", "IX_AB": "No use recorded",
        "IX_A_DESC": "No use recorded", "IX_LOWER": "No use recorded", "IX_UNIQUE": "Nothing found", "IX_BAD": "Unusable"}
    assert got["IX_A"]["covered_by"] == "IX_AB" and got["IX_A_AGAIN"]["covered_by"] == "IX_A"
    assert got["FK_OK_I"]["backs_foreign_key"] == "Yes" and got["IX_AB"]["backs_foreign_key"] == "No"
    keys = [r for r in got.values() if r["backs_constraint"] == "Yes"]
    assert len(keys) == 4 and {r["finding"] for r in keys} == {"Nothing found"}


@pytest.mark.db("oracle")
def test_oracle_space_and_statistics(ora):
    engine, found, _, _ = ora
    waste = of(rows(engine, found["ora_space_waste"]), "table_name")
    assert waste["EMPTIED"]["wasted_percent"] > 80 and waste["FULL_TABLE"]["wasted_percent"] < 25
    assert waste["FK_NONE"]["wasted_percent"] < 25
    stale = of(rows(engine, found["ora_stale_statistics"]), "table_name")
    assert stale["MOVED"]["finding"] == "Out of date" and stale["MOVED"]["changed_rows"] == 10000
    assert stale["UNSEEN"]["finding"] == "No statistics" and stale["FULL_TABLE"]["finding"] == "Nothing found"
    sizes = of(rows(engine, found["ora_largest_segments"]), "segment_name")
    assert sizes["FULL_TABLE"]["kind"] == "Table" and sizes["IX_AB"]["table_name"] == "YB_DBA_APP.IX"
    spaces = {r["tablespace_name"]: r for r in rows(engine, found["ora_tablespaces"])}
    assert {"USERS", "SYSTEM", "TEMP"} <= set(spaces) and all(0 <= r["used_percent"] <= 100 for r in spaces.values())
    invalid = [r["object_name"] for r in rows(engine, found["ora_invalid_objects"]) if r["schema_name"] == "YB_DBA_APP"]
    assert invalid == ["BROKEN"]


@pytest.mark.db("oracle")
def test_oracle_cpu(ora):
    engine, found, _, app = ora
    parts = {r["used_by"]: r["percent_of_cpu"] for r in rows(engine, found["ora_cpu"])}
    assert set(parts) == {"Database sessions", "Database background", "Other processes", "Idle"}
    assert 95 < sum(parts.values()) < 105 and all(v >= 0 for v in parts.values())

    def heavy():  # the report shows what is still in memory: gone once on 18c (2026-12-30), so run it again then
        execute(app, "declare n number := 0; begin for i in 1 .. 20000000 loop n := n + sqrt(i); end loop; end;")
        return [r for r in rows(engine, found["ora_statements"]) if r["sql_text"].startswith("declare n number")]
    top = wait_until(heavy)
    assert top[0]["cpu_seconds"] > 0.3 and top[0]["cpu_rank"] <= 20
    ratios = {r["ratio"]: r["percent_value"] for r in rows(engine, found["ora_ratios"])}
    assert len(ratios) == 4 and 0 < ratios["Buffer cache hits"] <= 100
    connected = [r["connected_at"] for r in rows(engine, found["ora_sessions"]) if r["user_name"] == "YAMLBOARD_DBA"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assert all(abs((now - pd.Timestamp(c).tz_localize(None)).total_seconds()) < 3600 for c in connected)


@pytest.mark.db("oracle")
def test_oracle_who_blocks_whom(ora):
    """Ana holds row 1; Bo holds row 2 and waits for Ana; Cy waits for Bo. Di adds a row, not committed, and Ed
    wants to lock that table. (On 18c and 21c, deleting a parent row does the same when the foreign key has no index;
    23.26 waits for the child row instead, seen on 2026-12-30.)"""
    engine, found, _, app = ora
    pool = create_engine(app)
    cons = {n: pool.connect() for n in ("ana", "bo", "cy", "di", "ed")}
    sids = {n: int(c.execute(text("select sys_context('userenv', 'sid') from dual")).scalar()) for n, c in cons.items()}
    threads = {}

    def later(name: str, sql: str) -> None:
        def go():
            with contextlib.suppress(DBAPIError):
                cons[name].execute(text(sql))
        threads[name] = threading.Thread(target=go)
        threads[name].start()

    def seen(n: int):
        got = rows(engine, found["ora_locks"])
        return got if len(got) == n else None
    try:
        assert rows(engine, found["ora_locks"]) == []
        cons["ana"].execute(text("update parent set b = b where id = 1"))
        cons["bo"].execute(text("update parent set b = b where id = 2"))
        cons["di"].execute(text("insert into fk_none values (-1, 5, null)"))
        later("bo", "update parent set b = b where id = 1")
        wait_until(lambda: seen(1))
        later("cy", "update parent set b = b where id = 2")
        wait_until(lambda: seen(2))
        later("ed", "lock table fk_none in share mode")
        got = {(r["blocker_sid"], r["blocked_sid"]): r for r in wait_until(lambda: seen(3))}
        assert set(got) == {(sids["ana"], sids["bo"]), (sids["bo"], sids["cy"]), (sids["di"], sids["ed"])}
        first, second, table = (got[sids[a], sids[b]] for a, b in (("ana", "bo"), ("bo", "cy"), ("di", "ed")))
        assert (first["blocker_role"], first["blocked_role"]) == ("First blocker", "Blocks and waits")
        assert (second["blocker_role"], second["blocked_role"]) == ("Blocks and waits", "Waits")
        for r in (first, second):
            assert (r["object_name"], r["lock_on"], r["mode_wanted"], r["mode_held"]) == (
                "YB_DBA_APP.PARENT", "Row", "Exclusive", "Exclusive")
        assert first["blocker_state"] == "Idle in transaction" and "where id = 1" in first["blocked_sql"]
        assert (table["object_name"], table["lock_on"], table["mode_held"]) == ("YB_DBA_APP.FK_NONE", "Table", "Row exclusive")
        assert table["mode_wanted"] == "Share"
        edges = run(engine, q.graph_edges(found["ora_locks"], dialect_of(engine), {},
                                          columns_map=columns_for(engine, found["ora_locks"], {})))
        assert len(edges) == 3
        activity = {r["sid"]: r["activity"] for r in rows(engine, found["ora_sessions"])}
        assert [activity[sids[n]] for n in ("ana", "bo", "ed")] == ["Idle in transaction"] + ["Blocked by a session"] * 2
        open_now = {r["holder"]: r for r in rows(engine, found["ora_long_transactions"])}
        assert any(h.startswith(f"{sids['ana']}@") and r["undo_mb"] is not None for h, r in open_now.items())
    finally:
        for n in ("ana", "di", "bo", "cy", "ed"):  # each one frees the next
            if n in threads:
                threads[n].join(20)
            cons[n].rollback()
            cons[n].close()
        pool.dispose()


@pytest.mark.db("oracle")
def test_oracle_the_folders_apart_run_once_granted(ora):
    engine, found, sys, _ = ora
    execute(sys, *(f"grant read on sys.{v} to yamlboard_dba" for views in EXTRAS.values() for v in views))
    try:
        for i in EXTRAS:
            run(engine, q.default_view(found[i], dialect_of(engine), {}, columns_map=columns_for(engine, found[i], {})))
        assert rows(engine, found["ora_active_sessions"])
    finally:
        execute(sys, *(f"revoke read on sys.{v} from yamlboard_dba" for views in EXTRAS.values() for v in views))
