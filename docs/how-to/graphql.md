---
title: "Chart the answer of a GraphQL API"
description: "Call a GraphQL API from a yamlboard report: the query, its variables filled by the report's parameters, cursor paging with pageInfo, and errors in a 200 answer."
---

# GraphQL APIs

A GraphQL API is a [REST API datasource](rest-api.md) whose request holds a query: sign-in, columns, limits and
refusals are the same.

!!! note
    This was tested against a stand-in server on the same machine, on no real GraphQL API yet.

```yaml
# datasources.yml
tracker:
  api: https://tracker.example.com
  auth: {type: bearer, token: "${TRACKER_TOKEN}"}
```

```yaml
id: open_issues
title: Open issues
parameters:
  - {name: team, required: true}
sources:
  issues:
    datasource: tracker
    request:
      path: /graphql
      graphql: |
        query($team: String!, $after: String) {
          issues(team: $team, first: 100, after: $after) {
            nodes { id title createdAt assignee { name } }
            pageInfo { hasNextPage endCursor }
          }
        }
      variables: {team: ":team"}
      records: data.issues.nodes
      fields:
        id: id
        title: title
        assignee: assignee.name
        created: {path: createdAt, type: timestamp}
      paging:
        type: cursor
        param: after
        cursor: data.issues.pageInfo.endCursor
        more: data.issues.pageInfo.hasNextPage
sql: select * from issues
result_columns:
  - {name: id}
  - {name: title}
  - {name: assignee, filterable: true, groupable: true}
  - {name: created, type: timestamp, grains: all}
```

[`examples/api/open_issues.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/api/open_issues.yml)
is this report. `yamlboard check` runs it; to join it with a database, add a [source](join-datasources.md).

- The query is sent as written. A report parameter goes in `variables`, never in the query's text: `:name` there is
  GraphQL's own.
- `param` names the variable that takes the cursor. The first page is asked for without it, so declare it without `!`.
- `pageInfo { hasNextPage endCursor }` is the
  [cursor connections specification](https://relay.dev/graphql/connections.htm), which many APIs follow. Keep `more`: a
  wrong path is then an error, not a list that stops at its first page.
- `errors` in the answer stops the report, even with a 200 and some data: servers [often answer
  200](https://graphql.org/learn/serving-over-http) with a part of what was asked. `error` names another path.
- A list inside a row (`labels { nodes { name } }`) is a column of JSON text. Its own pages are not read.
- Use an account that can only read: a mutation would run each time the report does.
