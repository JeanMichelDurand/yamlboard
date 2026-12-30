---
title: "Chart ServiceNow tickets with yamlboard"
description: "Read ServiceNow tables through the Table API in a yamlboard report: OAuth client credentials, paging, dates in UTC, display values, and an incident report to start from."
---

# ServiceNow

yamlboard reads a ServiceNow table through its [Table API][table], as a [REST API datasource](rest-api.md).

!!! warning
    None of this has run on a real ServiceNow instance: the tests use a stand-in. The request follows ServiceNow's
    documentation and, where a link goes to its community, what users report there; both were read as search extracts,
    not in full. Compare the number of rows with the list in ServiceNow before you rely on a report.

## Sign in

Use an account of its own, with read access to the tables of the reports only, and **its time zone set to GMT** (see
[Dates](#dates)). With OAuth client credentials:

1. A ServiceNow administrator allows the grant: the system property
   `glide.oauth.inbound.client.credential.grant_type.enabled`, [`false` by default][property].
2. They register an OAuth application for external clients and set its *OAuth Application User* to that account: the
   requests have its rights.
3. The id and the secret go in the environment:

```yaml
# datasources.yml
servicenow:
  api: https://example.service-now.com
  auth:
    type: oauth2
    token_url: https://example.service-now.com/oauth_token.do
    client_id: ${SERVICENOW_CLIENT_ID}
    client_secret: ${SERVICENOW_CLIENT_SECRET}
```

[The token request][grant] is a POST to `oauth_token.do`. Without OAuth, `auth: {type: basic, user: ..., password:
"${SERVICENOW_PASSWORD}"}` signs in with the account's password.

## A report on incidents

```yaml
id: incidents
title: Incidents opened
parameters:
  - {name: start, type: timestamp, default: "2026-12-01T00:00:00Z", required: true}
sources:
  incidents:
    datasource: servicenow
    request:
      path: /api/now/table/incident
      query:
        sysparm_query: "opened_at>=:start^ORDERBYsys_id"
        sysparm_fields: number,priority,assignment_group.name,opened_at,resolved_at
        sysparm_display_value: "false"
        sysparm_exclude_reference_link: "true"
      timestamps: space
      records: result
      error: error
      fields:
        number: number
        priority: {path: priority, type: integer}
        team: assignment_group.name
        opened_at: {path: opened_at, type: timestamp}
        resolved_at: {path: resolved_at, type: timestamp}
      paging:
        type: offset
        offset: sysparm_offset
        limit: sysparm_limit
        size: 1000
        total_header: X-Total-Count
        hidden_rows: true
sql: select * from incidents
result_columns:
  - {name: number}
  - {name: priority, type: integer, filterable: true, groupable: true}
  - {name: team, filterable: true, groupable: true}
  - {name: opened_at, type: timestamp, filterable: true, grains: all}
  - {name: resolved_at, type: timestamp}
```

To put the hours of a time log beside the tickets, add the database as a second source:
[`examples/api/ticket_time.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/api/ticket_time.yml)
does, and [joining datasources](join-datasources.md) explains it. `yamlboard check` runs the report and shows what it
warns about.

For thirteen ready-made reports on incidents, see the [project and support pack](work-pack.md#servicenow).

## Paging

- `sysparm_limit` is the number of rows of a page, [10,000 by default][limit]; `sysparm_offset` is the number to skip.
- `X-Total-Count` is the number of rows the query finds. It [counts rows the account may not read][acl], which the
  pages leave out: `hidden_rows: true` accepts fewer rows than the total, and `check` and the log have a warning with
  both numbers. An instance that gives fewer rows a page than `size` looks the same, so a page shorter than `size` is
  checked with one more request, until one of these finds rows to compare. If none does, only that warning tells:
  compare its two numbers with what the account may read. A record edited during the check can cause an error; try
  again.
- `ORDERBYsys_id` keeps the rows in one order, [so that none is read twice][order] or missed. A record created
  or deleted between two pages can still move the others: read closed periods when the count must be exact.
- ServiceNow also gives the next page in a [`Link` header][rest]. `paging: {type: link_header}`, with `sysparm_limit`
  in `query`, follows it. Give it `size` too, the same number: a full first
  page without the header is then an error, a list of exactly `size` rows included if the instance sends no header for a
  single page.
- An administrator can [limit the requests of an hour][rate]. ServiceNow then answers 429 with the time to wait; over
  30 seconds, the report shows it as an error.

## Dates

- With `sysparm_display_value: "false"` (the default), a value is what the database holds: [a time in UTC][utc], as
  `2026-12-29 08:00:00`. With `"true"`, it is written for the account, in its time zone and format, and `type:
  timestamp` may misread it or refuse it.
- A time in `sysparm_query` is [read in the account's time zone][query-zone], according to users. That is why the
  account's must be GMT; check a report against the list once. `timestamps: space` writes the format ServiceNow expects:
  [with a `Z`, some users got no rows][zulu].

## Labels, references and conditions

- `"false"` gives a choice's value (`priority` 1), `"true"` its label (`1 - Critical`), and `all` both: the path is then
  `priority.display_value` or `priority.value`.
- A reference holds an id. Ask for a field of the record it points to: `assignment_group.name`.
- Name in `sysparm_fields` what `fields` reads: a field left out is NULL in every row.
- **A condition ServiceNow does not understand is ignored**, a misspelt field for instance, and [the others alone choose
  the rows][invalid]. If a condition limits what a reader may see, ask for the system property
  `glide.invalid_query.returns_no_rows`, and check the report as two readers. ServiceNow says it does not cover every
  case.
- `^` starts a condition, so a reader's text inside `sysparm_query` cannot hold one. For names with spaces, add
  `allow_in_text: " "`. Never write `sysparm_query: ":name"`: the reader would write the whole query.

[table]: https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html
[rest]: https://www.servicenow.com/docs/bundle/xanadu-api-reference/page/integrate/inbound-rest/concept/c_RESTAPI.html
[rate]: https://www.servicenow.com/docs/r/api-reference/rest-api-explorer/inbound-REST-API-rate-limiting.html
[property]: https://www.servicenow.com/docs/r/platform-security/authentication/create-cc-sys-prop.html
[grant]: https://www.servicenow.com/docs/r/platform-security/authentication/client-credentials-grant-workflow.html
[limit]: https://www.servicenow.com/community/developer-forum/what-is-the-limit-for-results-on-rest-table-api/m-p/1587156
[acl]: https://www.servicenow.com/community/developer-forum/table-api-sys-user-is-not-returning-all-accounts-or-retuned/m-p/1373779
[order]: https://www.servicenow.com/community/developer-forum/table-rest-api-returns-duplicates-inconsistent-data-sets/m-p/1512833
[utc]: https://www.servicenow.com/community/developer-forum/how-to-query-table-with-utc-timestamp/m-p/1639984
[query-zone]: https://www.servicenow.com/community/developer-forum/is-there-any-way-to-query-the-rest-api-using-utc-dates/m-p/1431782
[zulu]: https://www.servicenow.com/community/developer-forum/table-api-not-returning-response-when-z-is-included-in-timestamp/m-p/3481953
[invalid]: https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html
