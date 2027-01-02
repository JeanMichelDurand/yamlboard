"""What a log table costs to explore: the bars, the newest rows, a text, a value, a page far down, the neighbours of a row (docs/design/explore.md).

    YAMLBOARD_TEST_PG_URL=postgresql+psycopg://… uv run --extra postgres python tests/load/explore.py --rows 100000000 --on postgres
    uv run python tests/load/explore.py --rows 100000000 --on duckdb --file /data/log.duckdb

It fills a made-up log of 30 days, in the order of time as a log is written, and measures each query on periods of 1 hour, 24 hours and 7 days:
the first time, once the system has forgotten the files (root only), then again at once. On PostgreSQL, without the index on the time and the key, then with it.
Needs some 30 GB for 100 million rows on PostgreSQL, 10 on DuckDB. ``--keep`` leaves the table; on PostgreSQL the next run then does not fill it.

On a machine of its own: before each first time it empties the file cache of the whole system (root only; it says when it cannot). PostgreSQL's own cache, 128 MB by
default, is not emptied. It drops its table at the end, whatever happens, and leaves the extension pg_trgm, which ``--trigrams`` creates. ``--file`` is a new file: one that exists is refused.
"""

import argparse
import contextlib
import os
import random
import statistics
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

TABLE, DAYS = "yb_explore_log", 30
START = datetime(2026, 12, 1, tzinfo=timezone.utc)
SPANS = {"1 h": (timedelta(hours=1), "1 minute"), "24 h": (timedelta(hours=24), "15 minutes"), "7 d": (timedelta(days=7), "2 hours")}
PAGE, NEAR = 100, 20
SOURCE = f'select "at", id, level, service, host, request_id, customer_id, message from {TABLE} where "at" >= :since and "at" < :until'  # the author's

# What a line says, by its number: one in 20 a time-out, one in 5 million a disk. Their place is spread by a hash.
COLUMNS = """{at} as "at", i as id,
    case when {h} % 100 < 2 then 'error' when {h} % 100 < 10 then 'warning' else 'info' end as level,
    'service-' || {h} / 7 % 12 as service, 'host-' || {h} / 11 % 40 as host, {hex} as request_id, {h} / 13 % 200000 as customer_id,
    case when i % 5000000 = 77 then 'disk failure on volume ' || {h} % 9 || ': sector could not be read after 5 attempts'
         when {h} / 17 % 20 = 0 then 'timeout after 30000 ms calling the payment gateway for order ' || {h} % 900000
         else 'GET /api/orders/' || {h} % 900000 || ' answered 200 in ' || {h} / 19 % 900 || ' ms, ' || {h} / 23 % 90000 || ' bytes' end as message"""


class Database:
    table, only, settings = TABLE, "", ()  # only: the cases whose name holds this text; settings: PostgreSQL's, for each query

    def __init__(self, name: str, rows: int, limit: float) -> None:
        self.name, self.rows, self.limit = name, rows, limit
        self.step = timedelta(days=DAYS) / rows

    def moment(self, i: int) -> datetime:
        return START + i * self.step


