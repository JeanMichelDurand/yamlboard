---
title: "The dev app"
description: "yamlboard dev is the report writer's tool: browse a database or open a CSV, JSON, Parquet or log file, test a query, draft a report YAML and see it as readers will."
---

# The dev app

```bash
yamlboard dev [--url CONNECTION | --file PATH] [--yaml REPORT.yml] [--datasources FILE] [--log-dir DIR] [--cache-ttl SECONDS] [--today DAY]
```

A local web page in three tabs, on a database (`--url`) or a file (`--file`).

- **Schema**: the tables and views the connection can see; select one for its columns and types, then *Query this
  table*. With a file, the **File** tab replaces it.
- **Query**: run any SQL on its first rows. `:name` binds get a type and a value. *Draft the YAML*, beside *Run*, writes a report
  from the query, which it runs first when it has to: one field per column, every `:name` a required parameter.
- **Report**: edit a report YAML, see whether it loads and what each field allows, and below it the report **as
  `yamlboard run` shows it**. The fields table is editable, and *Update the YAML* writes it back, with the chart,
  groups, measures, grains and filters into `view`. *Save* writes the file on this machine; *Download* sends it to
  the browser. A report with [`sources`](../how-to/join-datasources.md) runs on its own datasources, not on the page's
  connection: from `--datasources`, else the nearest `datasources.yml` above `--yaml`.

*Save* makes the folder of the file when it is not there, inside the directory the app was started in only.

*Fill in the fields*, in the sidebar, asks for a database's fields instead of its URL, tests the connection and adds it to
`datasources.yml`: see [Add a datasource](../how-to/add-a-datasource.md).

*Save* also puts the page's connection in `datasources.yml`, so `yamlboard run` finds it: the file given by
`--datasources`, else the nearest one in the report's folder or above, else a new one beside the report.

- **The connection is not there:** a line is added at the end, under the report's `datasource`. The other lines never
  change. Two URLs that differ only by their password are the same connection.
- **A database file** is written with its whole path (`shop.duckdb` becomes `/data/shop.duckdb`), so it is found from any
  directory. On another machine, change that path.
- **A new file:** other reports of the folder that name no datasource ran on an in-memory DuckDB, so `default` stays
  that for them and the connection gets a name of its own. `yamlboard run FOLDER` reads only `FOLDER/datasources.yml`:
  move the file up if the report was the first in a sub-folder.
- **That name is another connection's:** the line takes a free name, such as `oracle`. A new report reads that name; a
  report file that existed keeps its own, and the page says what to change.
- **A password typed in the connection** is written as a variable, `${ORACLE_PASSWORD}`: the page names the one to
  set. Its value goes into the URL as it is, so its special characters are written `%40` for `@`, `%2B` for `+`.
- Nothing is added for a report with `sources`, or when no database or file is open.

The draft's permissions follow the column types: text and booleans filter and group; dates and timestamps group by
grain; numbers sum, average and so on; a number named as an identifier only counts distinct values; columns named
as a latitude and a longitude make a `map`. Review the draft before publishing it.

**The dev app runs whatever SQL is typed in.** It opens a transaction and rolls it back, except on ClickHouse and Trino, but the SQL runs as
written: only the account's rights protect the data. Always connect with a read-only account, and keep the app on your own machine: it listens on `localhost` only, and `--server.address` overrides that with a
warning, since whoever reaches it runs SQL, reads and writes this machine's files through DuckDB and, through `${VAR}` in a typed URL, its
environment variables.

## File sources

`--file PATH` reads a file on this machine with an in-memory DuckDB. A glob (`/var/log/app/*.log`) reads every
match as one; `.gz` files are read too.

- **CSV, JSON, Parquet**: the *File* tab shows the columns, types and first rows. A CSV file's dialect (delimiter,
  quote, header, date formats) is found once, when it opens, and written into the `read_csv` options. A file that
  is not UTF-8 is read as `cp1252`, and a file delimited by something other than commas is also tried with a
  decimal comma; the sidebar says when either applies.
- **A log** (any other file): one row per line, cut into columns by a pattern: Apache or Nginx, syslog, Python
  logging, or a custom regular expression where each named group `(?P<name>…)` becomes a column. Patterns run on
  RE2: no lookaround, no backreference. **Stack traces** joins the continuation lines of an entry into a `trace`
  column.

The query is plain DuckDB SQL holding the file's absolute path, so a report drafted from it runs on the board on a
`duckdb:///:memory:` datasource, as long as the file stays there.
