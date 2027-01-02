---
title: "CI checks for yamlboard reports"
description: "Check report files in a CI pipeline: yamlboard validate reads the YAML, yamlboard check runs each report on a staging database, with GitHub Actions and GitLab templates."
---

# Check reports in CI

Reports are files, so they are reviewed and tested like code. Three commands, from the cheapest up:

```bash
yamlboard validate reports/       # reads the YAML only; exit 1 if a file does not load
yamlboard sql reports/sales.yml -p start=2026-01-01 -p end=2026-06-30 --dialect postgresql
yamlboard check reports/          # runs each report on its datasource; exit 1 if any fails
```

## validate and sql: no database

`validate` reports unknown or unused `:parameters`, duplicate names, a view that uses a field in a way the field does
not allow, grains on a non-date field, a sum or a max on a non-numeric field, and rights not defined in `access.yml`.
`sql` prints the SQL of the report's default view for a dialect (`duckdb`, `postgresql`, `snowflake`, `oracle`,
`mariadb`, `sqlite`), so a change to a report shows up as a diff; `-r NAME=V1,V2` gives the reader values of a
[row-level security](../concepts/row-level-security.md) report.

## Strict: misspelt keys and dashboards

Two mistakes load without an error: yamlboard ignores a key it does not know, and `validate` does not read dashboards. With
`--strict` it does, and exits 1 for them too:

```bash
yamlboard validate reports/ --strict
```

```text
warn   dashboards/overview.json: chart 3 (tickets): left out: filter on region: the report has no such filter
error  reports/sales.yml: unknown key result_columns.2.filtrable: did you mean filterable?
error  dashboards/overview.json: chart 1 (sales): sales: row 'product' is not allowed
```

- **Reports**: each key yamlboard does not know, at any level, and a key written twice. Names that are yours, such as those of `colors` and
  `snippets`, are free. So is a key of the top level that starts with `x-`, the usual place for YAML anchors.
- **Dashboards**: a file that does not load, a report that does not exist, a misspelt key, and what a chart would leave out because its report
  does not allow it: a field, a measure, a grain. The board says the same on the chart, once someone opens it.
- A filter or a period of the whole dashboard that one chart cannot take is a warning: the other charts may use it. A filter that no
  chart can take is an error.

The messages on dashboards name fields, never the values of a filter: they can be customers, and a CI log is read widely.

It needs no database. Without `--strict`, `validate` names a misspelt key only when a required one is missing.

## check: on a staging database

`validate` reads the YAML only: a column renamed in the database, or SQL another database does not accept, shows only
when a reader opens the report. `check` runs each report on its datasource, in two steps:

1. A **probe**: the report's SQL wrapped in `WHERE 1 = 0`, so no row comes back. It fails when the SQL does not
   compile there or a field names no column of the result.
2. The **default view**, the aggregate a reader sees first. It fails when a measure of a field declared `number` or
   `integer` returns a value that is not a number, and warns when such a field groups the view and mixes numbers and
   texts. It reads the view's own measures only: a text elsewhere does not show. `--probe-only` skips this step.

```bash
yamlboard check reports/ -p start=2026-12-01 -p end=2026-12-07 -p ash-activity:datedeb=2026-12-06
```

`-p NAME=VALUE` goes to every report that declares `NAME`, and `-p REPORT_ID:NAME=VALUE` to one report only. A
parameter given neither keeps its `default`; a required one without a default fails its report, with the `-p` options to
add in the message, and so does a `REPORT_ID:NAME` the report does not declare. A report that binds a reader's values
runs as a reader with none (`IN (NULL)`, no rows), but its SQL and columns are checked. The exit code is 1 when any report fails.

**A report with `explore` is asked more.** `validate` sees in the file that the `sql` uses the two parameters of the period, not that it limits its rows with them:
`where :since is not null` uses one too. `check` proves it. It asks the `sql` for one hour of 1971 and one of 2100: a row in the answer means that a page would read the whole table, and the
report is refused. So is an `sql` that always gives a row, as a fixed line in a `union all`, or an aggregate without `group by`. It also runs the page's queries on the period that the page opens on, with the limit of time they have there, and looks for two rows that the `key` does not
tell apart. It warns when a query was stopped, and when nothing was proved: no row in the period, or a report that uses a reader's values, as `check` runs as a reader
without any. Give a period that has rows, with `-p`.

**A report must be one query.** `check` and `test` refuse, without running it, SQL that holds several statements or closes a parenthesis
that it did not open. A `;` at the end is accepted. They only warn when the settings of the database decide how the SQL is read, as with a
quote after a backslash.

yamlboard runs the query inside a transaction that it rolls back. That undoes what the query itself changed, on the databases that have
transactions (not ClickHouse or Trino). It does not undo what a function writes outside the transaction (a sequence, a file, a remote call),
and it does not make the account read-only: give CI a **read-only login** in any case. The password comes
from a CI secret through `${VAR}` in `datasources.yml`, and the job runs the pull request's own code with it: the
GitHub template asks for required reviewers on its `staging` environment, the GitLab one for a protected variable. The
runner must reach the staging database: in practice a runner inside its network.

### Pull requests from people you do not trust

`check` and `test` run the SQL of the pull request, so treat them as you treat its code. On DuckDB that SQL can also read and write the
files of the runner, and it needs no password for that.

- Run only `validate` on them, `--strict` if you like: it runs no SQL.
- Run `check` and `test` once a maintainer has read the change, or after the merge.
- Do not run them on a runner of your own network, nor in a job that holds a secret. On GitHub, do not use `pull_request_target` to give a
  fork's pull request your secrets.

## In JSON, for a program

`--format json`, on `validate`, `check` and `test`, prints one JSON document in place of the lines: each problem with its file, its line, the
key it is about and what that key takes. It holds no value of the data and no secret: [what it holds](../reference/answer-json.md).

## Templates

On GitHub, the [yamlboard GitHub Action](github-action.md) runs both commands and annotates each error on
its file. Or copy a template from [`examples/ci/`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/ci):

| File | Copy it to |
|---|---|
| [`github-action.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/ci/github-action.yml) | `.github/workflows/reports.yml`, with the action |
| [`github-actions.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/ci/github-actions.yml) | `.github/workflows/reports.yml` |
| [`gitlab-ci.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/ci/gitlab-ci.yml) | `.gitlab-ci.yml`, or include it |

For `validate` alone, no secret is needed:

```yaml
name: reports
on: [pull_request]
jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with: {python-version: "3.13"}
      - run: pip install "yamlboard[auth]"          # auth: validate reads access.yml
      - run: yamlboard validate reports
```
