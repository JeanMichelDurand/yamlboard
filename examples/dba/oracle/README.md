# Reports for a DBA: Oracle

Tested on 18c, 21c and 23; written for 19c; **not run on a 19c server yet**. On 18c, in a pluggable database and in a database
that is not a container. How to set it up, what the findings mean and which
reports are heavy: [the how-to](../../../docs/how-to/dba.md#oracle).

## The views each report reads

`setup.sql` grants `read` on these and nothing else. Each of them, and each column used, is in 18c and in 23, so 19c, between the
two, should have it. No report reads a `CDB_` view or needs the root of a container database.

| Report | Views |
|---|---|
| `backups.yml` | `V$RMAN_BACKUP_JOB_DETAILS` |
| `cpu.yml` | `GV$INSTANCE`, `GV$OSSTAT`, `GV$SYS_TIME_MODEL` |
| `fk_without_index.yml` | `DBA_CONS_COLUMNS`, `DBA_CONSTRAINTS`, `DBA_IND_COLUMNS`, `DBA_IND_PARTITIONS`, `DBA_IND_SUBPARTITIONS`, `DBA_INDEXES`, `DBA_TAB_MODIFICATIONS`, `DBA_TABLES`, `DBA_TABLESPACES`, `DBA_USERS` |
| `indexes.yml` | `DBA_CONS_COLUMNS`, `DBA_CONSTRAINTS`, `DBA_IND_COLUMNS`, `DBA_IND_PARTITIONS`, `DBA_IND_SUBPARTITIONS`, `DBA_INDEX_USAGE`, `DBA_INDEXES`, `DBA_SEGMENTS`, `DBA_USERS` |
| `invalid_objects.yml` | `DBA_OBJECTS` |
| `largest_segments.yml` | `DBA_INDEXES`, `DBA_LOBS`, `DBA_SEGMENTS`, `DBA_USERS` |
| `locks.yml` | `DBA_OBJECTS`, `GV$LOCKED_OBJECT`, `GV$SESSION`, `GV$SQLSTATS`, `GV$TRANSACTION` |
| `log_switches.yml` | `V$LOG_HISTORY` |
| `long_transactions.yml` | `DBA_2PC_PENDING`, `DBA_TABLESPACES`, `GV$SESSION`, `GV$SQLSTATS`, `GV$TRANSACTION` |
| `ratios.yml` | `GV$INSTANCE`, `GV$SYSSTAT` |
| `sessions.yml` | `GV$SESSION`, `GV$SESSTAT`, `GV$SQLSTATS`, `V$STATNAME` |
| `space_waste.yml` | `DBA_SEGMENTS`, `DBA_TAB_MODIFICATIONS`, `DBA_TABLES`, `DBA_USERS` |
| `stale_statistics.yml` | `DBA_TAB_MODIFICATIONS`, `DBA_TAB_STATISTICS`, `DBA_TABLES`, `DBA_USERS` |
| `statements.yml` | `GV$SQLSTATS` |
| `tablespaces.yml` | `DBA_DATA_FILES`, `DBA_FREE_SPACE`, `DBA_TABLESPACES`, `DBA_TEMP_FILES`, `DBA_TEMP_FREE_SPACE` |

These three are not granted by `setup.sql`. The first two need the Oracle Diagnostics Pack; for the last one, check your
licence.

| Report | Views |
|---|---|
| `diagnostics_pack/active_sessions.yml` | `DBA_USERS`, `GV$ACTIVE_SESSION_HISTORY` |
| `diagnostics_pack/tablespace_growth.yml` | `DBA_HIST_SNAPSHOT`, `DBA_HIST_TABLESPACE`, `DBA_HIST_TBSPC_SPACE_USAGE` |
| `licence_to_confirm/cpu_history.yml` | `GV$OSSTAT`, `GV$SYSMETRIC_HISTORY` |
