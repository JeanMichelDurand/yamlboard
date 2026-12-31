---
title: "Datasources"
description: "How yamlboard connects to DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server/Azure SQL, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino and SQLite: datasources.yml, SQLAlchemy URLs, drivers and what differs between databases."
---

# Datasources

`datasources.yml`, next to the reports (or `--datasources FILE`), holds one SQLAlchemy URL per name. A [form](../how-to/add-a-datasource.md) can write it
for you. A report names
its datasource with `datasource:` (default `default`). `${VAR}` is read from the environment, so no password is
written in the file. Quote the URLs. A password is percent-encoded in a URL, in the variable too: `S3cr@t/9` is
`S3cr%40t%2F9`. An entry can also be `name: {url: ..., cache: 10m}`: how long its reports
reuse a result ([Cache query results](../how-to/cache.md)). `timeout: 30s` there stops a slow query
([Limit the time of a query](../how-to/query-timeout.md)).

```yaml
default: "duckdb:///data/warehouse.duckdb"
files: "duckdb:///:memory:"      # then: sql: select * from 'data/*.parquet'
pg: "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/warehouse"
sf: "snowflake://reporting:${SF_PASSWORD}@myorg-myaccount/SALES/PUBLIC?warehouse=REPORTING_WH&role=REPORTER"
dbx: "databricks://token:${DATABRICKS_TOKEN}@adb-123.7.azuredatabricks.net?http_path=/sql/1.0/warehouses/abc&catalog=sales&schema=reporting"
bq: "bigquery://my-project/sales"
rs: "redshift+redshift_connector://reporting:${REDSHIFT_PASSWORD}@my-cluster.abc123.eu-west-1.redshift.amazonaws.com:5439/dev"
sqlsrv: "mssql+pyodbc://reporting:${MSSQL_PASSWORD}@db:1433/warehouse?driver=ODBC+Driver+18+for+SQL+Server"
ora: "oracle+oracledb://reporting:${ORA_PASSWORD}@db:1521/?service_name=ORCLPDB1"
maria: "mariadb+pymysql://reporting:${MARIADB_PASSWORD}@db:3306/warehouse"   # mysql+pymysql:// for MySQL
ch: "clickhousedb://reporting:${CLICKHOUSE_PASSWORD}@clickhouse:8123/sales"
trino: "trino://reporting:${TRINO_PASSWORD}@trino.example.com:443/hive/sales"
lite: "sqlite:///data/app.sqlite"
```

## Secrets from files

`${file:/run/secrets/pgpassword}` reads a file in place of a variable. Docker and Kubernetes mount secrets that way:

```yaml
pg: "postgresql+psycopg://reporting:${file:/run/secrets/pgpassword}@db:5432/warehouse"
```

It works wherever `${VAR}` does: `datasources.yml`, an [API](../how-to/rest-api.md)'s settings and
[`channels.yml`](../how-to/alert-channels.md).

- Write the whole path. The file holds the value alone, in UTF-8 and 64 KB at most; one line end is dropped.
- In a URL's login or options, the file holds the password **as it is**, not percent-encoded: yamlboard encodes it. A
  file can also hold a whole URL, written as in `datasources.yml` (`pg: "${file:/run/secrets/pg_url}"`).
- The file is read each time its value is used, so a changed secret applies from the next query, without a restart. A
  database query that is running keeps its connection.
- The run log and error messages show `${file:/run/secrets/pgpassword}` in place of the value. `yamlboard validate` does
  not read it.

### From a cloud vault

yamlboard calls no vault itself. On Kubernetes, these tools write a vault's secrets as files, which `${file:}` reads. The
table comes from their documentation: yamlboard was not tried with them.

