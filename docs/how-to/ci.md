---
title: "Check yamlboard reports in CI"
description: "Validate yamlboard report files in a CI pipeline: yamlboard validate exit codes, rendering the SQL with yamlboard sql, and a GitHub Actions example."
---

# Check reports in CI

Reports are files, so they are reviewed and tested like code. Two commands need no database:

```bash
yamlboard validate reports/       # loads every file; exit 1 if one does not load
yamlboard sql reports/sales.yml -p start=2026-01-01 -p end=2026-06-30 --dialect postgresql
```

`validate` reports unknown or unused `:parameters`, duplicate names, a view that uses a field in a way the field does
not allow, grains on a non-date field, a sum or a max on a non-numeric field, and rights not defined in `access.yml`.
`sql` prints the SQL of the report's default view for a dialect
(`duckdb`, `postgresql`, `snowflake`, `oracle`, `mariadb`, `sqlite`), so a change to a report shows up as a diff.

## GitHub Actions

```yaml
name: reports
on: [pull_request]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with: {python-version: "3.13"}
      - run: pip install "yamlboard[auth]"          # auth: validate reads access.yml
      - run: yamlboard validate reports
      - run: yamlboard sql reports/sales.yml -p start=2026-01-01 -p end=2026-06-30 --dialect postgresql
```

Add the driver's extra for a datasource whose connection you check (`yamlboard[postgres]`). `validate` does not
connect to a database: running a report against a test database is a job of your own, with the same URL syntax as
`datasources.yml`.
