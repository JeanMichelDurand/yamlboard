---
title: "Plotly charts in place of Vega-Lite"
description: Choose Plotly instead of Vega-Lite for every chart of a yamlboard board, the dev app or a lite site, and see what each engine does.
---

# Draw charts with Plotly

A board draws its charts with Vega-Lite. If your team knows Plotly, or moves from a Dash application, choose Plotly for
the whole board:

```bash
pip install "yamlboard[plotly]"              # Plotly 5.24 or later
yamlboard run reports/ --charts plotly       # or YAMLBOARD_CHARTS=plotly
```

`yamlboard dev` takes the same option. `yamlboard lite site/ --charts plotly` builds a site that loads Plotly in the
browser. The Docker image and the executables have Plotly.

The reports do not change: the same YAML, saved views and dashboards work with both engines. Maps and graphs keep
their own engines.

## What each engine does

| | Vega-Lite | Plotly |
|---|---|---|
| Columns and bars: side by side, stacked, 100% | Yes | Yes |
| Lines, areas, pies, donuts | Yes | Yes |
| [KPI cards](../concepts/views.md#kpi-cards) | Yes, drawn by neither | Yes, the same |
| Gantt charts, with the plan and now | Yes | Yes |
| Several measures, each a column, a line or an area, on two axes | Yes | Yes |
| The first measure split, the others over it | Yes, their names in a second legend | Yes, in one legend |
| A share line over columns | Yes | Yes |
| Axis bounds, log scale (not of a stack or an area), units, decimals, text before and after | Yes | Yes |
| Empty cells: gap, zero, connected | Yes | Yes; in a stacked area, a gap is drawn as zero |
| Periods labelled by grain (`2026-W09`, `2026-Q1`), in UTC | Yes | Yes |
| Colours of the report and of the reader | Yes | Yes |
| Tooltip with the value and its share | Yes | Yes |
| Click a column or a bar: filter on its row group and split value | Yes | Yes |
| Click a line or an area: filter on its split value | Yes | Yes, on one of its points |
| Click a slice of a pie or a donut: filter | Yes | **No**: Streamlit does not report the click (below) |
| Click a legend entry: filter | Yes | **No**: it hides or shows the series |
| More than eight split values: the eight largest named, the others grey | Yes | Yes |
| Long legend labels shortened | Yes | **No**: the legend wraps |
| Zoom, pan | No | Yes, from the chart's toolbar |

## Why a slice or a legend entry does not filter

This is a limit of Streamlit, not a setting. Streamlit reports a click on a Plotly chart when Plotly *selects* a
point, and Plotly selects no slice of a pie. Its other handler
[keeps only the clicks of treemaps and sunbursts](https://github.com/streamlit/streamlit/blob/1.64.0/frontend/lib/src/components/elements/PlotlyChart/utils.ts#L368),
and it listens to no legend click. Seen in Chrome with Streamlit 1.64.0 on 2026-12-24: Plotly fires its click event on
the slice and on the legend, and the page does not rerun.

To filter by clicking, draw the report as columns or bars, or use the **Filters** button, which works with every chart.

## What Plotly adds to a download

Measured on Linux x86-64 on 2026-12-24, with the same build with and without the `plotly` extra:

| | Without | With | Added |
|---|---|---|---|
| Executable (Python 3.12) | 172.6 MB | 185.7 MB | 13.0 MB (8%) |
| Docker image, on disk | 1,077 MB | 1,158 MB | 81 MB (8%) |
| Docker image, compressed | 251 MB | 263 MB | 12 MB (5%) |