| Tool | Where the file is |
|---|---|
| [External Secrets Operator](https://external-secrets.io/latest/api/externalsecret/) | It keeps a Kubernetes Secret up to date: mount that Secret as a volume, each key is a file |
| [Secrets Store CSI Driver](https://secrets-store-csi-driver.sigs.k8s.io/topics/secret-auto-rotation) | In the volume you mount, `/mnt/secrets-store` in its examples. It updates a file only when its rotation is turned on |
| [Vault Agent Injector](https://developer.hashicorp.com/vault/docs/deploy/kubernetes/injector/annotations) | `/vault/secrets/<name>`. Set the `agent-inject-template-<name>` annotation so that the file holds the value alone |

Mount the whole volume, not one file with `subPath`: such a file is not updated when the secret changes.

## APIs

An API has an address and a sign-in in place of a URL:

```yaml
crm:
  api: https://crm.example.com/v2
  auth: {type: bearer, token: "${CRM_TOKEN}"}
```

## Databases

Each database but DuckDB and SQLite needs its driver, an extra of the package. Connect with a **read-only
account**: the report SQL runs as written. yamlboard opens a transaction and rolls it back, except on ClickHouse and Trino, which commit each
statement, but only the account's rights protect the data. DuckDB has no accounts: see [what its SQL can reach](../how-to/duckdb.md#what-the-sql-can-reach).

| Database | Extra | How-to | What differs | Tested on |
|---|---|---|---|---|
| DuckDB | none | [DuckDB and files](../how-to/duckdb.md) | Everything; also reads Parquet, CSV, JSON and logs | Real, in CI |
| PostgreSQL | `postgres` | [PostgreSQL](../how-to/postgresql.md) | Everything; also [TimescaleDB](../how-to/postgresql.md#timescaledb) | Real, in CI: 17, TimescaleDB 2.32 |
| Snowflake | `snowflake` | [Snowflake](../how-to/snowflake.md) | Unquoted names fold to upper case | **Not on a real account**: SQL checked as text |
| Databricks SQL | `databricks` | [Databricks SQL](../how-to/databricks.md) | Unity Catalog | **Not on a real account**: text and a mocked connection |
| BigQuery | `bigquery` | [BigQuery](../how-to/bigquery.md) | No `median`; grains are UTC timestamps | **Not on a real account**: text and a mocked connection |
| Amazon Redshift | `redshift` | [Amazon Redshift](../how-to/redshift.md) | One `median` a query | **Not on a real service**: text, a mocked connection, and the driver on PostgreSQL |
| SQL Server, Azure SQL | `mssql` | [SQL Server and Azure SQL](../how-to/sql-server.md) | 2022 or later; no `median`; no `WITH` in the report SQL | **Not on a real server**: text and a mocked connection |
| Oracle | `oracle` | [Oracle](../how-to/oracle.md) | 12c or later; unquoted names fold to upper case | Real, in CI: 18c XE and 23ai Free. Not on 19c |
| MariaDB, MySQL | `mariadb` | [MariaDB and MySQL](../how-to/mariadb.md) | No `median` | Real, in CI: MariaDB 11.4, MySQL 8.4 |
| ClickHouse | `clickhouse` | [ClickHouse](../how-to/clickhouse.md) | No transactions: the account must be read-only | Real, in CI: 26.8. Not on ClickHouse Cloud or a cluster |
| Trino | `trino` | [Trino](../how-to/trino.md) | Each statement is committed: the account must be read-only | Real, in CI: 484, its `memory` catalog. Not on Hive, Iceberg or a cluster |
| SQLite | none | [SQLite](../how-to/sqlite.md) | Dates are text; `median` needs SQLite 3.47 | Real, in CI |
| Excel (.xlsx) | none | [Excel workbooks](../how-to/excel.md) | `excel:///path/book.xlsx`: a table per sheet, read as DuckDB does | Real, in CI |
| REST APIs | none | [REST APIs](../how-to/rest-api.md), [ServiceNow](../how-to/servicenow.md), [GraphQL](../how-to/graphql.md) | An entry with `api`, read through `sources` | **Not on a real service**: a stand-in server |
| InfluxDB 3 and 2 | none | [InfluxDB](../how-to/influxdb.md) | An entry with `api`, read through `sources`: `influx_sql` for InfluxDB 3, `flux` for InfluxDB 2 | Real, in CI: InfluxDB 3 Core and InfluxDB OSS 2. Not on InfluxDB Cloud |
| Neo4j | none | [Neo4j](../how-to/neo4j.md) | An entry with `api`, read in Cypher through `sources` | Real, in CI: Community 5.26 and 2026.11. **Not** on Aura, Enterprise or a cluster |
| ArangoDB | none | [ArangoDB](../how-to/arangodb.md) | An entry with `api`, read in AQL through `sources` | Real, in CI: 3.11 and 3.12, one server. **Not** on a cluster or its cloud |

A report can also [join several datasources](../how-to/join-datasources.md): a query on each, joined in DuckDB.

A new database means one small class in `dialects.py`, the SQL fragments that differ.

PostgreSQL, MySQL, MariaDB, Oracle, SQL Server and Redshift connections stay open between queries. Each is checked before it is used
again, one round trip to the server, and opened anew if the server closed it. A query cut while it runs fails, and is
not run twice.

A DuckDB file is opened for each statement and closed after it: an open connection locks the file against every
other process, so the board never keeps a writer (a loader, a notebook) out between queries.

The dev app takes a URL too (`--url`), and reads JDBC-style URLs: `jdbc:postgresql://host:5432/db?user=rep&password=${PGPASSWORD}`
becomes `postgresql+psycopg://rep:…@host:5432/db`, and a bare `data/w.duckdb` opens that file read-only.
