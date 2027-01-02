"""What a support case costs: every line of one order or one customer over 30 days, the last first (docs/design/explore.md).

    YAMLBOARD_TEST_PG_URL=postgresql+psycopg://… uv run --extra postgres python tests/load/explore_support.py --rows 100000000 --on postgres
    uv run python tests/load/explore_support.py --rows 100000000 --on duckdb --file /data/orders.duckdb

It fills made-up events of orders, in the order of time: an order has seven lines, half a day apart, and a customer some 70 orders in 100 million lines.
Each query is measured without an index on the value, then with one on (value, time, key); on PostgreSQL the index on the time and the key is always there. What ``explore.py`` says of the
caches, of ``--file`` and of what is dropped at the end holds here.
"""

import argparse
import random
import statistics
import time
from datetime import timedelta

from explore import DAYS, PAGE, START, Database, DuckDB, Postgres, drop_caches, new_file

TABLE, STEPS, CUSTOMERS = "yb_explore_orders", 7, 200_000
SOURCE = f'select "at", id, order_id, customer_id, step, result, detail from {TABLE} where "at" >= :since and "at" < :until'
VALUES = {"order_id": "one order", "customer_id": "one customer"}


def columns(db: Database, at: str, whole: str) -> str:
    """The lines by their number: the step s of an order is written s half-days after its first, so that an order is not in one place."""
    later = max(1, db.rows // (DAYS * 2) // STEPS)  # orders begun in half a day
    order = f"(i {whole} {STEPS} - i % {STEPS} * {later})"
    return f"""select {at} as "at", i as id, {order} as order_id, (({order} % {CUSTOMERS} + {CUSTOMERS}) * 7919) % {CUSTOMERS} as customer_id,
        'step-' || i % {STEPS} as step, case when i % 97 = 0 then 'refused' else 'done' end as result,
        'the parcel was handed to the carrier at the counter ' || i % 9973 || ', weight ' || i % 2999 || ' g, signed by nobody' as detail"""


def fill(db: Database) -> None:
    step = f"{db.step.total_seconds() * 1e6:.6f}"
    if isinstance(db, Postgres):
        at = f"date_trunc('milliseconds', timestamptz '{START.isoformat()}' + i * interval '{step} microseconds')"
        db.run(f"drop table if exists {TABLE}", f"""create unlogged table {TABLE} ("at" timestamptz not null, id bigint not null, order_id bigint, customer_id bigint,
                 step text, result text, detail text)""")
        part = 5_000_000
        for a in range(0, db.rows, part):
            db.run(f"insert into {TABLE} {columns(db, at, '/')} from generate_series({a}::bigint, {min(a + part, db.rows) - 1}) i")
        db.run(f"create index {TABLE}_at on {TABLE} (\"at\", id)", f"vacuum (analyze) {TABLE}")
    else:
        at = f"date_trunc('milliseconds', timestamptz '{START.isoformat()}' + to_microseconds((i * {step})::bigint))"
        db.open()
        db.con.execute(f"create or replace table {TABLE} as {columns(db, at, '//')} from range({db.rows}) t(i)")
        db.con.execute("checkpoint")


def index(db: Database) -> float:
    start = time.perf_counter()
    for column in VALUES:
        sql = f"create index {TABLE}_{column} on {TABLE} ({column}, \"at\", id)"
        if isinstance(db, Postgres):
            db.run(sql)
        else:
            db.open()
            db.con.execute(sql)
    if isinstance(db, Postgres):
        db.run(f"analyze {TABLE}")
    return time.perf_counter() - start


def cases(db: Database, column: str) -> dict[str, str]:
    rows = f'select * from ({SOURCE}) r where {column} = :value{{more}} order by "at" desc, id desc limit {PAGE}'
    return {"The last rows": rows.format(more=""),
            "The next rows, from the last one": rows.format(more=''' and "at" <= :at and ("at" < :at or id < :id)'''),
            "Bars, by 6 hours": f"select {db.bucket.format(step='6 hours')} as bar, count(*) as n from ({SOURCE}) r where {column} = :value group by 1 order by 1",
            "The last rows, a value that no line has": rows.format(more="").replace(":value", "-5000000000")}


def measure(db: Database, what: str, tries: int) -> None:
    spans = {"7 d": timedelta(days=7), "30 d": timedelta(days=DAYS)}
    print(f"\n### {db.name}, {db.rows:,} rows, {what} ({db.sizes()})\n\n| | " + " | ".join(spans) + " |\n|---|---|---|", flush=True)
    chance, until = random.Random(7), START + timedelta(days=DAYS)
    for column, who in VALUES.items():
        orders = [chance.randrange(db.rows // STEPS * 78 // 100, db.rows // STEPS * 88 // 100) for _ in range(tries)]  # begun in the last 7 days
        values = orders if column == "order_id" else [n % CUSTOMERS for n in orders]
        for name, sql in cases(db, column).items():
            cells = []
            for length in spans.values():
                took = []
                for value in values:
                    at = until - length / 4
                    binds = {"since": until - length, "until": until, "value": value, "at": at, "id": int((at - START) / db.step)}
                    db.forget()
                    drop_caches()
                    used = {k: v for k, v in binds.items() if f":{k}" in sql}
                    took.append((db.ask(sql, used), db.ask(sql, used)))
                one = [f"> {db.limit:.0f} s" if any(t[n][1] is None for t in took) else f"{statistics.median(t[n][0] for t in took):.3f}" for n in (0, 1)]
                found = [t[0][1] for t in took if t[0][1] is not None]
                cells.append(" / ".join(one) + (f" ({max(found)})" if found else ""))
            print(f"| {name}, {who} | " + " | ".join(cells) + " |", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rows", type=int, default=100_000_000)
    p.add_argument("--on", choices=["postgres", "duckdb"], required=True)
    p.add_argument("--file", default="orders.duckdb", help="DuckDB's")
    p.add_argument("--tries", type=int, default=3, help="values tried of each column")
    p.add_argument("--limit", type=float, default=60, help="seconds after which a query is stopped here")
    args = p.parse_args()
    db = Postgres(args.rows, args.limit) if args.on == "postgres" else DuckDB(args.rows, args.limit, new_file(args.file))
    db.table = TABLE
    try:
        start = time.perf_counter()
        fill(db)
        print(f"filled in {time.perf_counter() - start:.0f} s; each cell: the seconds of a first time, then again at once, and the lines it gave (median of {args.tries} values)", flush=True)
        measure(db, "no index on the value", args.tries)
        print(f"\nthe indexes on (order_id, at, id) and (customer_id, at, id) took {index(db):.0f} s")
        measure(db, "with an index on the value", args.tries)
    finally:
        db.remove()


if __name__ == "__main__":
    main()
