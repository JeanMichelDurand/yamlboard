---
title: "Run a slow report on request"
description: "run: on_request in a report's YAML: the board opens it without a query, and runs it when its reader presses Run. What counts as a request, Cancel, and what dashboards, alerts, exports and links do."
---

# Run a slow report on request

A report runs as soon as it is opened. For a query of several minutes, or one that is billed by what it reads, let its reader ask for it:

```yaml
id: yearly-balance
title: Yearly balance
run: on_request        # default: on_open
```

## What the reader sees

- The report opens with its parameters and its filters, and a **Run** button. No query is sent, with one exception: the names of the
  values filtered on, when the field has a [list to search](search-a-long-list.md) of its own.
- After *Run*: the seconds that pass and **Cancel**, then the report. On PostgreSQL, DuckDB and SQLite, *Cancel* stops the query. On the other databases the page stops
  waiting, and the query goes on to its end or to its [time limit](query-timeout.md).
- *Run* is for the parameters, the period and the filters as they are. Once one of them changes, the figures go and the button is back. The
  grouping, the chart, the sort and the pages ask for nothing: each may still send its own query.
- A period that ends now ends when *Run* was pressed, until the next *Run*.
- A filter's values are typed, as a list of them would run the report, or searched if the field has a list of its own.
- A result that is in the board's memory for exactly these choices, run by a reader with the same rights, is shown at once, with the time it was read. It stays there as long
  as the [cache](cache.md) would keep it, within the memory of `YAMLBOARD_RESULTS_MB`.
- With a [`version`](cache.md), new data does not run the report again. What is on the page stays, and says from when it is and that newer data is there. *Run* is offered
  beside it. A view that the reader opens then (another grouping) is read from the data as it is now, and its own line says so.

A link opens the report with its filters and does not run it. There is no automatic refresh.

## Elsewhere

| Where | What happens |
|---|---|
| A dashboard | The chart says *Not run*, and its icon opens the report. So does the dashboard's HTML page. Its variables leave this report's values out |
| A [frame in your application](embed.md) | The same button as on the board |
| `prepare` in `board.yml` | Leaves it out, and `yamlboard validate` says so: preparing it would run it each time the data changes |
| A dashboard [sent by email](send-dashboards.md) | Runs it |
| `yamlboard export`, `check`, `test`, and an alert written in the report | Run it: the command, or its schedule, is the request |
| An [alert that a reader sets](reader-alerts.md) | Refused, as it would run the query each time it is checked |
| yamlboard lite, `yamlboard dev` | The button, without *Cancel* in lite |
