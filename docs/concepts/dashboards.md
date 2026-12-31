---
title: "Dashboards"
description: "A yamlboard dashboard is a JSON file that lays out charts from several reports in a grid, with shared periods, grains, filters and colours."
---

# Dashboards

The *Dashboards* page of the board shows a grid of charts, each a report seen through a saved view: its chart,
groups, measures, grains, colours, filters and period. Charts, maps and Gantt charts: no detail, no pivot. A dashboard is a JSON file
in the reports directory's `dashboards/` (and its sub-directories).

![A yamlboard dashboard: stacked monthly sales by region, orders by product as a donut, database activity by wait class](../images/dashboard.png)

## Make a dashboard

Start the board with `yamlboard run REPORTS --edit`, open *Dashboards*, then:

1. Press **New dashboard**, and give it a title.
2. Drag a report from the list onto the grid, or press **+** beside it.
3. Click a chart to set what it shows, beside the grid: its title, the chart, the measures, the grouping, the period. The
   charts below the editor are the real ones.
4. Drag a chart to move it, or its corner to resize it. From the keyboard: arrows move the selected chart, Shift and
   arrows resize it, Delete removes it. The buttons above the grid do the same.
5. Press **Save**. The file is written in `dashboards/`, and the board shows it.

On a report's page, *Send to dashboard*, beside its title, adds the chart as you see it to a new dashboard or to
one that exists, and opens the editor.

**Edit** opens the editor on the dashboard shown. *Save* rewrites its file; if someone changed it meanwhile, nothing is
overwritten and you can save yours as a copy. *Close* writes nothing. Changes not saved
[come back after a reload](../how-to/edit-reports.md#changes-not-saved), and are lost when the browser tab is closed. A chart whose report is missing or broken is kept as the file has it.

The editor starts from the file: a period picked while reading the dashboard is not in it. *Save* writes what you
changed; the rest stays as the file has it, with what yamlboard does not know and the charts it cannot draw. *Close*
asks first. 200 charts at most can be put on a dashboard; a file that has more keeps them.

With a [storage](../how-to/storage.md) and sign-in, *Save* keeps the dashboard for its author without `--edit`, and who has the
profile for it can share it with everyone.

Without `--edit` nor storage, the editor is the same, and **Download** replaces *Save*: put the file in `dashboards/` to list it. A chart that points at
a saved view file still does in the file downloaded: it opens from `dashboards/`, beside its views, not from your disk.

## The file

```json
{
  "yamlboard_dashboard": 1,
  "name": "Overview",
  "grid": {"columns": 2, "height": 300},
  "cells": [
    {"view": "views/sales-by-region.json"},
    {"report": "sales", "title": "Orders by product", "view": {"chart": "donut", "row": "product", "measures": ["count"]}},
    {"report": "ash-activity", "title": "Database activity by wait class", "width": 2}
  ]
}
```

| Key | Meaning |
|---|---|
| `name`, `description` | The page's title and the line under it |
| `grid.columns`, `grid.height` | Charts per row, 1 to 6 (default 2); each chart's height in pixels, 150 to 1200 (default 320) |
| `cells[]` | The charts, filling the grid row by row: `view` (a saved view file, or one report's part written in), `report`, `title`, `width`, `height`, `settings` |
| `settings` | For every chart: `period`, `grain`, `chart`, `hide_partial`, `trim_empty`, `sort_by_value`; a cell's own `settings` win |
| `variables` | Filters on the whole dashboard: each chart whose report filters on the field is filtered on it. On a date field, `values` are its first and last day, and the page shows one date picker for all the charts |
| `colors` | A value's colour on every chart, by field |

The period sets the date range of a report that has one (`ranges`). In a report with none it filters a date field: the
one the chart is grouped by, else the only one that is `filterable`, in place of the dates the saved view keeps on that
field. A chart with no such field, or with several and grouped by none, is not filtered and says so. A dashboard
filter with values on the same date field wins over the period.

The address of the page has the dashboard's name and the period, the grain and the filters picked, so
[a link you copy](../how-to/share-a-link.md#a-dashboard) opens the same view.

On the page, readers change the period, the date step and one filter for each of `variables`. The page keeps all of it while the session lasts, and the download icon saves the dashboard as shown:
put the file in `dashboards/` to make it everyone's. Two dashboards of the same name are listed with their files' names. A cell that cannot be drawn (no such report, a missing view
file) says why; the others are drawn. The cells' queries run four at a time.
The *HTML page* icon writes the charts and their figures in [one file](../how-to/export.md#an-html-file) that opens without the board. With sign-in, a dashboard drops the
charts of reports the reader may not see. The example is
[`examples/reports/dashboards/overview.json`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/reports/dashboards/overview.json).

## What a cell says

Under its title a cell says what it shows: the chart, its period with its dates, and every filter it runs with, the saved view's
and the dashboard's filters (`Region: North, South`, `Amount: 10 to 50`, `City is empty`; a long list reads
`A, B, C, D +7`). When its report cannot be filtered on one that has a value, it says *Dashboard filter
not applied: Region*: only the report's own filters and SQL limit its figures. When it cannot take the period, it says *Period not applied:
Last hour*. Emails and HTML files say both too. A dashboard filter that no chart's report can be filtered on any more is not shown to readers; the editor names it. A legend of many values wraps into rows to the cell's width.

## Maps

A cell of a report with a `map` section draws the report's map in place of a chart when its saved view was on the Map
without the Chart (`"views": {"basic": ["Map"]}` in the cell's `view`), or when the view has no `rows`, as the Reports
page opens it. The map shows the view's first measure (a count, sum, average, min or max) over the cell's period and
filters, as points or gathered by the report's `map.mode`, and has the cell's height. A view saved on both the Map and the Chart draws the chart: a cell is one picture.

## Graphs

A cell of a report with a `graph` section draws its links when its view says so: a view saved on the Graph without the
Chart (`"views": {"basic": ["Graph"]}` in the cell's `view`), or *View: Graph* in the editor. It never does by itself, so
a dashboard made before keeps what it shows. A report whose own page opens on the Graph is added as a graph.

The graph is scaled to the cell. When its names would be too small to read, the cell wraps it into lines, then keeps the
heaviest links that fit and says how many there are: the report has them all. With no link, it says *No links to show*.

## Gantt charts

A cell of a report with a `gantt` section draws its schedule in the same way: when its saved view was on the Gantt without
the Chart (`"views": {"basic": ["Gantt"]}`), or when the view has no `rows`. It scrolls when its lines are higher than the
cell. A report with both a map and a schedule opens on the schedule.