class Postgres(Database):
    bucket = """date_bin('{step}', "at", timestamptz '2026-01-01 00:00:00+00')"""

    def __init__(self, rows: int, limit: float) -> None:
        from sqlalchemy import create_engine

        super().__init__("PostgreSQL", rows, limit)
        self.engine = create_engine(os.environ["YAMLBOARD_TEST_PG_URL"])

    def run(self, *statements: str) -> None:
        with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as con:
            for s in statements:
                con.exec_driver_sql(s.replace("%", "%%"), ())

    def fill(self) -> None:
        with self.engine.connect() as con:
            if con.exec_driver_sql(f"select to_regclass('{TABLE}')").scalar() and con.exec_driver_sql(
                    f"select max(id) from (select id from {TABLE} order by ctid desc limit 1) t").scalar() == self.rows - 1:
                return
        at = f"timestamptz '{START.isoformat()}' + i * interval '{self.step.total_seconds() * 1e6:.6f} microseconds'"
        columns = COLUMNS.format(h="h", at=f"date_trunc('milliseconds', {at})", hex="lpad(to_hex(h / 3), 8, '0') || lpad(to_hex(h / 5), 8, '0')")
        self.run(f"drop table if exists {TABLE}", f"""create unlogged table {TABLE} ("at" timestamptz not null, id bigint not null, level text, service text, host text,
                  request_id text, customer_id integer, message text)""")
        part = 5_000_000
        for a in range(0, self.rows, part):  # in order: a log is written as time goes
            self.run(f"""insert into {TABLE} select {columns} from (select i, hashint8(i)::bigint & 2147483647 as h
                     from generate_series({a}::bigint, {min(a + part, self.rows) - 1}) i) t""")
        self.run(f"vacuum (analyze) {TABLE}")

    def index(self) -> float:
        start = time.perf_counter()
        self.run(f"create index if not exists {TABLE}_at on {TABLE} (\"at\", id)", f"analyze {TABLE}")
        return time.perf_counter() - start

    def trigrams(self) -> float:
        """An index that serves a text anywhere in the message."""
        start = time.perf_counter()
        with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as con:
            for s in ("create extension if not exists pg_trgm", "set maintenance_work_mem = '2GB'",
                      f"create index if not exists {TABLE}_words on {TABLE} using gin ((cast(message as varchar)) gin_trgm_ops)", f"vacuum (analyze) {TABLE}"):
                con.exec_driver_sql(s)
        return time.perf_counter() - start

    def drop_index(self) -> None:
        self.run(f"drop index if exists {TABLE}_at")

    def forget(self) -> None:
        self.run("checkpoint")

    def remove(self) -> None:
        self.run(f"drop table if exists {self.table}")

    def sizes(self) -> str:
        with self.engine.connect() as con:
            table, index = con.exec_driver_sql(f"select pg_table_size('{self.table}'), pg_indexes_size('{self.table}')").one()
        return f"table {table / 1e9:.1f} GB, indexes {index / 1e9:.1f} GB"

    def ask(self, sql: str, binds: dict) -> tuple[float, int | None]:
        """Seconds, and the rows; None: stopped at the limit."""
        from sqlalchemy import text
        from sqlalchemy.exc import OperationalError

        with self.engine.connect() as con:
            con.exec_driver_sql(f"set statement_timeout = {int(self.limit * 1000)}")
            for setting in self.settings:
                con.exec_driver_sql(f"set {setting}")
            start = time.perf_counter()
            try:
                rows = len(con.execute(text(sql), binds).fetchall())
            except OperationalError:
                rows = None
            return time.perf_counter() - start, rows


class DuckDB(Database):
    bucket = """time_bucket(interval '{step}', "at", timestamptz '2026-01-01 00:00:00+00')"""

    def __init__(self, rows: int, limit: float, file: str) -> None:
        super().__init__("DuckDB", rows, limit)
        self.file, self.con = file, None

    def open(self) -> None:
        import duckdb

        if self.con is None:
            self.con = duckdb.connect(self.file)
            self.con.execute("set TimeZone = 'UTC'")

    def fill(self) -> None:
        self.open()
        with contextlib.suppress(Exception):
            if self.con.execute(f"select count(*) from {TABLE}").fetchall()[0][0] == self.rows:
                return
        at = f"timestamptz '{START.isoformat()}' + to_microseconds((i * {self.step.total_seconds() * 1e6:.6f})::bigint)"
        columns = COLUMNS.format(h="h", at=f"date_trunc('milliseconds', {at})", hex="lpad(to_hex(h // 3), 8, '0') || lpad(to_hex(h // 5), 8, '0')").replace(" / ", " // ")
        self.con.execute(f"create or replace table {TABLE} as select {columns} from (select i, (hash(i) % 2147483647)::bigint as h from range({self.rows}) t(i))")
        self.con.execute("checkpoint")

    def forget(self) -> None:
        if self.con is not None:
            self.con.close()
            self.con = None

    def remove(self) -> None:
        self.forget()
        Path(self.file).unlink(missing_ok=True)

    def sizes(self) -> str:
        return f"file {Path(self.file).stat().st_size / 1e9:.1f} GB"

    def ask(self, sql: str, binds: dict) -> tuple[float, int | None]:
        import duckdb

        self.open()
        for name in binds:
            sql = sql.replace(f":{name}", f"${name}")
        stop = threading.Timer(self.limit, self.con.interrupt)
        stop.start()
        start = time.perf_counter()
        try:
            rows = len(self.con.execute(sql, {k: v for k, v in binds.items() if f"${k}" in sql}).fetchall())
        except duckdb.InterruptException:
            rows = None
        finally:
            stop.cancel()
        return time.perf_counter() - start, rows


