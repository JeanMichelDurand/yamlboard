---
title: "Metabase and Redash: import their SQL questions"
description: "yamlboard import turns the saved SQL questions of Metabase and Redash into draft reports, with their variables as bound parameters, and lists what it cannot convert."
---

# Import from Metabase or Redash

For the whole move, and for other tools, see [Move from another BI tool](migrate.md).

`yamlboard import` reads the tool's JSON from files and writes a draft report per saved SQL question. It never
connects to Metabase or Redash, and overwrites no file.

## Get the files

Keep the API key in an environment variable, so that it is in no file and no history.

Metabase, every question:

```bash
curl -H "X-API-Key: ${METABASE_API_KEY}" https://metabase.example.com/api/card -o cards.json
```

The folder of a [serialization export](https://www.metabase.com/docs/latest/installation-and-operation/serialization)
(a paid plan's feature) works too: give the folder.

Redash, 250 queries at most a page (ask for `page=2` and so on, and give every file):

```bash
curl -H "Authorization: Key ${REDASH_API_KEY}" \
  "https://redash.example.com/api/queries?page=1&page_size=250" -o queries.json
```

The files hold your SQL, and Redash's also each query's own API key: delete them afterwards.

## Draft the reports

```bash
yamlboard import metabase cards.json --out reports
yamlboard import redash queries.json queries-2.json --out reports --run
yamlboard check reports
```

| Option | |
|---|---|
| `--out DIR` | The reports folder to write into (default: here) |
| `--datasource NAME` | The `datasources.yml` name the reports read (default: `default`) |
| `--database ID=NAME` | The datasource for the queries of one of the tool's databases, by its id or name; repeat it |
| `--run` | Run each query on its database (`datasources.yml` of `--out`) to name and type its columns |

**Columns.** A report names its columns. They come from the file when it says them (Metabase's `result_metadata`;
for Redash, a saved `GET /api/query_results/<id>` given with the queries), else from `--run`, else from the names in
the SELECT list, all as text. A query with `*` or an unnamed column needs `--run`. With `--run`, use a read-only
login: the queries are yours, and they run as written.

## What is converted

`{{variable}}` becomes `:variable`, a [bound parameter](../concepts/reports.md): its value is never put into the
SQL's text. Its type, label and fixed default are kept.

**A Redash date range** becomes two parameters, a start and an end:

- With dates saved in Redash, the report opens on them, and so do `check`, `export` and `compare` without `-p`. The reader changes each date.
  To offer periods instead (*Last 7 days*, *Last month*), add `ranges` to the draft: the import prints the line. The report then
  opens on a period that ends now, and the saved dates are no longer used. Add it before you put the report on a
  [dashboard](../concepts/dashboards.md): without `ranges`, the dashboard's period does not move the saved dates. It only filters the rows between them
  on the report's date column, so a chart can be empty; with no date column it does nothing, and the dashboard says so.
- With a moving value (*Last month*) or none, and for a range with hours, the two are entered as one period: the report opens on the last 7 days. Saved
  hours name no time zone, so they are not kept, and the import says so.

**Numbers.** A variable whose default is a whole number is an `integer`: it divides and compares as it did, a long id
keeps every digit, and a decimal typed by a reader is refused. With no default, or a decimal one, it is a `number`:
change it to `integer` if it is whole, as `/` by a `number` divides as decimals and an id past 2^53 loses digits. A
Redash number written inside quotes is bound as text.

What a bound value cannot mean is not converted. The query gets no report, and is listed with its reason:

- Metabase's query-builder questions, and archived questions and queries;
- optional `[[ ]]` clauses;
- field filters, time groupings, table variables, snippets and references to other questions;
- a variable inside a longer text (`'%{{q}}%'`), in a name (`sales_{{year}}`), as a table, an `ORDER BY`, a direction
  or an operator;
- a variable in a query with `$$` quoted text or a comment inside a comment; a date read by a function such as
  `to_date`;
- a Redash text variable without quotes: Redash puts it in the SQL as it is, so it may be a list or SQL;
- anything that is not one `SELECT`.

Some things are converted with less than before, and said under the report's name: a list of choices becomes a free
value, several values become one, a moving default (Redash's "last week") is dropped. A parameter without a default
makes `check` and `test` ask for `-p NAME=VALUE`.

## Review before publishing

The drafts carry no `rights`: everyone who can open the board sees them. Charts, dashboards, alerts, schedules and
permissions of the other tool are not imported.

[Compare each report](compare-reports.md) with an export of its question before you turn the old tool off:

```bash
yamlboard compare sales old.csv --reports reports
```

The formats were taken from Metabase's and Redash's documentation and source code, then tried on 2026-12-30 on the files of a new Metabase 0.66.4
(four questions of ours) and a new Redash 25.8.0 (two queries). Not tried: a large instance, a serialization export.
[The article](../blog/posts/leave-metabase-or-redash.md) shows that run.
