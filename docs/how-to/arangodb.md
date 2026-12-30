---
title: "Chart and draw an ArangoDB graph"
description: "Read an ArangoDB database from a yamlboard report in AQL: parameters sent as values, a read-only transaction, documents, edges and paths as columns, and the Graph view."
---

# ArangoDB

A report can ask an ArangoDB database in AQL, and draw what it finds as a graph, a chart or a table. yamlboard uses
ArangoDB's [HTTP API][api]: no driver to install. The database is an [API datasource](rest-api.md), its sign-in, limits and
errors are the same.

!!! note
    Tested on ArangoDB 3.11 and 3.12, one server in Docker. **Not tried** on a cluster or on ArangoDB's cloud. Before
    3.11, a result of more than 10,000 rows is an error.

## The datasource

```yaml
# datasources.yml
graph:
  api: https://arangodb.example.com:8529
  auth: {type: basic, user: reporting, password: "${ARANGODB_PASSWORD}"}
```

An `http://` address on another machine is refused: the password would travel unencrypted.

## The report

```yaml
id: service_calls
title: What a service depends on
parameters:
  - {name: start, required: true, default: shop}
  - {name: day, type: date, required: true, default: "2026-12-01"}
sources:
  calls:
    datasource: graph
    request:
      aql: |
        WITH service
        FOR first IN service
          FILTER first.name == @start
          FOR called, c, path IN 1..7 OUTBOUND first calls
            FILTER c.since <= @day
            LET caller = path.vertices[-2]
            RETURN DISTINCT {source: caller.name, source_kind: caller.kind, target: called.name,
                             target_kind: called.kind, per_minute: c.per_minute}
      params: {start: ":start", day: ":day"}
      fields:
        source: {path: source, type: string}
        source_kind: {path: source_kind, type: string}
        target: {path: target, type: string}
        target_kind: {path: target_kind, type: string}
        per_minute: {path: per_minute, type: integer}
sql: select * from calls     # DuckDB's SQL, on the rows of the answer
result_columns:
  - {name: source, filterable: true, groupable: true}
  - {name: source_kind, filterable: true}
  - {name: target, filterable: true, groupable: true}
  - {name: target_kind, filterable: true}
  - {name: per_minute, type: integer, measures: [sum]}
graph: {source: source, target: target, source_kind: source_kind, target_kind: target_kind}
```

[`examples/arangodb/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/arangodb) has this report with one
more parameter, and its data, to load with `arangoimport`.

- `database` names the database; without it, `_system`.
- The [Graph view](../concepts/views.md#graphs) draws one link per pair of `source` and `target`: return **a row per edge**.
- `RETURN` an object: its names are the columns. Anything else is one column, `value`.
- Give `fields` with their types: an empty answer has no other column.

## Parameters

`params` gives a value to each `@name` of the query: a report parameter (`":day"`), or a fixed value. The values travel
apart from the query, so what a reader types is never read as AQL. `validate` refuses a name in `params` that the query does
not use, and an `@name` without a value.

- **A collection is not a value.** `@@name`, `GRAPH @name` and `OUTBOUND start @name` are refused: write the name of the
  collection or of the graph in the query. A function also takes a name as a value, which `validate` does not see:
  `COLLECTION_COUNT(@a)`, `FULLTEXT(@a, ...)` and `CALL(@a, ...)`, which runs the function that `@a` names, let the reader choose. Write
  `DOCUMENT('service', @key)` or `CONCAT('service/', @key)`, not `DOCUMENT(@id)`, with which a reader reads any collection
  the account can. `s[@name]` and `s.@name` let them choose any attribute.
- AQL has no date. A `date` goes as the text `2026-12-01`, a `timestamp` as `2026-12-01T08:00:00Z`, in UTC; `timestamps:
  epoch_ms` sends the number that `DATE_NOW()` gives. For timestamps kept as `DATE_ISO8601()` writes them, with
  milliseconds, compare with `DATE_ISO8601(@at)`: texts are compared character by character.
- `today-7d` ([days counted from today](rest-api.md#days-counted-from-today)) is a day of the board's [time zone](time-zone.md), `today-7d 00:00` its first
  instant there, sent in UTC.
- **`null` comes before everything in AQL, then numbers, then texts.** So `s.since <= @day` keeps the documents without a
  `since`: add `s.since != null` where some have none. A date compared with a number keeps all or nothing.
- A [reader's values](../concepts/row-level-security.md) are a list: `FILTER s.team IN @teams`.
- A whole number past 64 bits is refused: ArangoDB would round it.

A parameter without a value stops the request. List it in `optional` to send null in its place, and say in the query what
null means: `FILTER @team == null OR s.team == @team`. Without that, `s.day >= null` keeps every row.

## Read-only

AQL can write, and the API has no read mode. yamlboard runs each query in a transaction that declares no collection to write
to, and aborts it at the end. ArangoDB then refuses `INSERT`, `UPDATE`, `REPLACE`, `REMOVE` and `UPSERT`: *unregistered
collection used in transaction*. No setting changes that.

Sign in with an account that can only read all the same: read-only (`ro`) on the database and on the collections the reports
need, no access to the others. It is what decides which collections a query can reach.

## Columns

| ArangoDB | Without `fields` | In a path of `fields` |
|---|---|---|
| Number, boolean, string | the value | `n` |
| Object | a column per name, `m_name` | `m.name` |
| Document `v` | `v__key`, `v__id`, `v_name`... | `v.name`, `v._key` |
| Edge `e` | `e__from`, `e__to`, `e_since`... | `e._from` |
| Path `p` | `p_vertices`, `p_edges` (JSON) | `p.vertices.0.name` |
| GeoJSON point | `place_type`, `place_coordinates` (JSON) | `place.coordinates.0` (longitude), `place.coordinates.1` (latitude) |
| List | JSON text | `l.0`, or the whole list |
| Date, duration | the text or the number it is kept as | `{path: at, type: timestamp}` or `date` converts a text |

Best is to return the attributes you need: a document brings all of its own. Longitude and latitude fit the
[Map view](../concepts/views.md#maps).

## Limits and errors

- 200,000 rows (`max_rows` on the source changes it) and 100 MB, as for any API: past one, an error, never a shorter
  table. 200,000 rows of 12 columns took 1.9 s and 0.3 GB of memory while loading (measured 2026-12-30, ArangoDB 3.12 on the
  same machine).
- The server makes the whole result before it sends the first rows, and keeps it until they are read. yamlboard then knows
  their number, and compares it with what it received. Aggregate in AQL, or add a `LIMIT` while you write the query.
- `timeout` on the datasource (30 seconds) also has the server stop the query after that time.
- `yamlboard check` shows the server's warnings, such as a division by zero: for AQL it is no error, the value is null.
- `yamlboard sql reports/service_calls.yml` prints the query and its values, and sends nothing.

[api]: https://docs.arangodb.com/stable/develop/http-api/queries/aql-queries/
