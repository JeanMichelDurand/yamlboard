---
title: Draw charts with Plotly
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
| Several measures, each a column, a line or an area, on two axes | Yes | Yes |
| Axis bounds, log scale, units, decimals, text before and after | Yes | Yes |
| Empty cells: gap, zero, connected | Yes | Yes; in a stacked area, a gap is drawn as zero |
| Periods labelled by grain (`2026-W09`, `2026-Q1`), in UTC | Yes | Yes |
| Colours of the report and of the reader | Yes | Yes |
| Tooltip with the value and its share | Yes | Yes |
| Click a column or a bar: filter on its row group and split value | Yes | Yes |
| Click a line or an area: filter on its split value | Yes | Yes, on one of its points |
| Click a slice of a pie or a donut: filter | Yes | **No**: Streamlit does not report the click |
| Click a legend entry: filter | Yes | **No**: it hides or shows the series |
| Long legend labels shortened | Yes | **No**: the legend wraps |
| Zoom, pan | No | Yes, from the chart's toolbar |
