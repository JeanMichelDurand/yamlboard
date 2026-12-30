---
title: "Plain Streamlit and yamlboard compared"
description: "yamlboard is a Streamlit application: when to write your own Streamlit app against a database, and when to declare the report in YAML and use the board instead."
---

# yamlboard and plain Streamlit

[Streamlit](https://docs.streamlit.io) is an open-source Python framework for data apps, under the
[Apache 2.0 licence](https://raw.githubusercontent.com/streamlit/streamlit/develop/LICENSE). Its
[`st.connection`](https://docs.streamlit.io/develop/concepts/connections/connecting-to-data) connects an app to data
and APIs in a few lines. yamlboard is built on it: `yamlboard run` is a Streamlit app, and sign-in uses Streamlit's
`st.login`. The charts, maps, graphs and sortable table are yamlboard's own, on Altair, MapLibre, Graphviz and a
custom component.

So this is not a choice between two products, but between two amounts of work.

| | A Streamlit app you write | yamlboard |
|---|---|---|
| What you write | Python: the widgets, the SQL, the charts | A YAML file per report |
| Flexibility | Anything Python and Streamlit can do | The report model: filters, groups, grains, measures, chart, pivot, map, graph |
| What a reader may ask of the database | Whatever you write | What the YAML allows: the query builder refuses the rest, and every value is a bound parameter |
| Filters, grains, downloads, saved views, dashboards | You build them | The board has them |
| Sign-in and rights | Streamlit's `st.login`, and your code for who sees what | [`access.yml`](../concepts/sign-in.md), with [row-level security](../concepts/row-level-security.md) |

## Write a Streamlit app when

- The page is not a report: a form, a model, a custom interaction, an internal tool.
- You want full control of the layout and the query.

## Use yamlboard when

- The page is "this SQL, explorable": the same pattern repeated for many reports.
- You want each report to be a small reviewable file, not a script. To move an app you have: [how to](../how-to/migrate-python-app.md).

A report's view can still be taken further in Python: the [library](../reference/library.md) builds and runs the same
queries without the board.
