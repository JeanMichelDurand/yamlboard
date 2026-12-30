---
title: "InfluxDB data in a report"
description: "Query InfluxDB 3 in SQL or InfluxDB 2 in Flux from a yamlboard report: the datasource, parameters sent as values, a reader's own rows, times and their precision, and limits."
---

# InfluxDB

yamlboard asks InfluxDB over HTTP, as it does a [REST API](rest-api.md): the author writes the query, its rows are loaded
into DuckDB, and readers filter and group them there. Nothing more to install. Have the query do the heavy work: average
by minute or by hour, and filter on time, since every row it returns is loaded (200,000 at most unless `max_rows` says
otherwise, never cut).

!!! note
    Tested on InfluxDB 3 Core 3.12 and InfluxDB OSS 2.10. Not tried on InfluxDB 3 Enterprise, on any InfluxDB Cloud, or
    on InfluxDB 1.

## InfluxDB 3

```yaml
# datasources.yml
metrics:
  api: https://influxdb.example.com:8181
  auth: {type: bearer, token: "${INFLUXDB3_TOKEN}"}
```

```yaml
id: temperatures
title: Temperatures
parameters:
  - {name: start, label: Since, type: date, default: "2026-12-01"}
  - {name: site, label: Site}
sources:
  readings:
    datasource: metrics
    request:
      database: plant
      influx_sql: |
        select date_bin(interval '1 hour', time) as time, site, avg(temp) as temp
        from sensor
        where time >= $start and ($site is null or site = $site)
        group by 1, 2
      params: {start: ":start", site: ":site"}
      optional: [site]
      fields:
        time: {path: time, type: timestamp}
        site: site
        temp: {path: temp, type: number}
sql: select * from readings
result_columns:
  - {name: time, type: timestamp, grains: all, filterable: true}
  - {name: site, filterable: true, groupable: true}
  - {name: temp, label: Temperature, type: number, measures: [avg, max]}
```

- The query goes to [`/api/v3/query_sql`][v3], as written. `$name` in it is one of `params`, which InfluxDB receives apart
  from the text: a reader's value is never read as SQL. [InfluxDB takes them][params] in conditions, not in place of a
  table, a column or an `interval`.
- `params` and the query must name the same parameters. InfluxDB runs a query without a word about a value it does not
  use, so a forgotten condition would bring every row: yamlboard refuses it when the report loads.
- **An empty parameter** stops the report, unless `optional` lists it: it is then sent as NULL, which the query tests with
  `$site is null`.
- `fields` chooses and types the columns. Without it, each column has the type the JSON gives, and `time` is a timestamp.
  Another column of times needs `{path: ..., type: timestamp}`, or it is text. Keep `fields` when the answer can be empty.

`yamlboard sql` prints the query with its values, and `yamlboard check` runs it.

### A reader's own rows

A [reader value](../concepts/row-level-security.md) is a parameter like another, and always a list:

```yaml
request:
  database: plant
  influx_sql: select time, site, temp from sensor where site in ($sites)
  params: {sites: ":reader_sites"}
  fields: [time, site, temp]
```

yamlboard refuses it outside `in (...)`. InfluxDB has no list parameter, so it is sent `in ($sites__1, $sites__2)` and
one parameter for each value. A reader without a value gets no row, and InfluxDB is not asked.

## InfluxDB 2

The query is in [Flux][flux], and runs in an organization:

```yaml
# datasources.yml
sensors:
  api: https://influxdb2.example.com:8086
  auth: {type: bearer, token: "${INFLUXDB2_TOKEN}"}
```

```yaml
id: machines
title: Machines
parameters:
  - {name: start, label: Since, type: timestamp, default: "2026-12-01"}
  - {name: site, label: Site, default: lyon}
sources:
  readings:
    datasource: sensors
    request:
      org: acme
      flux: |
        from(bucket: "plant")
          |> range(start: params.start)
          |> filter(fn: (r) => r._measurement == "sensor" and r.site == params.site)
          |> filter(fn: (r) => r._field == "temp" or r._field == "n")
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
      params: {start: ":start", site: ":site"}
      fields:
        time: {path: _time, type: timestamp}
        machine: machine
        temp: {path: temp, type: number}
        n: {path: n, type: integer}
sql: select * from readings
result_columns:
  - {name: time, type: timestamp, grains: all, filterable: true}
  - {name: machine, filterable: true, groupable: true}
  - {name: temp, label: Temperature, type: number, measures: [avg, max]}
  - {name: n, label: Count, type: integer, measures: [sum]}
```

- The query goes to [`/api/v2/query`][v2], as written, with `params.name` for a value. The values travel apart, in the
  request's `extern`, as Flux that is already parsed: a text stays a text, whatever a reader types. InfluxDB Cloud
  documents `extern` too, but it was not tried there. A date is sent as its first instant, in UTC or in the board's
  [time zone](time-zone.md).
- Flux does not convert types: compare a `number` parameter with a column of floats, an `integer` one with a column of
  integers.
- `params` and the query must name the same parameters, as for InfluxDB 3. Flux has no empty value: give each parameter a
  `default`, or the report stops when it is empty. `optional` is refused.
- A reader value is an array: `contains(value: r.site, set: params.sites)`.
- An answer is often **several tables**, one per series: their rows are put one after the other, a column that a table
  does not have is NULL. `result` and `table` tell them apart, as does the name given to `yield`.
- **Use `pivot`**, as above, when the query reads several fields. Without it they share the column `_value`: a text and a
  number there are an error.
- An error that InfluxDB meets halfway comes after the first rows, in an answer that looks fine: yamlboard then shows the
  error, not those rows.

## Times, numbers and missing values

- Times are in UTC. InfluxDB keeps nanoseconds and yamlboard microseconds: the last three digits are dropped, not
  rounded. No row is lost: two points of the same microsecond stay two rows, with the same time. To see every digit,
  give the column `type: string`.
- InfluxDB 3 leaves a missing value out of its answer: it is NULL. It also writes NULL, and says nothing, for NaN and
  for an infinite number.
- InfluxDB 2 writes a missing value and an empty text alike: both are NULL, or the column's default if the answer names
  one. NaN and infinite numbers are an error: filter them out in the query.
- Whole numbers keep all their digits, those over 2^63 included.

## Tokens and errors

Write the token as `${VAR}`: it is hidden in errors and in the run log. InfluxDB 3 Core has admin tokens only: whoever
holds one can write too. `influx_sql` itself cannot: InfluxDB refuses `insert` and `drop` there. For InfluxDB 2, create a token that reads the one bucket: Flux can write (`to()`),
and can call another address (`http.post()`).

An error quotes the reason InfluxDB gives, without the reader's values. Timeouts, sizes, retries and `allow_http` (an
address without https, on another machine) are those of [REST APIs](rest-api.md#what-is-refused).

[v3]: https://docs.influxdata.com/influxdb3/core/query-data/execute-queries/influxdb-v3-api/
[flux]: https://docs.influxdata.com/flux/v0/
[v2]: https://docs.influxdata.com/influxdb/v2/query-data/execute-queries/influx-api/
[params]: https://docs.influxdata.com/influxdb3/core/query-data/sql/parameterized-queries/
