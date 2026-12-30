---
title: "Move from Apache Superset to yamlboard"
description: "Superset to yamlboard: read its export, turn datasets, metrics, native filters and row-level security into reports, and compare the figures despite its row limits."
---

<!-- Written by packaging/migration_pages.py from src/yamlboard/skills/yamlboard/references/migrate-superset.md: edit that file. -->

# Move from Apache Superset

*An [AI assistant](ai-assistants.md) can do this work with you: `yamlboard assistant` gives it this same text.*

Read [Move from another BI tool](migrate.md) first: the inventory, the order, the rights and the comparison are the same for every tool. This page has
what is particular to Superset.

Superset is the closest to yamlboard: a chart is SQL on a *dataset*, a table or a saved query, with columns and metrics written in SQL. **A dataset becomes a
report, its metrics become measures, and a chart becomes a view of it.** There is no importer: what follows is done by hand or by your assistant, from the export.

## What to collect

- **The export.** `superset export_dashboards -f dashboards.zip` writes every dashboard, or export one from the list of dashboards. The zip holds YAML files:

    | Folder | What to read in it |
    |---|---|
    | `datasets/` | `sql` (for a virtual dataset), `columns` with an `expression` when calculated, `metrics` with their `expression`, `main_dttm_col` |
    | `charts/` | `viz_type`, and `params`: the chart's dimensions, metrics, filters, time range and row limit |
    | `dashboards/` | The layout and the native filters |
    | `databases/` | The connections. Do not copy them: write `datasources.yml` with a read-only account |

  `superset export_datasources -f datasets.zip` writes every dataset, used or not. Keep these files out of a public repository.
- **The query of a chart**: *View query* in the chart's menu gives the SQL sent to the database.
- **The figures**: the chart's `.csv` download, see [below](#compare).

## One dataset to one report

| In Superset | In yamlboard |
|---|---|
| Virtual dataset | Its SQL is the report's SQL. Take out a `group by` that only serves one chart |
| Physical dataset | `select` with the columns that are used, by name |
| Calculated column (`expression`) | A column of the SQL |
| Metric `SUM(amount)`, `COUNT(*)`, `COUNT(DISTINCT x)` | `measures: [sum]`, the row count, `measures: [count_distinct]` |
| Metric `SUM(a) / SUM(b)`, or a custom SQL metric | Computed in a grouped SQL, as said in [the table](migrate.md#3-turn-a-question-into-a-report) |
| Columns marked *filterable* or *dimension* in the dataset | `filterable`, `groupable`: keep only what readers use |
| Time column and time grain | A date with `grains`, and `ranges` with `field` |
| Time range *Last week*, *Last quarter* | A period of the board. These are rolling, ending now: read what yours means |
| Native filter of a dashboard | `variables` of the dashboard, on fields with `filterable: true`; a time filter is its period |
| `{{ filter_values('region') }}`, `{{ from_dttm }}` | Take them out: `filterable: true` on the column, `ranges` on the date. Write what must be inside a subquery as a parameter, `:name` |
| `{{ url_param('x') }}` | A parameter, `:x` |
| `{{ current_username() }}`, `{{ current_user_email() }}` | A `reader:` value, see below |
| Row limit, series limit | Nothing: the database adds up all the rows. A chart that showed the 10 largest needs them chosen in the SQL |
| *Drill by*, *Drill to detail* | The groups and the *Detail* of the report |

Superset runs Jinja in the SQL only when `ENABLE_TEMPLATE_PROCESSING` is on. In yamlboard `{{ … }}` means a snippet: none of Superset's may stay.

## Rights

- Rights are given by roles, on datasets and databases; with `DASHBOARD_RBAC`, on dashboards. A yamlboard right is on the report.
- **Row Level Security** filters are not in the export: read them in Superset's Security menu. Each is a condition, on some datasets, with some roles, and of one of two kinds:
  *Regular* acts on people who have the role, *Base* on all those who **do not** have it. Take care not to turn one into the other.
- A condition such as `region = 'North'` for a role becomes a `reader:` value in `access.yml` and an `in (:reader_…)` in the SQL.

## What does not carry over

- **SQL Lab**, and building a chart by clicks: yamlboard's readers choose among what each report allows, and new reports are files.
- **Chart types** that yamlboard lacks: sunburst, sankey, radar, treemap, deck.gl layers and others. Look at the
  [list of views](../concepts/views.md) first.
- **Cross-filters** by a click between charts, annotation layers, CSS templates, tabs, Markdown and Handlebars charts.
- **Alerts and reports**, with their screenshots: set up again, with `yamlboard alert` and `yamlboard send`.
- **A database that yamlboard does not read**: Superset reads more of them. See [datasources.md](../concepts/datasources.md).

## Compare

[`yamlboard compare`](compare-reports.md) reads the chart's `.csv`, and `--column "SUM(amount)=sum_amount"` pairs its metrics.

- **Watch the row limit.** In Superset 6.1 a chart without one of its own stops at 50,000 rows (`ROW_LIMIT`), and no query returns more than 100,000 (`SQL_MAX_ROW`), unless
  your administrator changed them. A file with a round number of rows is cut.
- Or put the SQL of *View query* in a `.sql` file and compare with that, on the same database. **Take its `LIMIT` out first**: Superset adds one to every query, and with it
  the result is *not proved*.
- A chart can show a cached result: refresh it first.

## Where this comes from

The export, the Jinja functions, the kinds of Row Level Security, the two options and the limits were read on 2026-12-30 in the source code of Superset 6.1.0, as published on PyPI. The
names of the menus, and what is in the chart menu of your version, were not checked. No Superset dashboard was moved to test this page. The
[comparison page](../compare/superset.md) says when to keep Superset.
