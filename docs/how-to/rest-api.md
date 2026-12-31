---
title: "REST API data in a report"
description: "Declare a REST API in datasources.yml and call it from a yamlboard report: sign-in, parameters sent as values, paging, column types, limits and what is refused."
---

# REST APIs

A report can read an API as it reads a database. The author writes the address and the request; a reader fills the
report's parameters, filters and groups. [ServiceNow](servicenow.md), [GraphQL](graphql.md), [InfluxDB](influxdb.md),
[Neo4j](neo4j.md) and [ArangoDB](arangodb.md) use the same route.

!!! note
    This was tested against a stand-in server on the same machine, on no real API yet. Compare the number of rows
    with what the API's own pages show before you rely on a report.

## The datasource

In `datasources.yml`, an entry with `api` in place of a database URL:

```yaml
crm:
  api: https://crm.example.com/v2
  auth: {type: bearer, token: "${CRM_TOKEN}"}
  headers: {X-Api-Version: "2"}
  timeout: 30          # seconds for one request
  total_timeout: 300   # seconds for all the pages, waits included
```

`${VAR}` is read from the environment when a request is sent, `${file:/path}` from [a file](../concepts/datasources.md#secrets-from-files). Give the account read-only rights: yamlboard cannot roll
back what a request does. Certificates are checked against the machine's own list; for a company's certificate
authority, set `SSL_CERT_FILE`.

| `auth` | Keys |
|---|---|
| `type: bearer` | `token` |
| `type: api_key` | `header` (such as `X-Api-Key`), `key` |
| `type: basic` | `user`, `password` |
| `type: oauth2` | `token_url`, `client_id`, `client_secret`, optional `scope`; `credentials: header` sends the id and the secret as a Basic header and not in the body |

A key goes here, or in `headers`, never in a report's `request`: `${VAR}` is not read there, and is sent as it is written. An API that takes its
key only in the address (`?api_key=…`) or in the body is not supported yet.

`oauth2` is the client credentials grant: the application signs in, not the reader. The token is kept until it
expires, and asked for once more when the API refuses it (401).

## The request

```yaml
id: orders
title: Orders
parameters:
  - {name: start, type: date, default: "2026-12-01"}
sources:
  orders:
    datasource: crm
    request:
      path: /orders
      query: {created_from: ":start", status: open}
      records: data.items
      fields:
        id: id
        customer: customer.name
        amount: {path: amount, type: number}
        created: {path: created_at, type: timestamp}
      paging: {type: next_link, path: links.next}
sql: select * from orders     # DuckDB's SQL, on the rows of the answer
result_columns:
  - {name: id}
  - {name: customer, filterable: true, groupable: true}
  - {name: amount, type: number, measures: [sum]}
  - {name: created, type: timestamp, grains: all}
```

- `path` is added to the datasource's address. `query` holds what follows the `?`. `body` is sent as JSON, by POST.
- `records` is the path to the rows in the answer; without it, the answer itself. An object is one row.
- `error` is the path to an error that the API reports in a 200 answer.

Quote a value that starts with a colon: `":start"`.

### Parameters

`:name` stands for a report parameter in `path`, `query` and `body`. Its value is encoded: it cannot change the host,
add a segment to the path, a name to the query or a header.

- **A value that is only a parameter** (`team: ":team"`) can hold any text. In `body`, a number stays a number, with
  all its digits.
- **A parameter inside a longer text** (`q: "status=open,team=:team"`) may hold letters, digits and `_-.@` only,
  so that a reader cannot add a condition in the API's query language. A character that some servers read as another
  one, such as a full-width `/`, is refused. `allow_in_text: " "` allows spaces too. Add only
  characters that mean nothing in that language.
- **A parameter without a value stops the request.** Left out, a filter would bring every row. List a parameter in
  `optional` to leave its value out when the reader gives none; it must then be a whole value.
- **A list** (a [reader's values](../concepts/row-level-security.md)) repeats the name in `query`, is a list in
  `body`, and is written with commas inside a longer text.
- `timestamps` says how a timestamp is written, in UTC: `iso` (default, `2026-12-29T08:00:00Z`), `space`
  (`2026-12-29 08:00:00`), `epoch` or `epoch_ms`.
- `\:` is a colon: `"at 8\:30"`.

### Days counted from today

A request that keeps to the last 180 days, whatever the reader picks:

```yaml
request:
  path: /tickets
  query: {changed_from: ":since"}
  dates: {since: today-180d}      # 2026-07-03, on 2026-12-30
```

`today`, `today-180d` or `today+7d` is a day in UTC, or in the board's [time zone](time-zone.md). With ` 00:00`, as `today-180d 00:00`, it is
the timestamp of that day's first instant, written as `timestamps` says: `2026-07-03T00:00:00Z`, or `2026-07-02T22:00:00Z` with
`time_zone: Europe/Paris`. Prefer it when the API filters on a time: given a plain day, the API counts it in a zone of its own. The name is then used as a parameter is, and is not one of the report's: a report
with a parameter of the same name is refused. The rows are asked for again
when the day changes.

### Columns

`fields` chooses the columns: a list of names, or `column: path`. A path goes into objects and lists: `customer.name`,
`labels.0`. A value that is not there is NULL.

`type` converts it: `string`, `integer`, `number`, `decimal`, `boolean`, `date` or `timestamp`. A time without a zone
is read as UTC, an empty text becomes NULL except in a `string`. A value that does not fit is an error that names the
row. Give the types: many APIs send numbers and dates as text, and an empty answer has no other.

A JSON number without a type is a double when it has a point or an exponent, as `type: number` is: about 16 digits.
`decimal`, `integer` and `string` keep every digit: use `decimal` for amounts that must add up to the cent. A `string`
holds the number, not its spelling: `1e5` is `1E+5`. A number too large for its column (`1e999`), and `NaN` or
`Infinity`, are errors.

Without `fields`, every value becomes a column: `{customer: {name: Ann}}` is `customer_name`, and a list is its JSON
text.

`types` on the source says the same for `fields` given as a list of names: `types: {amount: number}`.

## With a database, or another API

A request is one of the report's `sources`, so it [joins the others](join-datasources.md): an API's tickets with a
database's hours, for instance.

```yaml
sources:
  tickets:
    datasource: crm                                  # an API: `request`
    request: {path: /tickets, fields: [id, title]}
  logged:
    datasource: timelog                              # a database: `sql`
    sql: select ticket, sum(hours) as hours from entry group by ticket
sql: select t.title, l.hours from tickets t left join logged l on l.ticket = t.id
```

Changing a filter, a grouping or a chart queries the rows already loaded. Changing a parameter that the request binds,
the refresh button, or the end of the report's [`cache`](cache.md) sends it again. An API that limits its requests
deserves a longer cache: `cache: 1h` beside `api`, or in the report.

## A reader's own rows

`:reader_<name>` holds the [signed-in reader's values](../concepts/row-level-security.md), in `query`, `body` or
`variables`:

```yaml
request:
  path: /tickets
  query: {region: ":reader_regions"}
  fields: [id, title, region]
```

- The API does the filtering: check, as two readers, that it does. One that ignores a name it does not know sends
  every row.
- A reader without a value gets no row, and no request is sent. `fields` is required: it then gives the columns.
  `:reader_<name>` is refused in `path` and in `optional`.
- Rows loaded for one reader serve only readers with the same values.

## Try it

```bash
yamlboard validate reports        # the files only: no request, no secret needed
yamlboard sql reports/orders.yml  # the first request, with its values; nothing is sent
yamlboard check reports           # sends the requests, and shows warnings
```

Read what `check` warns about: a first page without its paging key, a next page nobody asked for, a column of `types`
that no row has.

[`examples/api/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/api) has a ServiceNow report joined
with a database, and a GraphQL one. Their addresses are placeholders. [yamlboard lite](../concepts/lite.md) refuses
these reports.

## Paging

| `paging` | For an API that |
|---|---|
| `{type: offset, offset: offset, limit: limit, size: 100}` | takes the number of rows to skip |
| `{type: page, page: page, size_param: per_page, size: 100}` | takes a page number, from `first` (1) |
| `{type: next_link, path: links.next}` | gives the next page's address in its answer |
| `{type: link_header}` | gives it in a `Link` header |
| `{type: cursor, cursor: meta.next, param: cursor}` | gives a cursor to send back; `more` is the path to whether there is a next page |

- With `offset` and `page`, name the total if the API gives one: `total: meta.count`, or `total_header: X-Total-Count`.
  The number of rows is then checked against it. When the last page is full, or the only one, one more request asks for
  the page after it: some APIs give the number of rows of the page and call it the total, or stop counting at a limit.
  An API that answers 400 or 404 there says that the list ends; after anything but a 404 or a 416, `check` warns.
  One that gives its last page again is accepted, with a warning, when the rows read are as many as the total: compare
  that total with the API's own pages once, as an API that ignores the paging values looks the same.
- Without a total, pages are read until one is empty or not found (404). When the API gives fewer rows a page than
  `size`, `offset` goes on from the rows received; `page` cannot, and is an error.
- An API that rounds the offset down to the start of a page gives rows it has given already, which is an error: use
  `page`, or name the total.
- `hidden_rows: true` (with `offset`) is for an API whose total counts rows the account may not read: fewer rows than
  the total is then a warning.
- `into: body` puts the values in the body.
- With `next_link`, `link_header`, and `cursor` without `more`, a list ends when the answer names no next page, and a
  wrong path looks almost the same. When the first page does not hold the key at all, or has no `Link` header, `check`
  and the log have a warning. Give `size`, the number of rows the request asks for per page: the same thing on a full
  page is then an error. An API that sends no `Link` header for a list of one page is refused too when the list has
  exactly `size` rows: leave `size` out for it.
- Without `paging`, one request is sent. Check what the API does with a long list: many send its first page only. The
  log has a warning when a `Link` header names a next page; other APIs say nothing.
- Have the API sort by a unique value, or a row can move between two pages.

## What is refused

A report shows the whole answer or an error, never a part of it.

- An `http://` address, unless it is this machine or the datasource has `allow_http: true`.
- A redirect or a next page on another host, scheme or port: it would receive the credentials.
- An answer over 200,000 rows (`max_rows` on the source changes it) or 100 MB once decompressed, over `max_pages`
  (200), or over the timeouts, however slowly the server sends it. Only the look-up of the host's name has the
  system's own limit.
- A paging that comes back to a page already read, or gives the same rows twice in a row: the API ignores the paging
  values. Two pages of different rows can look alike when they hold few fields: ask the API for the id too.
- Fewer rows than the total, more rows than the total, or a total that goes down while the pages are read.
- More than 5 million values, rows by columns: a list whose rows all have other keys fills the memory. Choose the
  columns with `fields`. Without `fields`, also more than 1,000 columns, or a column's name over 1,000 characters.
- An answer (one page) of more than 8 million values, counted by its commas, `{` and `[`, those inside texts included,
  or whose objects have more than a million different names. Just under these limits, an answer can take 1.5 GB of memory.
  200,000 rows of 24 values pass. Ask the API for fewer columns, or for smaller pages.
- A part of an answer (206), and an answer that is not ready (202).
- An answer that is not JSON, such as a sign-in page.

After a 429 or a 503, the request is sent again up to three times, after the time `Retry-After` gives. More than
30 seconds is an error that says how long.

An error names the request as the author wrote it, and quotes the reason the API gives, 200 characters at most: that
text can repeat a value the reader typed. The [run log](run-log.md) has the request, the parameters' values as for
SQL, and `<reader value>` for a signed-in reader's. When such a value was sent, the log and `yamlboard test` keep the status
and leave [the API's own words](run-log.md#a-query-with-reader-values) out. The reader's page shows them, with
`<reader value>` where the API quotes that value; when the value has fewer than four characters, what the API says is left out
there too, and the error tells so: `(its reason holds a short value of the reader's: left out)`. The same goes for a setting
that short that a variable holds, such as `v2` in `api: https://crm.example.com/${VERSION}`:
`(its reason holds a short setting: left out)`. Write a setting that is no
secret in the file itself, and the reason is shown. The datasource's secrets are removed from both,
the token of an `oauth2` sign-in and the path of an address held in a variable (`api: ${CRM_URL}`) included. An error of
the report's own SQL, on the rows of the answer, can still quote a value of those rows.
