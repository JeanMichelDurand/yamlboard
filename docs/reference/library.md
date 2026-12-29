---
title: "Python library"
description: "Use yamlboard from Python without the board: open a workspace of reports, build and run the aggregate SQL of a view, and draft a report from a query."
---

# Python library

The query builder works without Streamlit. Every value is a bound parameter, and a request the report's fields do
not allow is refused with `NotAllowed`.

```python
from yamlboard import query as q
from yamlboard.engine import Workspace, columns_for, dialect_of, engine_for, run
from yamlboard.schema import Aggregation, Grain

ws = Workspace.open("reports")
report = ws.reports["sales"]
engine = engine_for(ws.url(report))
params = {"start": "2026-01-01", "end": "2026-06-30"}
stmt = q.aggregate(report, dialect_of(engine), params,
                   filters=[q.Filter("region", "in", ("North", None))],
                   rows=[q.Group("order_date", Grain.MONTH)],
                   measures=[q.Measure("amount", Aggregation.SUM)],
                   columns_map=columns_for(engine, report, params))   # match names ignoring case
df = run(engine, stmt)
```

For a report that [joins several datasources](../how-to/join-datasources.md), the engine is a DuckDB with their rows,
loaded for these parameters: `engine = sources.engine_at(q.place(report, ws.url(report), params))`, with
`from yamlboard import sources`. It works for any other report too.

Drafting a report from a query, without the dev app:

```python
from yamlboard import discover
from yamlboard.engine import engine_for

engine = engine_for(discover.to_url("jdbc:duckdb:data/w.duckdb"))
sql = "select * from sales.orders"
print(discover.to_yaml(discover.draft_report(sql, discover.preview(engine, sql), "Orders")))
```

Dates and times are ISO-8601 in UTC, in and out ([Dates, times and grains](../concepts/time.md)). Every statement run
through `run` is logged with its UUID ([run log](../how-to/run-log.md)).
