---
title: "Compare a migrated report with the one it replaces"
description: "yamlboard compare puts a report beside the old tool's CSV or Excel export, a SQL query or another report: same totals and rows, or the list of differences, and what it did not compare."
---

# Compare a report with the one it replaces

Before you turn the old tool off, check that the new report gives the same figures:

```bash
yamlboard compare revenue old.csv --reports reports -p start=2026-03-01 -p end=2026-03-31
```

It runs the report, reads the old tool's export, pairs the rows whatever their order, and says *same*, *different*, or *not proved*:

```text
DIFFERENT

new       report revenue, order_date by month, region
          parameters: start=2026-03-01, end=2026-03-31
          filters: none
          days: counted in UTC, weeks start on Monday
old       old.csv; separator ;
columns   Month = order_date, Region = region, Revenue = sum_amount
key       order_date, region
rows      old 3   new 4
total     sum_amount: old 5410.5   new 6210.5 (+800)

rows with other values: 1, only on the old side: 0, only in the report: 1 (values that differ, by column: sum_amount 1)
  order_date=2026-03-01, region=North: sum_amount old 2100, new 2150 (+50)
  only in the report: order_date=2026-03-01, region=West, sum_amount=750

Not compared:
  - the filters and the period of the old file, which it does not say: check that they are those above
  ...
```

## Do it well

1. **Take a closed period**: last month, not today. Give it with `-p`: a report without one opens on its own period, the last 7 days for example.
2. **Set the same filters on both sides.** An export does not say its filters: `compare` prints those of the report, and you check the old ones.
3. **Export the data, not the picture**: the table of the question, one line per row. A pivot table, with a column per region, is not read:
   export the table behind it. Take out lines of totals.
4. **Compare the figures people look at**, then the rows behind them with `--view detail`.
5. When they differ, find out why before you change the SQL: the old figure may be the wrong one.

## What the old side can be

| OLD | |
|---|---|
| `.csv`, `.tsv` | The separator (comma, semicolon, tab, bar) and the encoding are found |
| `.xlsx` | The first sheet, or `--sheet NAME`. A formula counts for the value saved in the file |
| `.sql` | One `select`, run on the report's datasource with the report's parameters (`:start`), as the old question had it. It runs as a report's SQL does: inside a `select`, with the datasource's time limit |
| `.yml` | Another report of the same folder, by its file |

## Which figures of the report

By default the view the report opens on, as [`yamlboard export`](export.md) writes it. One report often replaces several old questions,
so you can ask for another grouping, among what the report allows its readers:

```bash
yamlboard compare revenue weekly.csv --reports reports --by order_date:week --measure amount:avg --filter region=North
```

- `--by FIELD[:GRAIN]`: repeat it for several groups; `--by none` for one figure without a group.
- `--measure FIELD:AGG`, or `--measure count`; repeat it.
- `--filter FIELD=VALUE`: only the rows with that value; repeat it for more values or fields. It replaces the opening view's filter on that field.
- `--view detail`: the rows, with the filters you give and not those of the opening view.

