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

`column`, `column-stacked`, `column-percent`, `bar`, `bar-stacked`, `bar-percent`, `line`, `area`, `pie`, `donut`,
[`kpi`](#kpi-cards). A
percent chart stacks each column or bar to 100%. A pie or a donut has one dimension, its slices: the board hides
*Split by*. Colours come from the field's `colors`, or `view.color` for a chart with one series; a value
without one takes the palette's colour, which avoids red (kept for errors). Readers override colours on the board.

## KPI cards

`chart: kpi` shows one number per measure, over the whole period, and its change since the period before:

```yaml
view:
  chart: kpi
  measures:
    - {field: elapsed_ms, aggregation: avg, good: down}   # a fall is green, a rise red
    - {field: "*"}                                        # no `good`: the change is grey
  axes:
    primary: {decimals: 1, suffix: " ms"}                 # how the numbers are written
```

Each number is the measure's own aggregation of all the rows of the period: the average of the rows, not of the daily
averages. The view's `rows` and `columns` are not used, and the board hides their controls. An arrow and a sign tell the
way of the change, so it does not rest on the colour. A measure with `axis: secondary` is written as
`axes.secondary` says: use it for a number in another unit. `kpi: {compare: none}` shows the numbers alone. The cards are the
same with [Plotly](../how-to/plotly.md).

The period shown is the report's range, narrowed by a filter on its date. Without a range, it is the one date field
filtered on a period or between two dates. The period before it is:

| The period shown | The one before |
|---|---|
| Whole calendar months: *This month*, *This year*, a quarter | As many calendar months: March is compared with February |
| Other dates (*Yesterday*, *Last 7 days*, a week, custom dates) | As many days, just before |
| With times (*Last hour*, *Since yesterday* on a timestamp) | As long, just before |
| One that is not over: it holds today or later days | The same part of the one before |

*Last 7 days* on a range of dates is today and the 7 days before, so 8 days are compared with 8. Today counts up to the
present hour in both, on a timestamp field that readers can filter, or when the range's parameters have a time. On other
fields, today, which is not over, is compared with a whole day.

| | What the card shows |
|---|---|
| No row in the period before | *No data in the period before*. A row count is 0, not empty: see the next line |
| Zero before | The difference, without a percentage |
| No row in the period shown | A dash, or 0 for a row count |
| No period, one open on a side, or several dates at once: two ranges, or a range and a filter on another date | The number alone |
| The report's rules refuse the period before (a first date, a longest period), or its query fails | The number, and why it is not compared |

The second query has the same rules, reader's values, cache and time limits as the first. `yamlboard
export` writes the numbers of the period shown, on one row, without the comparison.

A yamlboard before 1.11 does not know `kpi`: it refuses a report whose `view` has it, and a dashboard whose `settings`
have `chart: kpi`. From a saved view, or a dashboard cell's `view`, it skips the chart and draws the report's own.

A pie, a percent chart, a stack and a split area add up their parts. For a measure that does not add up (an average, a
distinct count), the board draws the chart picked and [warns](../how-to/aggregations.md#say-whether-its-results-add-up) that
its total is not a real one; `parts_add_up: true` takes the warning away when you know that the parts do add up.

## Several measures

Several measures are drawn over the row group, one series each in one legend, not split. Each one can have its own
`chart` (`column`, `line` or `area`) and its `axis` (`primary`, or `secondary` on the right): a combo chart.

On the board, *Put … on a second axis* under the measures gives the last one its own scale, as a line
when it was a column.

### Split the first measure

With a split, `split_first: true` splits the first measure, as when it is alone, and draws the others over it:

```yaml
view:
  rows: [day]
  grains: {day: month}
  columns: [category]
  chart: column-stacked
  split_first: true
  measures:
    - {field: "*"}
    - {field: hours, aggregation: avg, axis: secondary}
```

Each other measure is one line of the row group's own value: here the average over all the tickets of the month, asked
of the database in a second query, not worked out from the categories' averages.

- Off by default in the YAML. On the page, it turns itself on when a reader adds a measure to a chart that is split;
  *Split the first measure* changes it. The same in a dashboard chart's settings.
- Another measure can be an `area`, which leaves the parts under it their tooltip and their clicks. A `column` is drawn as
  a line.
- In a 100% chart, the others are on the second axis whatever their `axis` says: the first one is a percentage.
- A click on a part filters on its row group and its split value. A click on a point of a line filters on the row group.
- The pivot and its download have a column per split value, then one per other measure.
- With a split by a date, *Hide partial periods* takes the partial ones out of the first measure only: the others still
  cover the whole row group.
- It does nothing in a pie, KPI cards or a map, nor to `yamlboard export`, which writes the measures unsplit.

## A share line

A line over stacked columns: what some values of the split field weigh in each column.

```yaml
view:
  rows: [day]
  grains: {day: month}
  columns: [category]
  chart: column-stacked
  share: {values: [Incident, Problem], label: "% incidents and problems"}
```

![Tickets by month, stacked by category, with the percentage of incidents and problems as a line](../images/share-line.png)

At each row group, the line is the chart's measure added up over the `values` (`null` for the empty ones), over the
same measure for all of them: rows for a row count, amounts for a sum. The label is optional (`Share of Incident,
Problem`). Readers pick the values in the chart's format (the sliders icon), *Share line*.

- It is drawn over `column`, `column-stacked` and `column-percent`, for one row count, count or sum. For another chart,
  another aggregation or several measures there is no line, and the page says why. A split by a date has none.
- A filter on the split field changes the line, as it changes the columns: the total is what the filters keep.
- No rows, or a total of zero: a gap, whatever `empty` says. Rows, but none of the values: 0%.
- A row group with a negative amount has no share: a part of a mixed sum can pass 100%. The page says how many.
- Past 10,000 groups the result is cut, so the last row group shown has no share.
- Its axis is the secondary one, 0 to 100%: `view.axes.secondary` sets `min` and `max` (in percent), `decimals`,
  `prefix` and `suffix`; `log` and `units` do not apply. In a 100% chart, the line uses the chart's own axis.

- Values are compared as the split field's type: `true` is also the `1` of a database without booleans. Quote a text
  value that YAML reads as a boolean (`"No"`, `"Yes"`, `"On"`): unquoted, it is refused. Quote one that looks like a decimal number too (`"1.0"`):
  unquoted, it is the text `1`. Whole numbers over 2^53 in a
  split that also has empty values are not matched: such a column is read as floating-point numbers.
- A view saved without a line opens without one. A saved view that says nothing of it, as one saved before 1.9, opens
  on the report's own line.
- With [row-level security](row-level-security.md#a-share-line), listed values missing from the reader's rows are
  counted, not named.

A click on the line does nothing; a click on a column still filters.

## Empty cells

`view.empty` (Excel's *Hidden and empty cells*) decides what a period with no rows shows: `gaps` (default: nothing
drawn, a line breaks), `zero` (a count or a sum reads 0; an average, min, max, median or percentile of no rows stays a gap),
`connect` (a line runs from one point to the next). `trim_empty: true` runs the time axis from the first period with
data to the last. The pivot and the downloads hold the result's rows only.

## Bars by value

`view.sort_by_value: true` orders the bars or columns of a category from the highest to the lowest, by the first measure,
in place of the field's own order:

```yaml
view:
  rows: [region]
  measures: [{field: amount, aggregation: sum}]
  chart: bar
  sort_by_value: true
```

- With a split, a bar counts for all its parts: their sum for a row count, a count or a sum, else the highest of them.
- Equal bars keep the field's order. Those with no value go last. Empty values, `(empty)`, are placed by their value as any
  other.
- It applies to bar and column charts. Dates keep their order, and a line, an area or a pie is not sorted.
- On the page, *Sort by value* is in the chart's format, and in a dashboard chart's settings (`settings.sort_by_value`).

A chart whose bars run across (`bar`, `bar-stacked`, `bar-percent`) shows the label of every bar. When its height is too
small for them, the chart is made taller and scrolls in its place. Past 200 bars, some labels are left out.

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

**A hierarchy table**, where each row holds the id of the row above it (an organization, a parts list, a chart of accounts),
draws as a tree: the SQL joins the table to itself, the parent's name as `source` and the row's own as `target`. A node is
known by its name, so two rows with one name would be one node: show a path or a code then.
[`examples/reports/organization.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/reports/organization.yml)
also finds each row's level and path, and adds up each branch.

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
