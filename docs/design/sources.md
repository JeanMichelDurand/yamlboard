# Joined sources: one report, several datasources

Status: built on `feature/sources`, for yamlboard 1.9; `request` sources (a REST API) on `feature/rest-api`, on the same
route: see [API sources](#api-sources).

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
7. **`sources: shared` stands for all of `snippets/sources.yml`**, replaced when the report loads: the rest of the code
   sees a report that lists them. All of them, not those its `sql` names: a load is kept per set of sources (decision
   2), so a set per report would ask an API once for each report of a dashboard.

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

## API sources

A source has `sql` or a `request`, never both. `rest.py` is the client: it knows nothing of reports.

- **Which datasource.** An entry of `datasources.yml` with `api` is a `rest.ApiSource`, where the others are URLs.
  `source_urls` refuses `sql` on an API and a `request` on a database, when the folder loads.
- **One kind more in the place.** `query.place` gives an `ApiQuery`: the settings, the request, its binds, its types.
- **What identifies it.** In place of the hash of a URL that a database's load is keyed by. The settings' repr hides a secret, so two accounts would look alike, and Streamlit's hash
  does not see inside a `SecretStr`. `ApiSource.identity` is an HMAC, with a key of the process, of every setting and of
  the environment's values: the load's key and the board's cache hold that, never a secret.
- **Reader values.** They are bound as values in `query`, `body` or `variables`; `path` refuses them. SQL's `IN (NULL)`
  gives no row, and an API given an empty filter often gives all of them: a reader without a value gets an empty table
  with the request's columns, and **no request is sent**.
- **Rows.** `rest.fetch` gives dicts, `from_dicts` a table: a key missing from a row is NULL. Columns named in `fields`
  exist even with no row; `rest.py` has typed their values, and `decimal` keeps its digits in DuckDB. Without `fields`, an empty answer has no column, and is an error that says to name them. A request with a reader's value needs them.
- **Notes.** What the client could not be sure of (a total that counts hidden rows, a first page without its paging
  key) is logged, and shown by `check` and `test` as a warning. `validate` sends nothing, so it has none.
- **Cost.** 200,000 rows of 6 columns, 1,000 a page from the same machine: 2 to 3.5 s and 250 to 340 MB at the peak, for
  18 MB kept. A real API adds its own time, page after page.
- **An answer's memory.** Parsed, an answer takes many times its size. Its `,`, `{` and `[` are counted first, 8 million at
  most, and the different names in its objects, a million at most: 1.5 GB for the worst shapes found, per answer, beside its
  text (100 MB at most, four times that when it holds an emoji). One
  object of 8 million names would take 2.4 GB. The first count includes the marks inside texts, so it can refuse an
  answer whose texts are lists of short values. 200,000 rows of 24 columns are 5 million, take 350 MB beside their
  80 MB of text, and 0.9 s to count.
- **What the API says back.** An error quotes the API, and the API may quote what it was sent. The client, then the
  columns' errors, take out the secrets (the sign-in's token included, which `engine.redact` knows after the load) and
  the reader's values, before the text is cut: half a secret would not be recognised. Both are found whatever their
  case, encoded for an address (twice too), HTML, JSON or base64, with quotes doubled as in SQL. A short secret, or a
  common word in an address or a header (`/v2`, `customers`), is hidden in what this API says and in its columns' errors
  only: `engine.redact` reads every datasource's errors, and would garble them.
- **Exit code.** Settings that cannot be used (`rest.SetupError`: a `${VAR}` without a value) are a `SourceSetupError`, as
  for a database: `export` exits 2.
- **InfluxDB is the same client.** `influx_sql` sets the address, the body and the rows' path; signing in, limits,
  retries and errors are those of any API. InfluxDB 3 takes parameters apart from the text, but no list, and says nothing
  of one the text does not use: a list becomes numbered names in `in ($name)`, and a `$name` or a value alone is refused
  when the report loads. For InfluxDB 2, `flux.py` writes the values as nodes of Flux's syntax tree (`extern`), never as
  text, and reads the annotated CSV: InfluxDB OSS ignores the `params` key that InfluxDB Cloud has, and that key takes no
  list, boolean or time. InfluxDB 3's JSON names no type: only `time`, its own column, is taken for an instant without `fields`.
- **The run log** has one run per source: the request as the author wrote it, its binds as for SQL.

## Neo4j

A `cypher` request goes the same way: `neo4j.py` makes its body and reads its answer, `rest.py` does the rest.

- **HTTP, not the driver.** The Query API needs no dependency, and `rest.py` already has its sign-in, limits, timeouts and the
  removal of secrets from errors. The driver would stream rows; a source is loaded whole anyway.
- **Typed JSON both ways.** In plain JSON a date is a text: in Cypher, `n.day >= "2026-01-01"` is null for a `DATE`, so the
  report would be empty without a word.
- **Names are checked when the report loads.** The server ignores a parameter the query does not use: a condition that was
  deleted, or commented out, would show every row to a reader whose values it held.
- **Read access is not a setting.** `accessMode: READ` is in every request. `tests/test_neo4j.py` tries nine ways to write on
  a real server.
- **An answer is whole or an error.** The status is sent before the rows: `errors` beside `data` in a 202 is a failure in the
  middle.

## ArangoDB

An `aql` request: `arangodb.py` makes the bodies and reads the answers, `rest.py` sends them.

- **A transaction for its read-only side.** The cursor API runs an `INSERT` like any query, and ignores an option it does not
  know (`readOnly`). A stream transaction with `read: []` and `allowImplicit` lets a query read any collection and write to
  none. It is always aborted, its cursor first: with a cursor open, the server waits 3 seconds (3.11) or 9 (3.12), then answers
  that the transaction is in use.
- **Not streamed.** With `stream`, an error can come after rows, and there is no count. Without it, the first answer has the
  number of rows: too many is known at once, and a missing batch is an error.
- **Batches are asked for by their number.** After a 503, the request is sent again: by the cursor alone, the next batch would
  come and one be missing. By its number, the server refuses a batch it has already given.
- **No `@@collection`.** A value would choose what is read.

## What differs from the first contract

- `types:` is new. JSON has no date, SQLite no column type, and an empty source would otherwise make `sum()` fail.
- `max_rows:` is new: the default suits a page, and an author with a reason can raise it. The limit in bytes cannot.
- Reuse with `cache: off` is 10 seconds rather than none, for the reason above.
- `yamlboard dev` needs to know the datasources by name: it takes `--datasources`, else the `datasources.yml` of the
  reports folder that holds `--yaml`.

## Not done

- `check --probe-only` loads the sources: the join cannot be compiled without their columns.
- Sources load one after the other, not at once.
- No time limit on a source's query, as for any report's.
