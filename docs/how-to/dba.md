---
title: "Reports for a DBA"
description: "Ready-made yamlboard reports and dashboards for a DBA on PostgreSQL and Oracle: sessions, who blocks whom, unused indexes, foreign keys without an index, CPU, bloat, heaviest SQL and space."
---

# Reports for a DBA

[`examples/dba`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/dba) holds a folder per database: about
a dozen reports and a dashboard that shows the state of the server, for [PostgreSQL](#postgresql) and [Oracle](#oracle). They
read the database's own views and never your tables, with an account that can do nothing else.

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

The view needs an owner who may read `pg_statistic`: a superuser. On a managed service that gives none, `setup.sql` says that it
did not create the view and goes on. *Estimated bloat* alone then fails.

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

## Oracle

!!! warning "Not run on a 19c server yet"
    **Tested on 18c, 21c and 23; written for 19c; not run on a 19c server yet.** The same SQL runs on 18c and on 23, so 19c,
    between the two, should take it. Run `yamlboard check` first, and tell us what fails.

Run `setup.sql` as SYS, in the database or the pluggable database you follow. It asks for the account's password:

```bash
sqlplus sys@//db.internal:1521/ORCLPDB1 as sysdba @examples/dba/oracle/setup.sql
```

It creates the user `yamlboard_dba` with `create session` and `read` on each view the reports use, by name: 32 views, no role, no
`select any`. `read` is `select` without the right to lock rows. Then write the address in `datasources.yml` and open the board:

```bash
export DBA_ORA_PASSWORD=...
rm -r examples/dba/oracle/diagnostics_pack examples/dba/oracle/licence_to_confirm   # unless you use them: see below
yamlboard check examples/dba/oracle
yamlboard run examples/dba/oracle
```

| Report | What it finds |
|---|---|
| Sessions | Who is connected, active, blocked, waiting, idle, idle in a transaction, by user, program, machine and wait class, with the CPU of each |
| Locks and blocked sessions | Who blocks whom, on what, for how long, and the SQL of each. Opens on a [graph](../concepts/views.md#graphs) |
| Long transactions | Open transactions with the undo they hold, and distributed ones left in doubt |
| CPU since startup | The server's processor time: this database's sessions, its background, other processes, idle |
| Heaviest SQL | CPU, elapsed time, waits and reads of the statements still in memory |
| Instance ratios | Cache hits, chained rows read, hard parses, sorts on disk |
| Indexes | Unusable, duplicate and redundant ones, those with no use recorded, and the largest |
| Foreign keys without an index | With the table's size and the parent rows deleted |
| Space allocated against space used | An estimate of the empty space in each table |
| Tablespaces | Used and free space, room to grow, and how cut up the free space is |
| Largest tables and indexes | What takes the space |
| Statistics out of date | The tables Oracle marks as stale, or without statistics |
| Redo log switches | Hour by hour: the one history the base pack has |
| Invalid objects, RMAN backups | What no longer compiles; the backup jobs the control file remembers |

Every report works in a pluggable database, in the root of a container database, and in a database that is not a container. None
reads a `CDB_` view. The views each one reads are listed in
[the folder's README](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/dba/oracle/README.md).

**What a pluggable database shows.** Some views show that database, others the whole instance (compared on 18c, 21c and 23):

| Report | In a pluggable database |
|---|---|
| Sessions | Its users' sessions, and the background processes of the whole instance |
| Heaviest SQL, instance ratios | Its own |
| CPU since startup | The processor time is the whole server's. *Database sessions* is this database's; *Database background* reads 0; the other databases and the background processes are in *Other processes* |
| Redo log switches | The whole instance: the redo log is shared |
| Indexes, foreign keys, space, tablespaces, statistics | Its own. The undo tablespace too, when undo is local |
| CPU in the last hour (apart) | Nothing: it needs the root, or a database that is not a container |

On a cluster (RAC) sessions, SQL and CPU cover every instance: written for it, not tested on one.

**The driver.** yamlboard connects with python-oracledb in its thin mode, without an Oracle client. No report needs the thick
mode. A server can: when it requires Oracle's native network encryption, or when an account has only the old 10G password
verifier, the thin mode cannot connect.

### Licences

Reading some views needs the Oracle **Diagnostics Pack**, a paid option, whatever the tool. The base reports, the dashboard and
`setup.sql` never touch them; a test checks it. Two folders are apart, and the account cannot read their views until you grant
them (each file gives the statement):

- `diagnostics_pack/`: *Active sessions* (`V$ACTIVE_SESSION_HISTORY`) and *Tablespace growth* (`DBA_HIST_` views). For databases with
  the licence.
- `licence_to_confirm/`: *CPU in the last hour*, from `V$SYSMETRIC_HISTORY`. We could not read what Oracle's licensing guide says of
  this view, so check before you use it. It is empty in a pluggable database: connect to the root.

*Indexes* reads `DBA_INDEX_USAGE` (12.2 and later). We found nothing that lists it under a pack, but its licence status was not
confirmed.

### Before you act on a finding

- **CPU since startup** is an average since the instance started: this morning's peak does not show in it.
- **No use recorded** on an index is a hint. Oracle records the use of indexes by samples, does not say since when, and does not
  count the checks of foreign keys. Make the index invisible for a full business cycle before you drop it.
- **A foreign key without an index**: on 18c and 21c, we saw the delete of a parent row wait for everybody who was writing to the
  child table, and new writers wait for the delete. Expect the same on 19c. On 23.26, it waited only for the child rows not yet
  committed. An index serves the key when the key's columns come first in it, in any order. A bitmap, invisible or unusable
  index does not count.
- **Empty space** is an estimate from the last statistics, shown beside it. It costs only when the table is read in full or when
  something else needs the space. Chained rows are counted by `ANALYZE TABLE` only, never by `DBMS_STATS`, so that column is mostly
  empty. Do not reorganise tables or rebuild indexes by habit.

### Load on the server

Measured with 1,500 small tables, 4,500 indexes and 1,500 foreign keys, idle, on 2026-12-30: every report under 1 s on 18c, 21c and
23 in a pluggable database. On an 18c database that is not a container and had no statistics on its dictionary, *Indexes* took
2.5 s and *Foreign keys* 1.5 s. Sessions, locks and long transactions read memory only. `datasources.yml` stops a query after 30 s.

*Indexes*, *Space allocated*, *Largest tables* (`DBA_SEGMENTS`) and *Tablespaces* (`DBA_FREE_SPACE`, slow when the recycle bin is
full) are the **heavy** ones on a database with hundreds of thousands of segments. *RMAN backups* is slow when the control file
holds a long history. Give them a longer [`cache`](cache.md), or take them off the dashboard.

None of the servers tested had statistics on Oracle's fixed objects, and the reports kept these times. If *Locks* or *Sessions* is
slow on yours, gather them once, under normal load: `dbms_stats.gather_fixed_objects_stats`.

### What was tested

On 18c (XE), 21c (XE) and 23 (Free 23.26), with the account of `setup.sql`, in a pluggable database: a chain of blocked sessions, a
table lock, nine foreign keys, eight indexes, a table with 90 % of its rows deleted, stale and missing statistics, an invalid
view, each next to healthy ones that must not be reported. The same tests pass on an 18c database that is not a container.
There, with `control_management_pack_access` at `NONE`, every base report worked too. From the root of the container, on 18c,
21c and 23, every report opened. Not tested: 19c itself, a cluster, a backup (the RMAN report was
only seen empty), a transaction left in doubt, a real load. The automatic tests of yamlboard run on 18c and 23.
