---
title: "Views and charts"
description: "The view a yamlboard report opens on, its chart types, several measures in a combo chart, empty cells, axes, maps, graphs and Gantt charts."
---

# Views and charts

`view` is what a report opens on. Readers can change everything the fields allow; the view only picks the start.

```yaml
view:
  rows: [order_date]
  chart: column
  measures:
    - {field: amount, aggregation: sum}
    - {field: "*", chart: line, axis: secondary}   # the row count, a line on the right
  empty: zero
  axes:
    primary: {units: thousands, prefix: "$"}
```

`rows` and `columns` name fields with `groupable_rows` and `groupable_columns`; the board groups rows by one field
and splits columns by one, and opens on the first of each. `filters` are the filters it opens with (readers can
remove them). `hide_partial: true` opens with *Hide partial periods* checked.

## Charts

`column`, `column-stacked`, `column-percent`, `bar`, `bar-stacked`, `bar-percent`, `line`, `area`, `pie`, `donut`. A
percent chart stacks each column or bar to 100%. A pie or a donut has one dimension, its slices: the board hides
*Split columns by*. Colours come from the field's `colors`, or `view.color` for a chart with one series; a value
without one takes the palette's colour, which avoids red (kept for errors). Readers override colours on the board.

## Several measures

Several measures are drawn over the row group, one series each in one legend, never split. Each one can have its own
`chart` (`column`, `line` or `area`) and its `axis` (`primary`, or `secondary` on the right): a combo chart.

## Empty cells

`view.empty` (Excel's *Hidden and empty cells*) decides what a period with no rows shows: `gaps` (default: nothing
drawn, a line breaks), `zero` (a count or a sum reads 0; an average, min, max or median of no rows stays a gap),
`connect` (a line runs from one point to the next). `trim_empty: true` runs the time axis from the first period with
data to the last. The pivot and the downloads hold the result's rows only.

## Axes

`view.axes.primary` and `view.axes.secondary` take `min` and `max`, `log: true`, `units` (`thousands`, `millions`,
`billions`, `percent`), `decimals` (0 to 6), `prefix` and `suffix`. A min not below the max, or a log scale's bound
at or below zero, is refused at load.

## Maps

A `map` section names the fields that place a row, in WGS84 degrees, and offers the Map view:

```yaml
map:
  lat: lat          # number fields
  lon: lon
  label: site_id    # optional: what a single point shows on hover
  # mode: auto      # auto (default), points or aggregate
  # tiles: "https://tile.openstreetmap.org/{z}/{x}/{y}.png"   # raster tiles, the default
```

`mode` says what a circle is:

- `points`: each row is a point, at its own place. A sum sizes the points by the row's value (below zero, in another colour the caption names); an
  average, min or max sizes and colours them; with a row count they are all alike, and a count of a field greys the
  rows without it.
- `aggregate`: the database groups the rows into the cells of a grid (at most 50,000 cells) and the browser gathers
  them into clusters by zoom. A count or a sum sizes the circles, an average, min or max colours them.
- `auto`, the default: `points` when nearly every row has a place of its own (at least 9 distinct places for 10 rows),
  as earthquakes do, else `aggregate`. It is decided on the rows the filters keep.

Past 50,000 rows the map aggregates, whatever the mode. It opens on the area its rows cover. The browser needs the
internet for the library and the tiles; the server does not. OpenStreetMap's own tiles are for light use: a board
many people read sets its own `tiles`.

## Graphs

A `graph` section names the fields that link two nodes, and offers the Graph view, laid out by Graphviz in the
browser:

```yaml
graph:
  source: input        # the node a row starts from
  target: formula      # the node it goes to
  source_kind: input_kind   # optional: a value colours the node
  direction: LR        # LR (default) or TB
  wrap: auto           # a new line every N steps, or auto, for a long chain
```

The database groups the rows by pair of nodes: one edge each, weighed by the measure picked, the heaviest 1,000 at
most. A lineage or a dependency graph is a SQL that returns one row per link.

## Gantt charts

A `gantt` section names the fields that start, end and name a bar, and offers the Gantt view: a schedule, read-only.

```yaml
gantt:
  start: start_date              # date or timestamp fields
  end: end_date
  label: task                    # the bar's line; rows with the same label share one
  color: status                  # optional: a value colours the bar, by the field's colors
  planned_start: planned_start   # optional, both or neither: the plan, in grey behind
  planned_end: planned_end
```

- A date's end is included: a task from Monday to Friday ends on Friday night. A timestamp ends at its instant, in UTC.
- A row with no end, or an end in the year 9999, is still going on: its bar stops now. If it has not started yet, it
  is a diamond at its start.
- A row with a plan and no start yet shows its plan only.
- A row with an end before its start, or with no start and no plan, is not drawn: the page says how many.
- Lines come in the order of their first bar. With people as labels, each line shows one person's tasks; tasks at the
  same time overlap.
- A dashed line marks now, when it falls within the bars.

At most 500 rows are drawn, the first to start: filter a longer schedule. A click on a bar does not filter. The
example is [`examples/reports/planning.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/reports/planning.yml).
