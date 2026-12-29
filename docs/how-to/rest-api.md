---
title: "Chart the answer of a REST API"
description: "Declare a REST API in datasources.yml and call it from a yamlboard report: sign-in, parameters sent as values, paging, column types, limits and what is refused."
---

# REST APIs

A report can read an API as it reads a database. The author writes the address and the request; a reader fills the
report's parameters, filters and groups. [ServiceNow](servicenow.md) and [GraphQL](graphql.md) use the same route.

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

`${VAR}` is read from the environment when a request is sent. Give the account read-only rights: yamlboard cannot roll
back what a request does. Certificates are checked against the machine's own list; for a company's certificate
authority, set `SSL_CERT_FILE`.

| `auth` | Keys |
|---|---|
| `type: bearer` | `token` |
| `type: api_key` | `header` (such as `X-Api-Key`), `key` |
| `type: basic` | `user`, `password` |
| `type: oauth2` | `token_url`, `client_id`, `client_secret`, optional `scope`; `credentials: header` sends the id and the secret as a Basic header and not in the body |

`oauth2` is the client credentials grant: the application signs in, not the reader. The token is kept until it
expires, and asked for once more when the API refuses it (401).

## The request

```yaml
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
sql: SELECT * FROM orders
fields:
  - {name: customer, filterable: true, groupable: true}
  - {name: amount, type: number}
  - {name: created, type: timestamp, grains: all}
```

- `path` is added to the datasource's address. `query` holds what follows the `?`. `body` is sent as JSON, by POST.
- `records` is the path to the rows in the answer; without it, the answer itself. An object is one row.
- `error` is the path to an error that the API reports in a 200 answer.

Quote a value that starts with a colon: `":start"`.

### Parameters

`:name` stands for a report parameter in `path`, `query` and `body`. Its value is encoded: it cannot change the host,
add a segment to the path, a name to the query or a header.

- **A value that is only a parameter** (`team: ":team"`) can hold any text. In `body`, a number stays a number.
- **A parameter inside a longer text** (`q: "status=open,team=:team"`) may hold letters, digits and `_-.@` only,
  so that a reader cannot add a condition in the API's query language. `allow_in_text: " "` allows spaces too. Add only
  characters that mean nothing in that language.
- **A parameter without a value stops the request.** Left out, a filter would bring every row. List a parameter in
  `optional` to leave its value out when the reader gives none; it must then be a whole value.
- **A list** (a [reader's values](../concepts/row-level-security.md)) repeats the name in `query`, is a list in `body`, and
  is written with commas inside a longer text.
- `timestamps` says how a timestamp is written, in UTC: `iso` (default, `2026-12-29T08:00:00Z`), `space`
  (`2026-12-29 08:00:00`), `epoch` or `epoch_ms`.
- `\:` is a colon: `"at 8\:30"`.

### Columns

`fields` chooses the columns: a list of names, or `column: path`. A path goes into objects and lists: `customer.name`,
`labels.0`. A value that is not there is NULL.

`type` converts it: `string`, `integer`, `number`, `boolean`, `date` or `timestamp`. A time without a zone is read as
UTC, an empty text becomes NULL except in a `string`. A value that does not fit is an error that names the row. Give the
types: many APIs send numbers and dates as text, and an empty answer has no other.

Without `fields`, every value becomes a column: `{customer: {name: Ann}}` is `customer_name`, and a list is its JSON text.

## Paging

| `paging` | For an API that |
|---|---|
| `{type: offset, offset: offset, limit: limit, size: 100}` | takes the number of rows to skip |
| `{type: page, page: page, size_param: per_page, size: 100}` | takes a page number, from `first` (1) |
| `{type: next_link, path: links.next}` | gives the next page's address in its answer |
| `{type: link_header}` | gives it in a `Link` header |
| `{type: cursor, cursor: meta.next, param: cursor}` | gives a cursor to send back; `more` is the path to whether there is a next page |

- With `offset` and `page`, name the total if the API gives one: `total: meta.count`, or `total_header: X-Total-Count`.
  Without it, one more request finds the empty page that ends the list.
- `into: body` puts the values in the body.
- Without `paging`, one request is sent. Check what the API does with a long list: many send its first page only, and
  nothing in the answer tells yamlboard so.
- With `next_link`, `link_header`, and `cursor` without `more`, no next page means the end: a wrong path looks the same.
  Check the number of pages in the [run log](run-log.md) once.
- Have the API sort by a unique value, or a row can move between two pages.

## What is refused

A report shows the whole answer or an error, never a part of it.

- An `http://` address, unless it is this machine or the datasource has `allow_http: true`.
- A redirect or a next page on another host, scheme or port: it would receive the credentials.
- An answer over the limit of rows or bytes (counted once decompressed), over `max_pages` (200), or over the timeouts.
- A paging that comes back to a page already read, pages that hold fewer rows than asked for with more after them, and
  fewer rows than the total.
- An answer that is not JSON, such as a sign-in page.

After a 429 or a 503, the request is sent again up to three times, after the time `Retry-After` gives. More than
30 seconds is an error that says how long.

Errors and the log show the request as written, with neither the parameters' values nor the secrets.
