# Move from another BI tool

The aim is the same figures, in fewer and better files. It is not a copy of every screen. Keep the old tool running, and do not
change anything in it, until the person has accepted the figures.

## 1. Take stock

If nobody can answer, go on with what is used and plain, leave out what is doubtful, and list it. Make a list, in a file `migration.md` at the project's root (not in the reports folder), and show it to the person:

| Old question or chart | Used by, last opened | Database | Filters and parameters | On dashboards | Who may see it | Decision |
|---|---|---|---|---|---|---|

- Take the list, the SQL and the settings from what the person gives you: an export, a read-only access, screenshots, or the SQL
  pasted one by one. Never ask for a password in the conversation.
- The decision is *move*, *merge with …* or *drop*. The person decides what to drop. What nobody has opened for months is a good
  question to ask.
- For a question built with clicks, ask for the SQL the old tool generates. In Metabase the question's editor can show it.

## 2. Choose the order

1. The connection ([datasources.md](datasources.md)), with a read-only account.
2. One dashboard that people use, from end to end, with its questions. Have its figures accepted before you go on.
3. The rest by dashboard, the most used first.
4. Rights and row-level rules, **before** the board is opened to anyone.
5. The old tool is turned off by the person, after a time when both run.

## 3. Turn a question into a report

Start with one question, one report. Then merge: questions on the same rows that differ only by their grouping, their filter or their chart
are one report, and several cells of a dashboard.

**Undo the aggregation.** This question of the old tool:

```sql
select date_trunc('month', order_date) as month, region, sum(amount) as revenue
from orders
where status = 'paid'
  and order_date >= {{start}}
  [[and region = {{region}}]]
group by 1, 2
```

becomes a report that returns the rows. The grouping goes to the view, the filters to the fields:

```yaml
id: revenue
title: Revenue
description: Paid orders by order date. Was the question "Revenue by month and region".
parameters:
  - {name: start, label: From, type: date}
  - {name: end, label: To, type: date}
ranges:
  - {start: start, end: end, field: order_date}
rules:
  - {param: start, other: end, rule: max_days, value: 366}
sql: |
  select order_date, region, amount
  from orders
  where status = 'paid'
result_columns:
  - {name: order_date, label: Date, type: date, filterable: true, groupable_rows: true, grains: [month]}
  - {name: region, label: Region, filterable: true, groupable: true}
  - {name: amount, label: Revenue, type: number, measures: [sum]}
view:
  chart: column-stacked
  rows: [order_date]
  columns: [region]
  measures: [{field: amount, aggregation: sum}]
```

The old question is by month only, so `grains: [month]`. Offer `[day, week, month]` if the person wants more: the report then opens on the
step that suits the period.

