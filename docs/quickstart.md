---
title: "Quickstart"
description: "From a database URL to a first yamlboard report in five minutes: install, draft the report in the dev app, save it and serve it on the board."
---

# Quickstart

From a database URL to a report your readers can filter and chart, in five steps. The example uses DuckDB and a
CSV file, so nothing else is needed; another database changes only the URL (see the
[how-to guides](how-to/duckdb.md)).

## 1. Install

Python 3.10 or later:

```bash
pip install yamlboard                    # or: uv tool install yamlboard
```

Other databases need their driver, an extra of the package: `pip install "yamlboard[postgres]"` (also `snowflake`,
`oracle`, `mariadb`, `clickhouse`, `trino`). No Python? Each [release](https://github.com/JeanMichelDurand/yamlboard/releases) carries a
standalone executable, and there is a [Docker image](how-to/docker.md).

## 2. Open the dev app on your data

```bash
yamlboard dev --file orders.csv                              # a CSV, JSON, Parquet or log file
yamlboard dev --url postgresql+psycopg://user:${PGPASSWORD}@host/db    # or a database
```

The dev app opens in the browser, on this machine only. With a database, the *Schema* tab lists its tables; with a
file, the *File* tab shows its columns and first rows.

## 3. Draft the report

Type a query on the *Query* tab (the file tab's *Query this file* starts one), then press *Draft the YAML*, beside *Run*.
yamlboard writes a report: one field per column, text and booleans filterable and groupable, dates grouped by
grain, numbers summed and averaged. On the *Report* tab you see the report as your readers will, and the fields
table lets you change what each column allows. *Update the YAML* writes the table back.

## 4. Save it

*Save* on the *Report* tab writes the file, or *Download* sends it to your browser. Put it in a folder, say
`reports/orders.yml`, with a `reports/datasources.yml` that names the connection the report uses:

```yaml
# reports/datasources.yml: one SQLAlchemy URL per name; ${VAR} is read from the environment
default: "duckdb:///:memory:"
```

A report that reads a file runs on that in-memory DuckDB datasource: its SQL holds the file's path.

## 5. Serve it

```bash
yamlboard validate reports               # checks every file; exit 1 if one does not load
yamlboard run reports                    # the board, on http://localhost:8501
```

Readers pick a period, filter, group rows and split columns on the fields the report allows, switch between chart,
pivot and table, and download CSV, JSON or Excel.

## 6. Lay out a dashboard

```bash
yamlboard run reports --edit             # on this machine only
```

*New dashboard*, on the *Dashboards* page: drag your reports onto it, then *Save*. It is a file in `reports/dashboards/`. Without `--edit`,
the board writes no file: the button is *Download*, and you put the file there yourself.

## Next

- What a report file holds: [Report files](concepts/reports.md) and [Fields and filters](concepts/fields.md).
- Every key: the [report YAML reference](reference/report-yaml.md).
- Several charts on one page: [Dashboards](concepts/dashboards.md).
- Who sees which report: [Sign-in and rights](concepts/sign-in.md).
- The [examples](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/reports) run anywhere: each fakes
  its data in DuckDB. `yamlboard run examples/reports` from a clone shows them.
