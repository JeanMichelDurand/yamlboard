---
title: "Use SQL Server or Azure SQL with yamlboard"
description: "Connect yamlboard to SQL Server 2022, Azure SQL Database or Managed Instance: the mssql extra, ODBC Driver 18, Entra ID sign-in, what differs, and what is not yet tested."
---

# SQL Server and Azure SQL

```bash
pip install "yamlboard[mssql]"                    # pyodbc
```

pyodbc needs Microsoft's **ODBC Driver 18 for SQL Server** on the machine (`msodbcsql18`: see Microsoft's install
page for your system). The [Docker image](docker.md) has neither pyodbc nor that driver: an image for SQL Server
adds the `mssql` extra and installs `msodbcsql18` in its own Dockerfile.

```yaml
# reports/datasources.yml
sqlsrv: "mssql+pyodbc://reporting:${MSSQL_PASSWORD}@db.example.com:1433/warehouse?driver=ODBC+Driver+18+for+SQL+Server"
azsql: "mssql+pyodbc://@myserver.database.windows.net:1433/warehouse?driver=ODBC+Driver+18+for+SQL+Server&authentication=ActiveDirectoryMsi"
```

Sign in with a SQL login from `${VAR}`, or on Azure with Microsoft Entra ID: `authentication=ActiveDirectoryMsi`
(the managed identity of the machine running yamlboard), `ActiveDirectoryServicePrincipal` (user name = client id,
password = secret) or `ActiveDirectoryInteractive` on a desktop. ODBC Driver 18 encrypts by default; for a test
server with a self-signed certificate, add `&TrustServerCertificate=yes`.

Give that login the `db_datareader` role, or `SELECT` on the reporting schema only.

What differs:

- **SQL Server 2022 or later**, Azure SQL Database or Azure SQL Managed Instance: date grains use `DATETRUNC`
  (weeks from Monday, `iso_week`; another [first day](region.md) is refused).
- **No median.** SQL Server has no median aggregate (`PERCENTILE_CONT` is a window function): a report that offers
  `median` (or shows it in its view or an alert) is refused, with the reason in `yamlboard validate`; a field that
  lists no `measures` offers none. `p90` and `p95` are refused too.
- An `avg` is computed as a float: SQL Server's `avg` of integers is an integer. An `integer` field's `sum` and
  every count are `BIGINT` (`count_big`): SQL Server keeps them in `INT`, which overflows past 2,147,483,647.
- The report SQL is wrapped as a subquery: it cannot start with `WITH` (write the common table expression as a
  subquery, or as a view) nor end with an `ORDER BY` (the board sorts).
- `[` is a LIKE wildcard too: a *contains* filter escapes it.
- No session time zone. `SYSDATETIME()` is the server's clock: UTC on Azure SQL, the machine's on SQL Server.
- Names are quoted with brackets when they must be, and match as the database's collation says (usually ignoring
  case).

!!! warning "Not tested on a server yet"
    The SQL Server dialect's SQL is checked as text, parsed by sqlglot, and sent through a mocked connection
    (`tests/test_more_databases.py`); no server has run the test suite. Report what you find on
    [GitHub](https://github.com/JeanMichelDurand/yamlboard/issues).
