---
title: "Reports for a DBA"
description: "Ready-made yamlboard reports and a dashboard for a DBA: sessions, who blocks whom, unused indexes, foreign keys without an index, bloat, heaviest statements, long transactions and space."
---

# Reports for a DBA

[`examples/dba`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/dba) holds a folder per database: about
a dozen reports and a dashboard that shows the state of the server. They read the database's own views and never your
tables, with an account that can do nothing else.

!!! warning "SQL text and user names"
    The reports show the SQL people run, and who runs it. SQL text can hold personal data. Every report carries
    `rights: [dba]`, but **rights restrict nothing without an `access.yml`**. Copy `access.yml.example` to `access.yml` and
    set your [sign-in](../concepts/sign-in.md) before anyone else can reach the board.

## What the figures are

- **Now.** Sessions, locks and long transactions are a picture of the moment the page ran. They are never cached. The
  database keeps no history of them, so no chart draws them over time.
- **Since the counters started.** Scans of an index, execution times and the cache hit ratio are totals since the counters
  were last reset. A total says nothing about the last hour. The reports show the date when the database gives it.
- **Estimates.** Rows, dead rows, sizes and bloat come from the last vacuum or analyze. They are as fresh as that.

## PostgreSQL

PostgreSQL 14 or later. Run `setup.sql` as a superuser, **once in each database you follow**, and give the account a
password:

```bash
psql -d mydb -v ON_ERROR_STOP=1 -f examples/dba/postgresql/setup.sql
psql -d mydb -c '\password yamlboard_dba'
```

It creates the role `yamlboard_dba` and gives it:

| What | Why |
|---|---|
| `pg_monitor` | Other people's sessions and SQL text, sizes, replication. No right on any table's rows |
| `connect` on the database | |
| The extension `pg_stat_statements` | *Heaviest statements*. The server must also load it: `shared_preload_libraries`, and a restart |
| The view `yamlboard_dba.row_widths` | *Estimated bloat* needs the average width of the rows. PostgreSQL shows it only to an account that may read the table, so this view, owned by the superuser, gives the widths and no value |
| `default_transaction_read_only`, `statement_timeout` 30 s, `lock_timeout` 2 s | A guard: no write, no long query, no wait behind someone's lock |

A managed service that gives no superuser may refuse the view, which reads `pg_statistic`: leave it out, and *Estimated bloat*
alone fails.

Then write the address in `datasources.yml`, check, and open the board:

```bash
export DBA_PG_PASSWORD=...
yamlboard check examples/dba/postgresql -p table_name=pg_catalog.pg_class
yamlboard run examples/dba/postgresql
```

`check` reports an error on *Measured bloat of one table* until you add its extension (see below); it is not needed.

| Report | What it finds | Covers |
|---|---|---|
| Sessions | Who is connected, active, idle, idle in a transaction or waiting, by user, application and client | The server |
| Locks and blocked sessions | Who blocks whom, on what, for how long, and the SQL of each. Opens on a [graph](../concepts/views.md#graphs) | The server |
| Long transactions | What keeps dead rows from being removed: transactions, prepared ones, replication slots, replicas | The server |
| Heaviest statements | Where the execution time goes | The server |
| Databases | Size, cache hit ratio, deadlocks, temporary files | The server |
| Wraparound age | How far each database and table is from the limit of transaction ids | The server; tables of the connected database |
| Replication slots | The WAL each slot keeps on disk | The server |
| Indexes | Unused, duplicate, redundant and invalid ones, and the largest | The connected database |
| Foreign keys without an index | With the table's size, and how often parent rows are deleted | The connected database |
| Dead rows and vacuum | Tables past the point where autovacuum should start, and the last vacuum | The connected database |
| Estimated bloat | The free and dead space in each table, from the statistics | The connected database |
| Statistics out of date | Tables changed a lot since their last analyze | The connected database |
| Largest tables and indexes | What takes the space | The connected database |

**CPU.** PostgreSQL gives no CPU figure in SQL. *Heaviest statements* shows execution time: from start to end, waits for
disk and locks included. Read the processor from the operating system or your monitoring.

**Growth.** PostgreSQL keeps no history of sizes. To see growth, run [`yamlboard export`](export.md) on *Databases* every
day and keep the files.

### Before you act on a finding

- **An unused index** was not scanned since the counters started, on this server. Make sure they cover a month end or a year
  end, and look at the replicas, which count their own scans. The report never calls a unique index or a constraint's unused.
- **A foreign key without an index** matters when parent rows are deleted and the child table is large. An index serves the key
  when the key's columns come first in it, in any order. A partial index counts only when its condition is that the column is
  not null. The indexes of a partitioned table are checked partition by partition.
- **Estimated bloat** can be off by 10 to 20 %, and by more with old statistics: the report shows the last analyze. Before you
  rewrite a table, measure it: `optional/bloat_measured.yml` reads the one table you name. It needs
  `create extension pgstattuple`. Do not rebuild tables or indexes by habit: some free space is healthy.
- **Dead rows** past the limit for a few minutes are normal. For hours, look at *Long transactions* first.

### Load on the server

Measured on PostgreSQL 18 with 5,000 tables, 20,000 indexes and 5,000 foreign keys, idle, on 2026-12-30:

| Report | Time |
|---|---|
| Foreign keys without an index | 1.1 s |
| Indexes | 0.2 s |
| Each of the others | under 0.1 s |

- *Databases* asks for the size of each database, which looks at every file: slow with hundreds of thousands of tables.
- *Heaviest statements* reads the file that holds the statements' text: slower with thousands of long ones.
- *Measured bloat of one table* reads the table's pages. It is **heavy** on a large one, and is not on the dashboard.

Every other report answers even while a table is locked (tested with `lock table ... in access exclusive mode`): sizes come
from the catalog, not from functions that open the table.

### What was tested

The reports run on PostgreSQL 14, 17 and 18, with the account of `setup.sql`, on made-up situations: a chain of four blocked
sessions, eight kinds of indexed and unindexed foreign keys, unused, duplicate, redundant and invalid indexes, a table with 90 %
of its rows deleted, each next to healthy ones that must not be reported. Not tested: a managed service (RDS, Azure, Cloud SQL),
a server under real load, a replica, and a table near wraparound.
