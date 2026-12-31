---
title: "DuckDB and data files with yamlboard"
description: "Report on a DuckDB database file, or on CSV, Parquet and JSON files, with yamlboard: the datasource, read-only files and a report that reads a file."
---

# DuckDB and data files

DuckDB comes with the base package, and reads CSV, Parquet and JSON files too.

## A DuckDB database file

```yaml
# reports/datasources.yml
default: "duckdb:///data/warehouse.duckdb"
catalog: "duckdb:///${YAMLBOARD_DUCKDB}?access_mode=read_only"   # read-only, from an environment variable
```

A DuckDB file is opened for each statement and closed after it, so the board never keeps a writer (a loader, a
notebook) out between queries. Open it read-only (`access_mode=read_only`) when only the board reads it.

## What the SQL can reach

DuckDB has no accounts. A report's SQL can read and write the files that the board's own system account can, also when the database file is
open with `access_mode=read_only`: that option protects this one file. If no report of a datasource reads other files, close them:

```yaml
catalog: "duckdb:///data/warehouse.duckdb?access_mode=read_only&enable_external_access=false"
```

A report of this datasource that reads a CSV or a Parquet file then fails. For the others, run the board with a system account, or in
[a container](docker.md), that sees only the files it needs.

## Files

Point a report at an in-memory datasource and read the files in its SQL:

```yaml
files: "duckdb:///:memory:"
```

```yaml
# reports/orders.yml
datasource: files
sql: select * from read_csv('/data/orders.csv')      # or 'data/*.parquet', read_json_auto('…')
```

The quickest way to write that report is the dev app: `yamlboard dev --file /data/orders.csv`, a query, then *Draft
the YAML* (see the [quickstart](../quickstart.md)). It finds the CSV's delimiter, quote and date formats once, and
writes them into the `read_csv` options. Logs are read the same way, one row per line cut by a regular expression.

Relative paths in a report's SQL are read from where yamlboard was started.

## Check

```bash
yamlboard validate reports && yamlboard run reports
```