def cases(db: Database, span: str) -> dict[str, str]:
    step = SPANS[span][1]
    bars = f"select {db.bucket.format(step=step)} as bar, count(*) as n from ({SOURCE}) r {{where}} group by 1 order by 1"
    rows = f'''select * from ({SOURCE}) r {{where}} order by "at" desc, id desc limit {PAGE}'''
    texts = {"frequent": "%timeout%", "rare": "%disk failure%", "absent": "%no such words%"}
    out = {"Bars": bars.format(where=""), "Newest rows": rows.format(where="")}
    for name, text in texts.items():
        where = f"where cast(message as varchar) ilike '{text}'"
        out |= {f"Bars, {name} text": bars.format(where=where), f"Newest rows, {name} text": rows.format(where=where)}
    out["Newest rows, frequent text, written lower(…) LIKE"] = rows.format(where="where lower(message) like '%timeout%'")
    for name, where in {"one service in 12": "where service = 'service-3'", "one customer in 200,000": "where customer_id = 4812"}.items():
        out |= {f"Bars, {name}": bars.format(where=where), f"Newest rows, {name}": rows.format(where=where)}
    out |= {
        "Page 50, by skipping": rows.format(where="") + f" offset {49 * PAGE}",
        "Page 50, from the last row": rows.format(where='''where "at" <= :at and ("at" < :at or id < :id)'''),
        "Page 50, from the last row, written (at, id) < (…)": rows.format(where='''where ("at", id) < (:at, :id)'''),
        "All rows counted": f"select count(*) from ({SOURCE}) r",
        "Before a row": f'''select * from ({SOURCE}) r where "at" <= :at and ("at" < :at or id < :id) order by "at" desc, id desc limit {NEAR}''',
        "After a row": f'''select * from ({SOURCE}) r where "at" >= :at and ("at" > :at or id > :id) order by "at", id limit {NEAR}'''}
    return {name: sql for name, sql in out.items() if db.only in name}


def new_file(path: str) -> str:
    """A DuckDB file to fill, and to delete at the end: never one that is there."""
    if Path(path).exists():
        raise SystemExit(f"{path} exists: give --file the path of a new file, which is filled, then deleted")
    return path


_TOLD = []


def drop_caches() -> bool:
    try:
        os.sync()
        Path("/proc/sys/vm/drop_caches").write_text("3")
    except OSError as e:
        if not _TOLD:
            _TOLD.append(print(f"The system's file cache could not be emptied ({e.strerror}): the first times are not those of a cold disk", flush=True))
        return False
    return True


