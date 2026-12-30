# Check the files and the figures

Run these from the project's root, in this order. Each exits 1 when something is wrong.

```bash
yamlboard validate reports --strict      # reads the reports, the dashboards and access.yml; no database
yamlboard check reports                  # runs each report on its database
yamlboard test reports                   # runs the reports' own tests
```

A report whose parameters are `required` needs values. `-p` gives them, to every report that has the parameter, or to one:

```bash
yamlboard check reports -p start=2026-01-01 -p end=2026-01-31 -p late-orders:days=3
```

If this version of yamlboard does not know `--strict`, it cannot see a misspelt key nor read a dashboard: compare those by eye with
[report.md](report.md) and [dashboard.md](dashboard.md), and say so.

## Read an error

| It says | It means |
|---|---|
| `sql uses undeclared parameters: start` | Add it to `parameters` |
| `parameters never used in sql: s` | Remove it, or use it. After `::`, as in `:s::date`, it is not seen: write `cast(:s as date)` |
| `sum need a numeric field, not string` | Give the column `type: number` or `integer` |
| `'amount' is not a field with groupable_rows` | The view groups by a field that does not allow it: `groupable: true`, or another field |
| `avg of 'amount' is not allowed by the field` | Add `avg` to the field's `measures`, or change the view |
| `Input should be a valid tuple` | A list is expected: `rows: [order_date]` |
| `mapping values are not allowed here` | A text with `: ` in it needs quotes |
| `fields not in the SQL result: regio` | From `check`: the `name` is no column of the query. Look at the SQL |
| `start is required; … add, with your values: -p …` | Give the values, as it says |
| `database does not exist` | A relative path: run the command from the project's root |
| `unknown key view.row: did you mean rows?` | A misspelt or invented key, which yamlboard would ignore |
| `chart 1 (sales): sales: row 'product' is not allowed` | The dashboard asks for what the report does not allow: `groupable: true` on the field, or another field |

Fix the cause. Do not delete a test, a rule or a right to make an error go away. After three tries on the same error, show it to the
person.

## Look at the figures

A report that loads can still be wrong. Compare at least one total with a query of your own, over the same days:

```bash
yamlboard export sales --reports reports --format csv -o sales.csv -p start=2026-01-01 -p end=2026-01-31
yamlboard sql reports/sales.yml -p start=2026-01-01 -p end=2026-01-31 --dialect duckdb
```

A report with `rights` needs `--rights NAME` here once there is an `access.yml`, and refuses the option before. A report that binds `:reader_`
values is never exported. `export` writes what the report opens on, grouped (`--view detail` writes rows, 100,000 at most). `sql` prints the query that
yamlboard sends; `--dialect` is `duckdb` (default), `postgresql`, `snowflake`, `oracle`, `mariadb` or `sqlite`. Do not leave the
exported file in the project: it holds data. `export` and `run` also write `logs/` where they are run, with the SQL and its values; `--log-dir` puts it elsewhere.

If you can open a browser, look at the board too ([install.md](install.md#open-the-board)): is the chart readable, does the period
hold data, are the labels words a reader knows?

## Without a shell

Some assistants work inside a data platform and cannot run these commands. Then:

1. Run the report's SQL there, with values in place of the parameters, and compare its columns with `result_columns`, name by name.
2. Compare each key with the examples of [report.md](report.md) and with the
   [JSON Schema](https://jeanmicheldurand.github.io/yamlboard/docs/schema/report.json).
3. **Say that the files are not validated.** The person runs the three commands above on a machine that has yamlboard, or lets the
   project's CI do it. `yamlboard init` writes such a workflow, and
   [Check reports in CI](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/ci/) has others.
