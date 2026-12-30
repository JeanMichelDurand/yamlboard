---
title: "Chart and draw a Neo4j graph"
description: "Read a Neo4j database from a yamlboard report in Cypher: parameters sent as values, read-only access, nodes, relationships, dates and points as columns, and the Graph view."
---

# Neo4j

A report can ask a Neo4j database in Cypher, and draw what it finds as a graph, a chart or a table. yamlboard uses
Neo4j's [Query API][api], over HTTP: no driver to install. The database is an [API datasource](rest-api.md), its sign-in,
limits and errors are the same.

!!! note
    Tested on Neo4j Community 5.26 and 2026.11, in Docker. **Not tried** on Aura, on the Enterprise edition or on a cluster.
    The Query API came with Neo4j 5.19: an older server answers 404.

## The datasource

```yaml
# datasources.yml
graph:
  api: https://neo4j.example.com:7473
  auth: {type: basic, user: reporting, password: "${NEO4J_PASSWORD}"}
```

The address is the server's HTTP one, with neither `bolt://` nor a path. `auth: {type: bearer, token: ...}` is for a server
that takes tokens. An `http://` address (port 7474) on another machine is refused: the password would travel unencrypted.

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
      cypher: |
        MATCH (:Service {name: $start})-[:CALLS*0..6]->(a:Service)-[c:CALLS]->(b:Service)
        WHERE c.since <= $day
        RETURN DISTINCT a.name AS source, a.kind AS source_kind, b.name AS target, b.kind AS target_kind,
               c.per_minute AS per_minute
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