def measure(db: Database, what: str, windows: int) -> None:
    print(f"\n### {db.name}, {db.rows:,} rows, {what} ({db.sizes()})\n\n| | " + " | ".join(SPANS) + " |\n|---|" + "---|" * len(SPANS), flush=True)
    chance, table = random.Random(7), {}
    for span, (length, _) in SPANS.items():
        for _ in range(windows):
            until = START + length + (timedelta(days=DAYS) - length) * chance.random()
            last = int((until - START) / db.step) - 49 * PAGE  # the 4,900th row of the period, about
            binds = {"since": until - length, "until": until, "at": db.moment(last).replace(microsecond=db.moment(last).microsecond // 1000 * 1000), "id": last}
            for name, sql in cases(db, span).items():
                db.forget()
                cold = drop_caches()
                table.setdefault((name, span), []).append((db.ask(sql, binds), db.ask(sql, binds), cold))

    def said(got: list) -> str:
        def one(n: int) -> str:
            took = [x[n][0] for x in got]
            return f"> {db.limit:.0f} s" if any(x[n][1] is None for x in got) else f"{statistics.median(took):.3f}"
        found = [x[0][1] for x in got if x[0][1] is not None]
        return f"{one(0)} / {one(1)}" + (f" ({max(found)})" if found else "")

    for name in cases(db, "1 h"):
        print(f"| {name} | " + " | ".join(said(table[name, span]) for span in SPANS) + " |", flush=True)


def cpu(name: str) -> float:
    """Seconds of CPU that the processes of this name have used."""
    used = 0
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError):
            head, _, fields = stat.read_text().rpartition(")")
            if name in head:
                used += sum(map(int, fields.split()[11:13]))
    return used / os.sysconf("SC_CLK_TCK")


def stopped(db: Database, seconds: float = 10) -> None:
    """What goes on once a query was stopped: one that sorts the whole table by a text."""
    kept, db.limit = db.limit, seconds
    process = "postgres" if db.name == "PostgreSQL" else Path(f"/proc/{os.getpid()}/comm").read_text().strip()
    db.ask("select 1", {})
    sql = f"select message, count(*) from {TABLE} group by 1 order by 2 desc, 1 limit 10"
    before = cpu(process)
    took, rows = db.ask(sql, {})
    during, at = cpu(process) - before, time.perf_counter()
    time.sleep(3)
    after = cpu(process) - before - during
    print(f"\nStopped at {seconds:.0f} s: {'the answer came first' if rows is not None else 'yes'}, it gave back after {took:.2f} s, having used {during:.1f} s of CPU; "
          f"in the {time.perf_counter() - at:.0f} s after, {after:.2f} s of CPU", flush=True)
    again, rows = db.ask(f"select count(*) from ({SOURCE}) r", {"since": START, "until": START + timedelta(hours=1)})
    print(f"The next query, on the same connection or its pool: {again:.3f} s, {'an answer' if rows else 'none'}", flush=True)
    db.limit = kept


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rows", type=int, default=100_000_000)
    p.add_argument("--on", choices=["postgres", "duckdb"], required=True)
    p.add_argument("--file", default="explore.duckdb", help="DuckDB's")
    p.add_argument("--windows", type=int, default=3, help="periods tried, of each length")
    p.add_argument("--limit", type=float, default=60, help="seconds after which a query is stopped here")
    p.add_argument("--only", default="", help="the cases whose name holds this text")
    p.add_argument("--set", action="append", default=[], help="PostgreSQL: a setting for each query, as random_page_cost=1.1")
    p.add_argument("--trigrams", action="store_true", help="PostgreSQL: also with a trigram index on the message")
    p.add_argument("--stop", type=float, default=10, help="seconds after which the long query is stopped")
    p.add_argument("--keep", action="store_true")
    p.add_argument("--without-index", action="store_true", help="PostgreSQL: also before the index is made")
    args = p.parse_args()
    db = Postgres(args.rows, args.limit) if args.on == "postgres" else DuckDB(args.rows, args.limit, new_file(args.file))
    db.only, db.settings = args.only, args.set
    try:
        measures(db, args)
    finally:
        if not args.keep:
            db.remove()


def measures(db: Database, args: argparse.Namespace) -> None:
    start = time.perf_counter()
    db.fill()
    print(f"filled in {time.perf_counter() - start:.0f} s; each cell: the seconds of a first time, then again at once, and the lines it gave (median of {args.windows} periods)", flush=True)
    if args.on == "duckdb":
        measure(db, "in the order of time", args.windows)
    else:
        if args.without_index:
            db.drop_index()
            measure(db, "without an index", 1)
        print(f"\nthe index on (at, id) took {db.index():.0f} s")
        measure(db, ", ".join(["with an index on (at, id)", *args.set]), args.windows)
        if args.trigrams:
            print(f"\nthe trigram index on the message took {db.trigrams():.0f} s", flush=True)
            measure(db, ", ".join(["with the trigram index too", *args.set]), args.windows)
    stopped(db, args.stop)


if __name__ == "__main__":
    main()