`-p`, `--rights` and `--datasources` are those of `export`, and so are the [access rules](export.md#access): a report that binds the
reader's values is refused.

## What counts as the same

- **Columns** are paired by name, or by label, whatever their capitals, spaces and punctuation. Pair the others with
  `--column "Net revenue=sum_amount"`: first the old name, then the report's. A column that stays alone is said, and the result is *not proved*
  until you pair it or leave it out with `--ignore COLUMN`.
- **A row whose values are all empty** is a row. A line with nothing at all is none, nor are the empty rows at the end of an Excel sheet.
- **Rows** are paired by the groups of the report. With `--view detail`, by `--key COLUMN` (repeat it) or, without one, by all that is not a number.
  Two equal rows on one side need two on the other. Their order does not count.
- **Whole numbers and decimals** (`integer`, `numeric`, `decimal`) must be equal to the last digit. **Floating-point numbers** hold about 15 digits, and
  their sums change a little with the order of the rows. When the report's column or the Excel file has such numbers (`double`, `float`, `real`), two values are the
  same to 12 digits, and the result says *but for the last digits of floating-point numbers*, with how many and by how much, when a digit you can see differs.
- **A CSV file beside an exact decimal** is compared more strictly. A number that a floating-point program wrote is the same when only its last digits are off:
  `12345.670000000002` for 12345.67, or the first 15 to 17 digits of a longer one, less than a thousandth away. **A sum of many such numbers is
  further off**, 5000123.4500000123 for 5000123.45 or 4.4e-16 for 0, and is *different*. When every difference looks like that (at most a billionth of the value), the result says so and gives the
  `--tolerance` that covers them all. Run again with it if the old tool did add up floating-point numbers.
- When the old tool rounds, give `--tolerance`: `0.005` for two decimals. The result then says *same within the tolerance*, with how many values needed it.
- **No value is not 0.** In a file, no value and an empty text are written the same, so they count as the same. `--empty N/A` reads a
  text as no value.
- When the file has no fraction of a second, neither has the comparison.

**It asks when a value can be read two ways.** `1.234` is one thousand or one and a bit: the other numbers of the file often tell, and if not, it
stops and asks for `--decimal .` or `--decimal ,`. A date that is not written `2026-03-31` needs its format: `--date-format '%d/%m/%Y'`.
`12.5%` is read as 12.5.

## Days, weeks and time zones

The report counts its days, weeks and hours as your board does: in UTC and from Monday, or as its `board.yml` says ([time zone](time-zone.md),
[first day of the week](region.md)). `compare` prints which, on the line *days*. An old tool set to another zone or another first day gives other
groups. The difference is then real: set `board.yml` as the old tool was, which moves the totals of every report, or accept the new figures. Old weeks that all fall on another day than the
board's are named.

- **A day is compared as it is written**: `2026-03-01T00:00:00+01:00` is the first of March.
- **A time with an offset or a `Z`** is that instant.
- **A time without one** is read in UTC, or in the zone of `--timezone America/New_York`. This option is about the old file only. It does not
  move the report's days. In autumn, the hour that the clock repeats is one hour for such a file: it does not say which of the two it means.
- **A `local_time` field** has the board's own time: a time of the file without an offset is compared with it as it is written, unless
  `--timezone` says another zone.

## A cut result is never "same"

Many tools stop at a number of rows without saying so in the file. The result is *not proved* when:

- the old file has a round number of rows (100, 1,000, 1,500, 10,000...) or fills an Excel sheet. If it is whole, say `--old-complete`;
- the SQL of a side has a row limit (`limit`, `offset`, `top`, `fetch first`, `rownum`, a sample): an old `.sql` file, or the report. Take the limit out. When
  it belongs to the question, a top 10 for example, say so with `--old-complete` for the old side and `--report-complete` for the report;
- the report has more than 10,000 groups, or 200,000 rows in detail. A file and a query are read up to 200,000 rows too. Compare a shorter period, or groups.
  Two sides of 200,000 rows and 6 columns took 10 seconds with a CSV file and 13 with an Excel one, and 580 MB of memory;
- there are no rows on either side.

`compare` cannot see everything: an old file cut at 1,234 rows, a limit inside a view of the database, or rows chosen by their number
(`row_number() ... <= 10`, in a `where` or a `qualify`) look whole. A limit is looked for in the words of the SQL, so a
rare way to write one can be missed.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | the same: every row and every column |
| 1 | different, whatever a cut side leaves out |
| 2 | not compared: a wrong option, a file that cannot be read, a refused report, a database that failed, an audit trail that cannot be written |
| 3 | not proved: a side is cut or has a row limit, a column has no match, or there are no rows. There is no difference, or only missing rows that the cut may explain |

## Differences are data

`compare` prints values of your data on the terminal, and writes them nowhere else: not in the run log, which it does not open, and in no file. In CI,
what is printed is kept in the job's log. There, use `--show 0`: it prints the numbers of rows and of differences, and no value of either side, in an error message
too. A column of the old file that matches nothing is named by its letter, A, B or C: when a file has no line of names, its first row of data stands in
their place. The names of the report's fields, and the values you type in the command, are still printed. `--show 100` lists more differences than
the 20 of the default.

`--audit FILE` adds to the [audit trail](audit-trail.md) that the report was read, by a `read` line for each query, as `export` does for a file. Nothing is
shown that it cannot record.

The export is data as well: keep it out of git, and delete it afterwards.

```bash
yamlboard compare revenue old.csv --reports reports -p start=2026-03-01 -p end=2026-03-31 --show 0
```

## What it does not say

- Whether the old export had the same filters and period.
- Anything on the chart, the formats, the rights or the row-level rules: test these with [data tests](data-tests.md) and by eye.
- That another period would give the same: compare two or three, one with a year's end or a change of clocks in it.

It was tried on DuckDB, PostgreSQL 16 and SQLite, across a change of the clock in New York on the first two, with files made by yamlboard, by these databases and by hand in the forms that other tools write. It was not
tried on an export of each tool.