[`examples/neo4j/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/neo4j) has this report with one more
parameter, and `setup.cypher`, which creates its data.

- `database` names the database; without it, `neo4j`.
- The [Graph view](../concepts/views.md#graphs) draws one link per pair of `source` and `target`: return **a row per
  relationship**. From a path: `UNWIND relationships(p) AS r RETURN startNode(r).name AS source, endNode(r).name AS target`.
- Give `fields` with their types: an empty answer has no other column.
- Put an end to a path of any length (`*0..6`, not `*`): on a graph with many cycles, it may never finish.

## Parameters

`params` gives a value to each `$name` of the query: a report parameter (`":day"`), or a fixed value. The values travel
apart from the query, so what a reader types is never read as Cypher. `validate` refuses a name in `params` that the query
does not use, as the filter it stands for would be missing, and a `$name` without a value.

| Report parameter | In Cypher |
|---|---|
| `string` | `STRING` |
| `integer`, `number`, `boolean` | `INTEGER`, `FLOAT`, `BOOLEAN` |
| `date` | `DATE` |
| `timestamp` | `ZONED DATETIME`, in UTC; `timestamps: epoch` or `epoch_ms` sends an `INTEGER`, `space` a `STRING` |
| a list, a [reader's values](../concepts/row-level-security.md) | `LIST`: write `IN $regions` |

Cypher gives no error when it compares two types that do not go together: the result is null, so **no row**. For a property
that holds a `LOCAL DATETIME`, write `localdatetime($at)`; for a day kept as text, `toString($day)`.

A `date` or `today-7d` ([days counted from today](rest-api.md#days-counted-from-today)) is a day of the board's [time zone](time-zone.md), `today-7d 00:00`
the `ZONED DATETIME` of its first instant there. A `LOCAL DATETIME` that holds the time of that zone needs `local_time: true` on its field.

A parameter without a value stops the request. List it in `optional` to send null in its place, and say in the query what
null means: `WHERE $team IS NULL OR b.team = $team`.

## Read-only

yamlboard asks for read access (`accessMode: READ`) with each query, and no setting changes that. Neo4j then refuses a query
that creates, changes or deletes data, an index or a user.

Sign in with an account that can only read all the same. On Enterprise and Aura, that is the built-in role `reader`
(`GRANT ROLE reader TO reporting`), or a role that sees only some labels. The Community edition has no roles, so any account
can do everything there: the access mode is then what protects the data. For a server that only serves reports,
`server.databases.read_only=neo4j` in its configuration refuses every write, whoever asks (tried on 5.26).

This refusal was tried on the Community edition only, like everything on this page.

Read access protects the graph, not the rest of the server. Tried on 5.26 and 2026.11, it lets these through:

| Query | What it does | How to stop it |
|---|---|---|
| `LOAD CSV` | The server fetches an address, or reads a file of its import folder | `dbms.security.allow_csv_import_from_file_urls=false` stops the files |
| `apoc.load.json` | The same, with APOC installed | Do not install APOC, or leave `apoc.import.file.enabled` off: that stops the files |
| `apoc.export.csv.query`, `apoc.export.json.all` | **Writes a file on the server** | Leave `apoc.export.file.enabled` off, as it is by default |
| `SHOW USERS`, `SHOW TRANSACTIONS`, `TERMINATE TRANSACTIONS` | Tells about the server, or stops a query | An account without these rights (Enterprise, Aura) |

The first two still reach addresses on the network: a firewall around the server is what stops that.
APOC's ways to write to the graph (`apoc.create.node`, `apoc.cypher.runWrite`, `apoc.periodic.iterate`...) are refused.

Only the author of a report writes its query: review reports as you review code.

### What a value may choose

A reader's value must become neither an address nor a query. So, in a query that has parameters, `validate` accepts these only
when what follows is **one text between quotes**, not a variable, a function or a sum of texts:

- the address of `LOAD CSV FROM '...'` and of `apoc.load.json('...')`, or of any other `apoc.load`;
- the SQL of `apoc.load.jdbc('...', '...', [$a])`, whose list is the place for values;
- the query of `apoc.cypher.run('...', {})`, or of any other `apoc.cypher`. The rule holds inside that text too, and inside the
  texts of a query that calls any part of APOC: there, even a text that only mentions `LOAD CSV` is refused.

An address that changes with a parameter needs a report for each address. A query without parameters may write what it wants.

Elsewhere a value stays a value, but it can still name something. If you write one of these, the reader chooses:

| In the query | The value chooses |
|---|---|
| `USE graph.byName($a)` | The database that is read, where there are several (Enterprise) |
| `MATCH (n:$($a))`, `-[r:$($a)]->` | The label or the type |
| `n[$a]`, `properties(n)[$a]` | The property, one your report does not show included |
| An argument of another procedure, `apoc.when($a, ...)` or a plugin's own | What that procedure does with it. `validate` does not know it |

Compare the value with a list first: `WHERE $a IN ['name', 'team']`.

## Columns

| Neo4j | Without `fields` | In a path of `fields` |
|---|---|---|
| Integer, float, boolean, string | the value | `n` |
| Date | a date | `n` |
| Zoned or local datetime | a timestamp in UTC, to the microsecond. A local one is read as UTC | `n` |
| Time, duration | its ISO text, `09:30:00Z`, `P1Y2M3DT4H` | `n` |
| Node | `n_id`, `n_labels` (JSON), `n_properties_name`... | `n.properties.name`, `n.labels.0` |
| Relationship | `r_id`, `r_type`, `r_start`, `r_end` (ids of nodes), `r_properties_since`... | `r.type` |
| Path | `p_length`, `p_nodes`, `p_relationships` (JSON) | `p.length`, `p.nodes.0.properties.name` |
| Point | `place_srid`, and `place_longitude`, `place_latitude`, `place_height`, or `place_x`, `place_y`, `place_z` | `place.latitude` |
| Map | a column per key, `m_key` | `m.key` |
| List | JSON text | `l.0`, or the whole list |
| Bytes | base64 text | `n` |

- Best is to return the properties you need, `RETURN n.name AS name`: a node brings all of its own.
- The ids are Neo4j's `elementId()`: they serve to tell nodes apart in one answer, and can change later.
- A duration is a text since a month has no fixed length. For a number: `duration.inSeconds(a, b).seconds`.
- A date outside the years 1 to 9999 is an error, unless its column has the type `string`. So is a number that is `NaN` or
  `Infinity`. A vector is refused: return `toString()` of what you need, or its distance.
- A point's longitude and latitude fit the [Map view](../concepts/views.md#maps).

## Limits and errors

- 200,000 rows (`max_rows` on the source changes it) and 100 MB, as for any API: past one, an error, never a shorter
  table. Neo4j's answer says the type of each value, so 200,000 rows stop at about 12 columns; that many took 5.4 s and
  0.9 GB of memory while loading (measured 2026-12-30, Neo4j 2026.11 on the same machine). Aggregate in Cypher.
- `timeout` on the datasource (30 seconds) also asks the server to stop the query after that time. 2026.11 does;
  **5.26 does not**, and goes on alone: set `db.transaction.timeout` on the server.
- Neo4j can fail after it has sent rows. yamlboard then shows its error, and no row.
- `yamlboard check` shows the server's warnings, such as a label that does not exist: such a query is no error for Neo4j,
  it finds nothing.
- `yamlboard sql reports/service_calls.yml` prints the query and its values, and sends nothing.

[api]: https://neo4j.com/docs/query-api/current/
