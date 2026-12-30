---
title: "Move from Tableau to yamlboard"
description: "Tableau to yamlboard: what to collect, how calculated fields, filters and permissions map to SQL and YAML, what does not carry over, and how to compare the figures."
---

<!-- Written by packaging/migration_pages.py from src/yamlboard/skills/yamlboard/references/migrate-tableau.md: edit that file. -->

# Move from Tableau

*An [AI assistant](ai-assistants.md) can do this work with you: `yamlboard assistant` gives it this same text.*

Read [Move from another BI tool](migrate.md) first: the inventory, the order, the rights and the comparison are the same for every tool. This page has
what is particular to Tableau.

A Tableau workbook reads *data sources*: a table, a join or custom SQL, live or copied into an extract, with calculated fields. Sheets
draw them, and dashboards put sheets together. **A data source becomes the SQL of one or a few reports, and a sheet becomes a view of it.**

## What to collect

- **The workbook as text.** A `.twbx` is a [zip file](https://help.tableau.com/current/pro/desktop/en-us/save_savework_packagedworkbooks.htm) with the workbook, a `.twb`, and local data. The `.twb` is XML:
  look in it for the custom SQL, the calculated fields and the parameters. Work on a copy, and keep it out of a public repository: the package can hold data.
- **The query of a sheet.** A [performance recording](https://help.tableau.com/current/pro/desktop/en-us/perf_record_create_desktop.htm) shows the text of each *Executing Query* event: SQL when
  the workbook is connected to the database, XML when it uses a published data source. A long one can be cut.
- **What is used.** On Tableau Server and Cloud, the administrative view [Traffic to Views](https://help.tableau.com/current/server/en-us/adminview_serveract.htm) lists the most visited views, for an administrator.
- **The figures**: the crosstab or the data of the sheet, see [below](#compare).

## One sheet to one report

Sheets on one data source that differ by their shelves are one yamlboard report, and several cells of a dashboard.

| In Tableau | In yamlboard |
|---|---|
| Custom SQL, or joined tables | The report's SQL |
| Relationships between tables, blends | A `join` in the SQL, on rows already grouped where one side has many per key. Several databases: [joined sources](join-datasources.md) |
| Calculated field on a row (`IF`, `DATEDIFF`, `[a] - [b]`) | A column of the SQL, in your database's functions |
| `SUM([Amount])`, `AVG`, `COUNTD` | `measures: [sum, avg, count_distinct]` on the field |
| `SUM([a]) / SUM([b])` | Not a column of `a / b` with `avg`, which is another figure. Compute it in a grouped SQL, as said in [the table](migrate.md#3-turn-a-question-into-a-report) |
| `{FIXED [Customer]: MIN([Date])}` | A subquery grouped by customer, joined to the rows; or a window function, `min(…) over (partition by …)` |
| Table calculation: running total, rank, share of the total | A window function in the SQL, for a fixed grouping |
| Dimension on *Rows*, *Columns* or *Colour* | `rows` and `columns` of the view, `groupable` on the field |
| Date as month, week, quarter | `grains` on the date |
| Quick filter, context filter, data source filter | `filterable: true`; a filter that a reader must not change goes in the SQL's `where` |
| Parameter that changes a calculation | A parameter, `:name`, with its `default` |
| Parameter that changes the dimension or the measure | Several fields with `groupable: true`, several `measures` |
| Set, group, bin | A `case` in the SQL |
| Filter action to another sheet | A [link](link-reports.md) on the field, or `variables` on the dashboard |

**The order of filters matters.** Tableau computes `FIXED` [before the dimension filters](https://help.tableau.com/current/pro/desktop/en-us/calculations_calculatedfields_lod_filters.htm), unless they are context filters. In yamlboard the reader's filters act
on the rows that the SQL returns, so after a subquery or a window function in it. That is the same as `FIXED`, and not the same as `INCLUDE`,
`EXCLUDE` or a table calculation, which see the filtered rows: say it in the report's `description`.

## Rights

- Permissions are on projects, workbooks and views of the site: list them, and write them as `rights`.
- Rows are hidden by [user filters](https://help.tableau.com/current/pro/desktop/en-us/publish_userfilters_create.htm), or by a calculated field with `USERNAME()`, `FULLNAME()` or `ISMEMBEROF()`. Look for these in the
  `.twb`. Each becomes a `reader:` value in `access.yml` and an `in (:reader_…)` in the SQL.
- Rules may also be in the database, by the account of each person. yamlboard connects with one account: write such a rule again.

## What does not carry over

- **Calculated fields.** No tool here translates them. Rewrite those that a sheet uses, and compare each.
- **Extracts.** yamlboard queries the database each time, with a short cache. An extract that joins files or that is the only copy of the data must first become a table.
- **The free layout**: floating objects, dual axes with their own marks, custom shapes, stories, viz in tooltip, device layouts.
- **Highlighting and filtering by a click** between the sheets of a dashboard.
- **Extensions, R and Python calculations, forecasts and clusters.**
- **Building a chart by drag and drop**, for people who do not write SQL. If your colleagues do that every day, keep Tableau for them.
- Subscriptions, data alerts, comments, custom views and favourites.

## Compare

[`yamlboard compare`](compare-reports.md) reads the files Tableau downloads.

- Take the **data** of the sheet as `.csv`, one line per row, rather than a crosstab, which has a column per value of the dimension on *Columns*. Tab-separated and UTF-16 files are read.
- The [export](https://help.tableau.com/current/pro/desktop/en-us/save_export_data.htm) can leave out some table calculations and level of detail expressions: compare these by eye.
- The names are those of the sheet, as *Month of Order Date* or *SUM(Amount)*: pair them with `--column "Month of Order Date=order_date"`. A date written *March 2026*
  needs `--date-format '%B %Y'`.
- The first day of the week is a [property of the data source](https://help.tableau.com/current/pro/desktop/en-us/date_properties.htm), and depends on the country. yamlboard's is Monday, unless [`board.yml`](region.md) says another.
- A sheet on an extract has the data of its last refresh.

## Where this comes from

From Tableau's documentation, seen through search results on 2026-12-30 and not page by page: follow the links before you rely on a detail. **Not confirmed** on a page of
Tableau: where the `.twb` holds custom SQL and calculated fields (the documentation of other tools that read it says it does), and the names of the columns in a
downloaded file. The rows of the mapping on calculations are general knowledge of Tableau. No workbook was moved to test this page.
