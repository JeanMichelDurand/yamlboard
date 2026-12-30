---
title: "Excel workbooks: query them with yamlboard"
description: "Read an .xlsx workbook with yamlboard: one table per sheet, in yamlboard lite in your browser and as an excel datasource on the board. Size limit, mixed columns and errors."
---

# Excel workbooks

A workbook (`.xlsx`) is read as a database: **each sheet is a table**, named as the sheet is. The same SQL runs in
yamlboard lite and on the board. Only `.xlsx` (and `.xlsm`) is read: an old `.xls` file is refused, open it in Excel
and save it as `.xlsx`.

## In yamlboard lite

Open [yamlboard lite](https://jeanmicheldurand.github.io/yamlboard/) and drop the workbook in the sidebar. The
*Schema* page lists the sheets; pick one and *Query this table*:

```sql
SELECT region, sum(amount) FROM "Sales 2025" GROUP BY 1
```

Quote a sheet name that has a space or a capital: `"Sales 2025"`. Then *Draft a report* writes the YAML, and a note
under it gives the line for `datasources.yml` (below). The file stays in the tab: nothing is uploaded.

- **Size**: a workbook up to **100 MB**, and up to 1,000 MB once unzipped (a `.xlsx` is a zip; a small one can hold
  far more than its size). Beyond, lite refuses it with the size. Measured in headless Chromium: 17 MB (500,000
  rows) opens in 3 s, 70 MB in 9 s, 140 MB in 18 s, and 281 MB never opened. Keep the sheets you need, or use the
  board, which has no such limit.
- **Network**: DuckDB loads its `excel` extension from its extension repository, once per page.

## On the board

Name the file in `datasources.yml` with an `excel` URL, three slashes then the path (four for an absolute one):

```yaml
# reports/datasources.yml
sales: "excel:////data/sales.xlsx"       # absolute path
budget: "excel:///budget.xlsx"           # from where yamlboard was started
```

```yaml
# reports/sales.yml
datasource: sales
sql: SELECT region, amount FROM "Sales 2025"
```

The board reads the file at each query, so a workbook saved again shows at once (a new sheet too). It
never writes to it. The first use downloads DuckDB's `excel` extension: a machine with no network needs it
installed beforehand (`INSTALL excel` in DuckDB, once). `yamlboard dev --url /data/sales.xlsx` drafts reports on it,
as on any datasource.

## How cells are read

- **The header**: the first row is the column names when it holds text; otherwise the columns are `A1`, `B1`, ...
- **Types** come from the first rows: numbers, text, dates and timestamps.
- **A column that mixes numbers and text** cannot be typed. The whole sheet is then read as text, and said so
  (in lite, a note under the file name; on the board, in the run log), so a sum fails loudly instead of skipping
  cells. Cast what you need: `CAST(amount AS DOUBLE)`. A date is then its Excel serial number
  (`DATE '1899-12-30' + CAST(day AS INTEGER)`). Clean the column in Excel to get its type back.
- **An empty sheet** is left out. A formula gives the value Excel last saved with it.

## When a file is refused

The message says why: *not a zip file* (a renamed file), *an old .xls file, or a workbook with a password* (save it as
`.xlsx` without a password), *no xl/workbook.xml* (not a workbook), *no sheet with rows*, or the size limit above. On
the board the same message shows where the report's data would be.
