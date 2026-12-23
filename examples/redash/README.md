# The ASH example in Redash

[`examples/reports/ash_activity.yml`](../reports/ash_activity.yml) migrated to Redash, on an Oracle data source.
The yamlboard example fakes the data in DuckDB. This version reads the real Oracle view.

| File | What it is |
|---|---|
| `ash_activity.sql` | Active-session samples per time bucket, stacked by wait class (or another field) |
| `ash_top_sql.sql` | The 50 SQL with the most samples over the period, with the start of their text |
| `redash_ash.py` | Creates both queries, the chart (with the wait-class colours) and a dashboard through the Redash API. Dry run by default |

## Before you start

- **Licence:** `DBA_HIST_ACTIVE_SESS_HISTORY` is part of the Oracle Diagnostics Pack. Check that the database is licensed for it.
- **Grants for the Redash database user:** `SELECT` on `DBA_HIST_ACTIVE_SESS_HISTORY`, `DBA_HIST_SQLTEXT` and `V_$DATABASE`
  (or `SELECT_CATALOG_ROLE`).
- **Oracle 12.2 or later**, for `SAMPLE_TIME_UTC`. On an older version, use
  `sys_extract_utc(from_tz(sample_time, dbtimezone))` instead.
- **Restrict access:** the yamlboard `right: dba` becomes a Redash group. Give only the DBA group access to the data source.

## Create it

```bash
python redash_ash.py --data-source-id 3                # prints the API calls, sends nothing
export REDASH_URL=https://redash.example.com
export REDASH_API_KEY=...                               # your user API key (profile page)
python redash_ash.py --data-source-id 3 --apply
```

You can also do it by hand: paste each `.sql` into a new query, then add the parameters listed in `redash_ash.py`.

## yamlboard to Redash

| yamlboard | Redash |
|---|---|
| `customParameters` date range, `field: sample_time_utc`, whole end day | `period` date-range parameter. The SQL compares `>= start` and `< end + 1 day` |
| `DAY_BETWEEN 1` (at most 1 day) | Redash has no rule for this. The SQL caps the end at the start day + 1 day |
| Grains (minute, hour, day) | `grain` dropdown, applied with `trunc()` in the SQL |
| Group rows / columns by any field | `split_by` dropdown: the field the chart is stacked by |
| Filter on any field | Only `wait_class` (multi-select, `ALL` by default). For other fields, split by them, or add a query-based dropdown |
| `count` measure, stacked column chart | `count(*)` and a stacked column chart |
| `colors` for each value | `seriesOptions` colours on the chart. They apply when the chart is split by wait class (and the one event colour when split by event) |
| `formats: CSV, JSON` | Redash downloads CSV, TSV and Excel |
| `readme` | The query description |

The dropdowns (`enum`) and dates are "safe" parameters: Redash checks each value against its list before it puts
it into the SQL. That keeps the queries usable by view-only users and on shared dashboards. A free-text parameter
would remove that protection.
