---
title: "Move a Dash or Streamlit app to yamlboard"
description: "An in-house Dash or Streamlit app to yamlboard: which pages are reports, how widgets and pandas steps map to SQL and YAML, and where pandas and SQL disagree."
---

<!-- Written by packaging/migration_pages.py from src/yamlboard/skills/yamlboard/references/migrate-python-app.md: edit that file. -->

# Move from an in-house Dash or Streamlit app

*An [AI assistant](ai-assistants.md) can do this work with you: `yamlboard assistant` gives it this same text.*

Read [Move from another BI tool](migrate.md) first: the inventory, the order, the rights and the comparison are the same for every tool. This page has
what is particular to an app that your team wrote in Python.

The app is code, so nothing is hidden: the SQL, the filters and the computations are all in the repository. The question is **which pages are reports**.

- A page that runs a query, filters it and draws it is a report: move it.
- A page that writes to a database, runs a model, calls another service or has a layout of its own is an application: keep it. The app and the board can run side by side.
- A page nobody opens: drop it. Few apps count their readers: look in the log of the web server, or add a counter for a month.

## What to collect

1. Every query: search for `read_sql`, `execute(`, `st.connection`, `create_engine`.
2. **What Python does to the rows afterwards**: `groupby`, `merge`, `pivot`, `resample`, `fillna`, `drop_duplicates`, and every `df[df…]`. This is the part that is forgotten, and it changes figures.
3. The widgets, and what each one changes: the SQL, the rows after the query, or the picture only.
4. Who can open the app, and code that shows less to some.
5. The connection, and where its password is.

## One page to one report

| In the app | In yamlboard |
|---|---|
| `st.selectbox`, `st.multiselect`, `dcc.Dropdown` on a column | `filterable: true` on the field |
| `st.date_input`, `dcc.DatePickerRange` | `parameters` and `ranges` with `field` |
| `st.radio`, `dcc.RadioItems` that picks the grouping, the step or the measure | Several fields with `groupable: true`, `grains`, several `measures` |
| A slider used in a computation | A parameter, `:name`, with its `default` |
| A query built with an f-string or `+` | Bound parameters. It was open to SQL injection: tell the owner |
| `groupby(…).sum()` after the query | Nothing: the view groups, in the database |
| `merge` of two queries | A `join`; from two databases, [joined sources](join-datasources.md) |
| `rolling`, `cumsum`, `shift`, `rank` | A window function in the SQL, for a fixed grouping |
| `st.metric` | `chart: kpi` |
| `st.dataframe`, `DataTable`, AG Grid | The report's *Detail* |
| Tabs or pages on the same data | Several cells of a dashboard |
| `st.cache_data`, Flask-Caching | [`cache`](cache.md) of the report or the datasource |
| `st.secrets`, a `.env` file | `${VARIABLE}` in `datasources.yml` |
| Dash's callbacks | Nothing: the board does it |

If the team likes its Plotly charts, the board [draws with Plotly](plotly.md) with `--charts plotly`.

## Where pandas and SQL do not agree

- `groupby` leaves out the rows whose key is empty, unless `dropna=False`. SQL keeps them, as a group: yamlboard shows *(empty)*.
- `resample("W")` ends weeks on Sunday and names each by that Sunday. yamlboard names a week by its first day, a Monday unless [`board.yml`](region.md) says another.
- The sum of a column with only empty values is 0 in pandas, and empty in SQL.
- `fillna(0)` before a mean lowers it: `avg` skips the empty values. Write `coalesce(x, 0)` if the zeros were meant.
- A time without a zone means what the server's zone was. yamlboard counts in UTC, or in the [zone of the board](time-zone.md). A column that holds local time then says `local_time: true`.
- Rows cut to make the app faster, `limit 10000` or `head(…)`, make its totals too low. The new figure is then the right one.

## Rights

- An app often has one door, a password or the company's sign-in, and everyone sees all. Write who should see what: [sign-in](../concepts/sign-in.md) comes before anything is opened.
- Code such as `df[df.region == user.region]` becomes a `reader:` value in `access.yml` and an `in (:reader_…)` in the SQL. In the app the rows
  were read, then hidden; here the database does not send them.

## What does not carry over

- Forms that write, file uploads, buttons that start a job, predictions computed on demand.
- Free layout, CSS, images, texts between charts, and charts that yamlboard does not have.
- Pages that refresh by themselves every few seconds.
- Any Python in a report: yamlboard has SQL only. A computation that needs Python runs before, and writes a table.

## Compare

Write the rows that the chart gets, at the line just before it is drawn:

```python
df.to_csv("old.csv", index=False)
```

Then [`yamlboard compare`](compare-reports.md) says what differs. Give it the values that the widgets had, with `-p` and `--filter`. Remove the line afterwards.
When the app shows the query's rows as they are, put its SQL in a `.sql` file and compare with that.

## Turn the app off

Keep its repository: it is the only place where some definitions are written. Then remove its database account and its secrets, not only the page.

## Where this comes from

The differences between pandas and SQL were run on 2026-12-30, except the one on time zones. The names of the widgets are those of Dash and Streamlit as we know them.
No app was moved to test this page. The [comparison page](../compare/streamlit.md) says when to keep a Streamlit app.
