# Joined sources: one report, several datasources

Status: built on `feature/sources`, for yamlboard 1.9. `sql` sources work; `request` sources (a REST API) plug into the
same route, see [the seam](#the-seam-for-api-sources).

## Decisions

1. **A report declares `sources:`, and its `sql` joins them in DuckDB.** Each source is a query on its own datasource.
   Its rows become a table, under the source's name, in an in-memory DuckDB made for the report. Everything after that
   (filters, groups, pivots, tests, alerts) is the ordinary route, on a DuckDB engine.
2. **Loaded rows are identified by everything that chose them**: each source's datasource, SQL text and bound values,
   the signed-in reader's included. Two readers share a load only when every one of those is equal.
3. **A limit fails, it never cuts.** Rows and bytes are limited per source, and bytes for all of a report's sources
   together (300 MB); past any, the report shows an error that names the source and what to do.
4. **One load serves the page.** Changing a filter, a group or a chart queries DuckDB again, not the sources. Changing
   a parameter that a source binds loads again.
5. **The joining DuckDB reads nothing else**: no file, no network, no other database. Only the sources' rows.
6. **Lite refuses** such a report: a browser cannot reach the databases.

```yaml
sources:
  logged:                       # the table's name in `sql`
    datasource: timelog
    sql: SELECT project_id, SUM(hours) AS hours FROM time_entry WHERE day >= :start GROUP BY project_id
  projects:
    datasource: business
    sql: SELECT id, name, budget FROM project WHERE region IN (:reader_regions)
sql: SELECT p.name, p.budget, l.hours FROM projects p LEFT JOIN logged l ON l.project_id = p.id
```

## How a statement finds its rows

| Step | Where |
|---|---|
| `Workspace.url(report)` gives the URL of each source, by table name, instead of one URL | `engine.py` |
| `query.place(report, url, params)` checks the parameters and gives a `Joined`: each source's URL, SQL and binds. A report without sources gets its URL back | `query.py`, pure |
| `sources.engine_at(place)` gives the engine: the datasource's own, or a DuckDB with the sources loaded, reused while it is fresh | `sources.py` |

Code that opened `engine_for(ws.url(report))` opens `engine_at(place(...))` instead; the rest of it does not change.
The `Joined` is also what keys the board's result cache, where the URL was.

## Row-level security

- A source binds `:reader_<name>` as a report does, only as `IN (:reader_x)`. No value for the reader gives
  `IN (NULL)`: the source loads no row. `reader_values` lists what the sources bind too, so `validate`, the board
  without sign-in, `export`, `alert` and `test` refuse such a report as they refuse any other.
- The identity of a load is compared value by value, never by a hash alone: no collision can hand over another
  reader's rows. The board's cache of results, above it, keys on the same identity with Streamlit's hash, as it does
  the binds of any report.
- Each load is a DuckDB database of its own, not a schema or a table prefix in a shared one.

## Cache

The report's `cache` sets how long a load is reused, as for a result: both end at the same clock slot. But a load
serves for 10 seconds at least once it is there, whatever the slot, `cache: off` or the command line: one page runs
several statements, which must read the same rows, and a load slower than what is left of its slot would be made again
for each. So what is shown can be older than `cache` by the time of a load and 10 seconds. Past its slot, a load that
began before anyone's last refresh is not used: that reader has seen newer rows.

The refresh button loads again for whoever asks. It is identified by its time, not counted: two sessions reach the same
count, and the second would have been given what the first one's refresh found. It counts for the current slot only; in
the next one the reader shares everybody's results again. The time of an auto-refresh is rounded down to its interval:
viewers of one report on the same interval share one load. All this holds for the results of every report.

A load is also identified by its expanded URLs, so a `${VAR}` that changes leads to another load. Only a hash of them
is kept, keyed with a random value of the process. This is about loads: a result already in the board's cache is served
until its slot ends, as for any report.

A report without a `cache` takes the shortest one among its sources' datasources, the board's default counting for each
that sets none.

At most 300 MB of loads are kept, all readers together; past it, the least recently used go. But none goes within 10
seconds of becoming ready or of being asked for: pages opened together would evict each other's rows and load them again
at each statement. So memory can pass the limit, by all that is in use, for those seconds; a timer then lets it go.
A load that is no longer fresh is dropped the next time a joined report asks for rows.

Cells of a dashboard that need the same rows wait for one load. If it fails, they all show its error.

## Types

The rows arrive as Python values, and a table needs a type per column. In order:

1. `types:` on the source, when the author gives one. A value that does not fit is an error.
2. The values: whole numbers, decimals (their scale kept), floats, dates, timestamps (in UTC), texts.
3. No value at all (no row, or only NULL): what the driver says of the column.
4. Else text. SQLite says nothing of its columns, so a report on SQLite that can be empty should write `types:`.

A column holds one kind of value, in whatever order its rows come: numbers, true or false, texts, dates, durations,
times, bytes, or nested values (as JSON). A whole number is never rounded. A decimal with more digits than a column holds
(Oracle's 1/3 has 40) becomes a float when it comes from SQL, and is refused when it comes from an API.

An Oracle `TIMESTAMP WITH TIME ZONE` is refused: the driver hands it over without its zone, hours off.

## The seam for API sources

`rest.py` and this work were written at the same time. To add `request` sources:

- `SourceDef` takes `request` beside `sql`, exactly one of them, and its `binds` also covers the request.
- `query.place` gives an API source a query of its own kind, with the values of its binds in it.
- `sources._load_source` calls `rest.fetch` for that kind and hands the rows to `sources.from_dicts`: a key missing from a row is NULL, and a column of `types` exists even with no row.

## What differs from the first contract

- `types:` is new. JSON has no date, SQLite no column type, and an empty source would otherwise make `sum()` fail.
- `max_rows:` is new: the default suits a page, and an author with a reason can raise it. The limit in bytes cannot.
- `request` is refused as an unknown key until it works, not accepted and refused later.
- Reuse with `cache: off` is 10 seconds rather than none, for the reason above.
- `yamlboard dev` needs to know the datasources by name: it takes `--datasources`, else the `datasources.yml` of the
  reports folder that holds `--yaml`.

## Not done

- `check --probe-only` loads the sources: the join cannot be compiled without their columns.
- Sources load one after the other, not at once.
- No time limit on a source's query, as for any report's.
