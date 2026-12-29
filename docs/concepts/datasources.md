---
title: "Datasources"
description: "How yamlboard connects to DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server/Azure SQL, Oracle, MariaDB/MySQL and SQLite: datasources.yml, SQLAlchemy URLs, drivers and what differs between databases."
---

# Datasources

`datasources.yml`, next to the reports (or `--datasources FILE`), holds one SQLAlchemy URL per name. A report names
its datasource with `datasource:` (default `default`). `${VAR}` is read from the environment, so no password is
written in the file. Quote the URLs. A password is percent-encoded in a URL, in the variable too: `S3cr@t/9` is
`S3cr%40t%2F9`. An entry can also be `name: {url: ..., cache: 10m}`: how long its reports
reuse a result ([Cache query results](../how-to/cache.md)).

```yaml
default: "duckdb:///data/warehouse.duckdb"
files: "duckdb:///:memory:"      # then: sql: select * from 'data/*.parquet'
pg: "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/warehouse"
sf: "snowflake://reporting:${SF_PASSWORD}@myorg-myaccount/SALES/PUBLIC?warehouse=REPORTING_WH&role=REPORTER"
dbx: "databricks://token:${DATABRICKS_TOKEN}@adb-123.7.azuredatabricks.net?http_path=/sql/1.0/warehouses/abc&catalog=sales&schema=reporting"
bq: "bigquery://my-project/sales"
sqlsrv: "mssql+pyodbc://reporting:${MSSQL_PASSWORD}@db:1433/warehouse?driver=ODBC+Driver+18+for+SQL+Server"
ora: "oracle+oracledb://reporting:${ORA_PASSWORD}@db:1521/?service_name=ORCLPDB1"
maria: "mariadb+pymysql://reporting:${MARIADB_PASSWORD}@db:3306/warehouse"   # mysql+pymysql:// for MySQL
lite: "sqlite:///data/app.sqlite"
```

An API has an address and a sign-in in place of a URL:

```yaml
crm:
  api: https://crm.example.com/v2
  auth: {type: bearer, token: "${CRM_TOKEN}"}
```

Each database but DuckDB and SQLite needs its driver, an extra of the package. Connect with a **read-only
account**: yamlboard rolls back every transaction, but the report SQL runs as written.

| Database | Extra | How-to | What differs |
|---|---|---|---|
| DuckDB | none | [DuckDB and files](../how-to/duckdb.md) | Everything; also reads Parquet, CSV, JSON and logs |
| PostgreSQL | `postgres` | [PostgreSQL](../how-to/postgresql.md) | Everything; also [TimescaleDB](../how-to/postgresql.md#timescaledb) |
| Snowflake | `snowflake` | [Snowflake](../how-to/snowflake.md) | Unquoted names fold to upper case. Its SQL is only checked as text so far |
| Databricks SQL | `databricks` | [Databricks SQL](../how-to/databricks.md) | Unity Catalog. Its SQL is only checked as text and on a mocked connection so far |
| BigQuery | `bigquery` | [BigQuery](../how-to/bigquery.md) | No `median`; grains are UTC timestamps. Checked as text and on a mocked connection so far |
| SQL Server, Azure SQL | `mssql` | [SQL Server and Azure SQL](../how-to/sql-server.md) | 2022 or later; no `median`; no `WITH` in the report SQL. Checked as text and on a mocked connection so far |
| Oracle | `oracle` | [Oracle](../how-to/oracle.md) | 12c or later; unquoted names fold to upper case |
| MariaDB, MySQL | `mariadb` | [MariaDB and MySQL](../how-to/mariadb.md) | No `median` |
| SQLite | none | [SQLite](../how-to/sqlite.md) | Dates are text; `median` needs SQLite 3.47 |
| Excel (.xlsx) | none | [Excel workbooks](../how-to/excel.md) | `excel:///path/book.xlsx`: a table per sheet, read as DuckDB does |
| REST APIs | none | [REST APIs](../how-to/rest-api.md), [ServiceNow](../how-to/servicenow.md), [GraphQL](../how-to/graphql.md) | An entry with `api`, read through `sources`. Tested on a stand-in server only so far |
| InfluxDB 3 and 2 | none | [InfluxDB](../how-to/influxdb.md) | An entry with `api`, read through `sources`: `influx_sql` for InfluxDB 3, `flux` for InfluxDB 2. Tested on InfluxDB 3 Core and InfluxDB OSS 2.10 |

A report can also [join several datasources](../how-to/join-datasources.md): a query on each, joined in DuckDB.

A new database means one small class in `dialects.py`, the SQL fragments that differ.

A DuckDB file is opened for each statement and closed after it: an open connection locks the file against every
other process, so the board never keeps a writer (a loader, a notebook) out between queries.

The dev app takes a URL too (`--url`), and reads JDBC-style URLs: `jdbc:postgresql://host:5432/db?user=rep&password=${PGPASSWORD}`
becomes `postgresql+psycopg://rep:…@host:5432/db`, and a bare `data/w.duckdb` opens that file read-only.
