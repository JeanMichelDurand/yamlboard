# Build a dashboard

A dashboard is a JSON file in `reports/dashboards/`. Each cell shows one report, seen its own way. Write the reports first: a
dashboard holds no SQL, and a chart can only do what its report allows.

One report often serves several cells: the same rows by month, by region, and as a total. Do not write a report per chart.

This one reads the `sales` report of [report.md](report.md):

```json
{
  "yamlboard_dashboard": 1,
  "name": "Sales overview",
  "description": "Paid orders of the period, in euros.",
  "grid": {"columns": 2, "height": 320},
  "settings": {"period": "last_3_months"},
  "variables": [{"field": "region", "values": []}],
  "cells": [
    {"report": "sales", "title": "Total", "view": {"chart": "kpi", "measures": ["sum_amount", "count"]}},
    {"report": "sales", "title": "By product",
     "view": {"chart": "donut", "row": "product", "measures": ["sum_amount"]}},
    {"report": "sales", "title": "By month and region", "width": 2,
     "view": {"chart": "column-stacked", "row": "order_date", "column": "region", "measures": ["sum_amount"],
              "grains": {"order_date": "month"}}}
  ]
}
```

## A cell's view is not a report's view

The names differ:

| | In a report (`view:`) | In a dashboard cell (`"view"`) |
|---|---|---|
| Group rows | `rows: [order_date]` | `"row": "order_date"` |
| Split | `columns: [region]` | `"column": "region"` |
| Measures | `[{field: amount, aggregation: sum}]` | `["sum_amount"]` |
| Row count | `{field: "*"}` | `"count"` |

- A measure is `<aggregation>_<field name>`: `avg_amount`, `count_distinct_order_id`. The report must offer it.
- What the cell leaves out comes from the report's own view. To take a split away, write `"column": null`.
- Without `"view"`, the cell shows the report as it opens.
- Other keys: `"filters"` (`[{"field": "region", "op": "in", "values": ["North"]}]`), `"grains"`, `"sort_by_value": true`,
  `"axes"`, `"colors"`.

## The whole dashboard

| Key | Meaning |
|---|---|
| `grid` | `columns` from 1 to 6, `height` of a chart in pixels from 150 to 1200 |
| `cells[].width` | How many grid columns the chart takes. Cells fill the grid row by row, in their order |
| `settings.period` | `last_hour`, `last_day`, `last_7_days`, `last_month`, `last_3_months`, `last_year`, `yesterday`, `this_month`, `this_year`, or `custom` with `start` and `end` |
| `settings.grain` | A grain for every date shown |
| `variables` | Filters above the grid, one per field: each chart whose report has that field, filterable, is filtered on it. No values: no filter |
| `colors` | `{"region": {"North": "#2a78d6"}}`, the same on every chart |

- **The `last_…` periods are rolling**: they end now. `last_month` is not the calendar month before, and `last_year` is the last 12
  months. `yesterday`, `this_month` and `this_year` are whole days, months and years. There is no "this quarter". For one, use
  `{"period": "custom", "start": "2026-10-01", "end": "2026-12-31"}`, and tell the person that someone must change the dates.
- The period acts on the report's `ranges`, else on its one filterable date. A period longer than the report's `max_days` rule is
  not applied.
- A variable reaches several reports only if their fields have **the same name**. Name columns alike across reports.
- A cell can have its own `"settings"`, with the same keys and `"hide_partial": true`. They win over the dashboard's, and over the period a
  reader picks above the grid. Use it for a trend over a year beside figures of the month:
  `{"report": "sales", "settings": {"period": "last_year", "hide_partial": true}}`.
- A cell can also have its own `"height"`, in pixels.

## A good layout

Key figures first, side by side on a grid of 3 or 4 columns (one alone at full width is mostly blank), then the trend at full width, then the breakdowns. Six to eight charts at most. One question per chart, said in
its `title`. Ask who reads it and what they decide with it.

A filter for all needs its field in every report. To add a column to a report that exists, check that it repeats no row, and say that you
changed that report.

## A number and its change

`"chart": "kpi"` compares the period with the one just before. A period that is not over is compared with the same part of the one before, up
to now. Its colour comes from `good` in the report's own view. **If the data stops before today, the change is wrong**: the missing days count as zero. Compare the last date of the table
with today. If they differ, say so with the like-for-like change, or end a custom period on the last day that has data.

## Check it

```bash
yamlboard validate reports --strict
```

Without `--strict` it does not read dashboards; with it, `ok     dashboards/overview.json` says that it read one. It names each report, field, measure and key that is wrong. A `warn … left out` line says
that one chart does not take a filter or the period of the dashboard: check that you meant it. It does not run the queries:
`yamlboard check` does, for the view each report opens on. Then look at the page:
<http://localhost:8501>, *Dashboards*. A chart says under its title what it shows.

People can also build and change dashboards by drag and drop, with `yamlboard run reports --edit`.