| In the old tool | In yamlboard |
|---|---|
| A filter on a column (`{{region}}`, often in `[[ ]]` or behind an "all" value) | Take it out of the SQL; `filterable: true` on the column |
| "More than", "less than" (`amount > {{min}}`) | Take it out of the SQL; `filterable: true` on the number. The reader fills in one bound, which is included |
| A plain table | `rows` and `columns` of the result; the reader opens *Detail*, sorts and filters there. A report opens on a chart, never on the table. Leave out `order by` and `limit` |
| A date filter | `parameters` and `ranges` with `field` |
| A variable used in a computation | A parameter, `:name`, with its `default` |
| A variable that picks the grouping or the time step | Nothing in the SQL: several fields with `groupable`, `grains` on the date |
| A variable that holds a table or a piece of SQL | One report per case, or a [snippet](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/snippets/). Never a parameter |
| A question that reads another question | Its SQL written in, or a view in the database |
| A share of rows | A column of 0 and 100, and `avg` ([report.md](report.md#the-sql)) |
| Another formula on aggregates | Computed and grouped in the SQL |
| Line, area, column, bar, pie, one big number | `line`, `area`, `column`, `bar`, `pie` or `donut`, `kpi` |
| A pivot table | The report's pivot, from `rows` and `columns` |
| A dashboard, and its filters | A JSON file, and `variables` ([dashboard.md](dashboard.md)). A question that did not follow a filter still does not: keep that, say it, and ask |
| A folder or a collection | A sub-folder of `reports` |

`{{name}}` in another tool's SQL is replaced by text or by a value, as that tool decides. In yamlboard it means a snippet: none may
stay. `validate --strict` does not see one that does: search the reports for `{{` and `[[` before you check them. Quotes around it go too: `'{{day}}'` becomes `cast(:day as date)`.

## 4. Rights

- List who sees what in the old tool, folder by folder, and each rule that hides rows.
- **`rights` alone protects nothing**: without an `access.yml`, every report shows to whoever reaches the board. This step is done when
  people sign in, not when the keys are written.
- A folder shown to a group becomes `rights` in its reports, and a right in `access.yml`. A rule that hides rows becomes a `reader:`
  value and an `in (:reader_…)` condition ([report.md](report.md#who-sees-it)).
- **Do not open more than the old tool did.** A report without `rights` shows to every reader. When you do not know who may see a
  question, write it down, and leave its report out of the shared folder until the person answers.
- Test each rule with `reader:` tests, one account that must see rows and one that must see none.

## 5. What does not carry over

Say it early, with what replaces it:

- Questions people build by clicks from any table: a reader of yamlboard chooses among what each report allows.
- Clicking through to other pages, custom formulas on the page, tools' own plugins and chart types that are not in the table above.
- Weeks that start on Sunday, days counted in another time zone than UTC, and numbers and dates written the country's way are for the
  whole board: a `board.yml` beside `datasources.yml` ([region](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/region/), [time zones](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/time-zone/)).
  It changes the totals of every report by week or by day: ask the person before you write one. Not every database takes another week or zone;
  `yamlboard validate` says so.
- Scheduled emails and alerts: set up again by the person, as they need a mail server, and for the emails also sign-in and a PostgreSQL
  storage, with [`yamlboard send`](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/send-dashboards/)
  and [`yamlboard alert`](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/alerts/).
- Accounts, history, comments, personal questions, and public or embedded links.
- A database yamlboard does not read: see [datasources.md](datasources.md).

## 6. Compare the figures

For each report, on the same closed period (last month, not today), with the same filters:

1. Export the old question's table as CSV or Excel, or have the person do it. Not a pivot table, and without lines of totals.
2. `yamlboard compare revenue old.csv --reports reports -p start=2026-03-01 -p end=2026-03-31`. It pairs the columns and the rows, and exits
   with 0 (the same), 1 (different), 2 (not compared: it says which option is missing) or 3 (not proved: a side is cut, or a column has no match).
    - `--column "Net revenue=sum_amount"` pairs a renamed column, `--ignore COLUMN` leaves one out: say in `migration.md` which, and why.
    - `--by order_date:month --measure amount:sum --filter region=North` asks the report for the old question's grouping.
    - `--tolerance 0.005` is for an old tool that rounds to two decimals. Never raise it to hide a difference.
    - `--old-complete` says that the file is not cut. Only when you know it.
    - It prints values of the data. `--show 0` prints counts only.
   When the old question's SQL runs on the same database, put it in a `.sql` file in place of the export, its variables written `:start`.
3. When the weeks or the time zones differ, compare day by day.
4. Write the result in `migration.md`: the period, both totals, *same* or the reason, and what the command says it did not compare.

When they differ, look for: another time zone (yamlboard counts days in UTC, or in the `time_zone` of `board.yml`), weeks that start on Sunday (yamlboard's
start on Monday, or as `board.yml` says), an end date that is included or not, rows the old tool cuts at a limit, empty values left out, a cached old result, a join
that repeats rows. **Do not adjust the SQL until it matches without knowing why**: the old figure may be the wrong one. Show the
person the difference and let them say which is right.

## Importers

For the SQL questions of Metabase and Redash, `yamlboard import` writes the first drafts. It reads files that the person exported. It
never connects to the old tool, and overwrites nothing.

```bash
yamlboard import metabase cards.json --out reports
yamlboard import redash queries.json --out reports
```

- `--datasource NAME` names the connection of the drafts, `--database ID=NAME` the one for a database of the old tool (repeat it).
- `--run` runs each query on the database to name and type its columns. A `select *` needs it. Use a read-only
  account. Without it, and if the file has no types, every column is text: set the types.
- How to export the files: [Import from Metabase or Redash](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/import/).

**A draft is the old question, not the report you want.** `{{variable}}` is already a bound `:variable`; a default that is a whole number
gives `type: integer`, else `number`: check it. All the rest of this page is still to do: undo the aggregation, merge, name the columns,
choose what readers may do, compare the figures.

- **It lists what it did not convert, with the reason**: questions built with clicks, `[[ ]]` clauses, field filters, snippets, a variable
  inside a longer text or in the place of a name, and all that is not one `select`. Copy that list into `migration.md`, and write these
  by hand.
- **It imports no chart, dashboard, alert or permission.** The drafts have no `rights`: everyone on the board sees them. Set the rights
  before you put them in a folder that a board serves.
- **The exported files are sensitive**: they hold the SQL, and for Redash an API key per query. Keep them out of git, do not print them,
  and ask the person to delete them afterwards.
- It was not tried on the export of a running server. Read each draft beside its question.

For a dbt project, `yamlboard dbt target/manifest.json reports` drafts one report per model.
