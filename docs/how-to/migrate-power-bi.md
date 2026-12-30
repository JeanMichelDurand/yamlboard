---
title: "Move from Power BI to yamlboard"
description: "Power BI to yamlboard: what to collect, how relationships, DAX measures, slicers and roles map to SQL and YAML, what does not carry over, and how to compare the figures."
---

<!-- Written by packaging/migration_pages.py from src/yamlboard/skills/yamlboard/references/migrate-power-bi.md: edit that file. -->

# Move from Power BI

*An [AI assistant](ai-assistants.md) can do this work with you: `yamlboard assistant` gives it this same text.*

Read [Move from another BI tool](migrate.md) first: the inventory, the order, the rights and the comparison are the same for every tool. This page has
what is particular to Power BI.

A Power BI report reads a *semantic model*: tables loaded or queried by Power Query, relationships between them, and measures written in DAX.
yamlboard has no such model. **The work is to write in SQL what the model and its measures say.** Two cases are easy: a model on a few tables
of one database, and simple measures. A model that joins files, web pages and several databases, or that rests on long DAX, needs its data in a
database first: do that with the tool that already loads your data, not in yamlboard.

## What to collect

- **The model and the report as text.** Power BI Desktop can save a [project](https://learn.microsoft.com/power-bi/developer/projects/projects-overview)
  (`.pbip`): a folder in place of one `.pbix` file. Its semantic model can be in [TMDL](https://learn.microsoft.com/power-bi/developer/projects/projects-dataset),
  with a file per table, which holds its measures, and a file per role. The option may have to be turned on in the preview features.
  Work on a copy. A project can hold data and addresses of servers: keep it out of a public repository.
- **The query of a visual.** [Performance analyzer](https://learn.microsoft.com/power-bi/create-reports/performance-analyzer) has *Copy query*: the DAX of
  each visual, and with DirectQuery the SQL sent to the database as well. That SQL is a good start for a report.
- **What is used.** The [usage metrics](https://learn.microsoft.com/power-bi/collaborate-share/service-usage-metrics) of a report tell who opened it. They need an edit
  right on the workspace, and go back 30 or 90 days, by the page of the documentation you read.
- **The figures**: *Export data* on the visual, see [below](#compare).

## One visual to one report

One page of Power BI often reads one fact table and its dimensions: that is one yamlboard report, with the joins in its SQL, and several cells of a dashboard.

| In Power BI | In yamlboard |
|---|---|
| Fact table and dimensions, with relationships | `join` in the SQL. A `left join`, from the fact table, keeps the rows without a match: Power BI shows these under *(Blank)*. Check that a join repeats no row |
| Power Query steps (M) | SQL: `where`, `case`, `cast`. What reads a file or a web page is done before, in the database |
| Calculated column | A column of the SQL |
| `SUM`, `AVERAGE`, `MIN`, `MAX`, `COUNTROWS` of a column | `measures: [sum, avg, min, max]` on the field, or the row count |
| `DISTINCTCOUNT` | `count_distinct`. DAX [counts the empty value](https://learn.microsoft.com/dax/distinctcountnoblank-function-dax) as one more, SQL does not: expect a difference of 1 |
| `CALCULATE(SUM(amount), status = "paid")` | A column `case when status = 'paid' then amount end`, and its sum |
| `DIVIDE(SUM(a), SUM(b))` | Not a column of `a / b` with `avg`, which is another figure. Compute it in a grouped SQL, as said in [the table](migrate.md#3-turn-a-question-into-a-report) |
| Slicer on a column | `filterable: true`; on a dashboard, `variables` |
| Slicer on a date | `parameters` and `ranges` with `field` |
| Date hierarchy | `grains` on the date |
| Field parameter, or a button that changes the axis | Several fields with `groupable: true` |
| Matrix | The report's pivot |
| Card | `chart: kpi`, which also shows the change since the period before |
| Drill-through to a page | A [link](link-reports.md) on the field, to another report |
| Bookmark | A saved view |

## Rights

- Row-level security is in **roles** of the model, each with a [DAX filter](https://learn.microsoft.com/power-bi/enterprise/service-admin-rls), and people are put in roles in the service.
  Write each as a `reader:` value in `access.yml` and an `in (:reader_…)` in the SQL.
- In Power BI these roles act on people with the *Viewer* role of the workspace, not on those who can edit it. Decide who was meant to see
  everything: in yamlboard nobody does unless a file says so.
- Look for `USERPRINCIPALNAME()` and `USERNAME()` in the roles and in the measures.

## What does not carry over

- **DAX.** No tool here translates it. A measure is rewritten in SQL, and compared. Take them one by one, the ones shown on a page first: many
  measures of a model are used nowhere.
- **Filter context**: `ALL`, `ALLEXCEPT`, `USERELATIONSHIP`, a share of the visible total. In yamlboard a measure is one aggregation over the rows that the reader
  filtered. A share or a running total is computed in the SQL, for a fixed grouping.
- **Time intelligence** (`SAMEPERIODLASTYEAR`, `TOTALYTD`), except the period before in a KPI. Write it in the SQL, for example with a second
  column for the year before.
- **Imported data.** With *Import*, Power BI answers from its own copy. yamlboard queries the database each time, with a short cache: check that it can take it.
- **Clicking one visual to filter the others**, custom visuals, tooltips pages, the phone layout, Q&A, paginated reports, subscriptions and apps.
- **Building a chart by drag and drop**, for people who do not write SQL. If your colleagues do that every day, keep Power BI for them.

## Compare

[`yamlboard compare`](compare-reports.md) reads what *Export data* gives.

- The [limits](https://learn.microsoft.com/power-bi/visuals/power-bi-visualization-export-data) are 30,000 rows in a `.csv` and 150,000 in an `.xlsx`. A file with exactly that many is cut:
  choose a shorter period.
- For a matrix, change it to a table before you export. Remove the lines on the filters, if the file has some.
- A model with *Import* has the data of its last refresh: compare on a period that no longer changes, or refresh first.
- Weeks: `WEEKNUM` [starts them on Sunday](https://learn.microsoft.com/dax/weeknum-function-dax) by default, yamlboard on Monday unless [`board.yml`](region.md) says Sunday.

## Where this comes from

From Microsoft's documentation, seen through search results on 2026-12-30 and not page by page: follow the links before you rely on a detail. Two things are
**not confirmed**: whether `.pbip` still is a preview feature, and how far back usage metrics go. The rows of the mapping on `CALCULATE`, `DIVIDE`, *(Blank)*
and filter context are general knowledge of DAX. No Power BI report was moved to test this page.
