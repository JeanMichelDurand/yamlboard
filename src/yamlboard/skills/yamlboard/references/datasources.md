# Datasources and secrets

`datasources.yml`, in the reports folder, holds one connection per name. A report names its own with `datasource:`; without it,
it uses `default`.

```yaml
default: "duckdb:///data/shop.duckdb?access_mode=read_only"
files: "duckdb:///:memory:"
```

| Database | Address |
|---|---|
| DuckDB file | `duckdb:///data/shop.duckdb?access_mode=read_only` |
| Data files (CSV, Parquet, JSON) | `duckdb:///:memory:`, and the file in the report's SQL |
| SQLite | `sqlite:///data/app.sqlite` |
| PostgreSQL | `postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/shop` |
| Snowflake | `snowflake://reporting:${SF_PASSWORD}@myorg-myaccount/SALES/PUBLIC?warehouse=REPORTING_WH&role=REPORTER` |
| Databricks SQL | `databricks://token:${DATABRICKS_TOKEN}@HOST?http_path=/sql/1.0/warehouses/ID&catalog=sales&schema=reporting` |
| BigQuery | `bigquery://my-project/sales` |
| SQL Server | `mssql+pyodbc://reporting:${MSSQL_PASSWORD}@db:1433/shop?driver=ODBC+Driver+18+for+SQL+Server` |
| Oracle | `oracle+oracledb://reporting:${ORA_PASSWORD}@db:1521/?service_name=ORCLPDB1` |
| MariaDB, MySQL | `mariadb+pymysql://reporting:${MARIADB_PASSWORD}@db:3306/shop`, `mysql+pymysql://…` |
| ClickHouse | `clickhousedb://reporting:${CLICKHOUSE_PASSWORD}@clickhouse:8123/sales` |
| Trino | `trino://reporting:${TRINO_PASSWORD}@trino.example.com:443/hive/sales` |
| Amazon Redshift (never run on it: tell the person) | `redshift+redshift_connector://reporting:${REDSHIFT_PASSWORD}@HOST:5439/dev` |

- Quote each address: it holds `:` and `?`.
- Three slashes then the path is a relative path (`duckdb:///data/shop.duckdb`), four an absolute one
  (`duckdb:////srv/data/shop.duckdb`). A relative path starts from **the folder where the command is run**, not from the
  reports folder. Always run the commands from the same place, the project's root, and tell the person which one.
- `${NAME}` is read from the environment. A password in a variable is percent-encoded: `S3cr@t/9` is written `S3cr%40t%2F9`.
  `${file:/run/secrets/pgpassword}` reads a file that holds the password as it is.
- Do not read the variable's value, and do not print it. If it is not set, ask the person to set it in their own terminal.
- Give `git` no secret: `.env` and `.streamlit/secrets.toml` belong in `.gitignore`. So do `.venv/` and `logs/`, where yamlboard writes each
  query it runs, with its values.

## Look at the tables

Use the database's own client if there is one. Else use the Python that has yamlboard, from the project's root, with `select` only. For a
DuckDB file:

```bash
python -c "import duckdb; c = duckdb.connect('data/shop.duckdb', read_only=True); print(c.sql('describe orders')); print(c.sql('select min(order_date), max(order_date), count(*) from orders'))"
```

For another database, `sqlalchemy.create_engine` takes the same address; read the password from the environment, in the code.

One program that has a DuckDB file open can stop another from writing to it. yamlboard opens the file for each query and closes it after.
Close yours too. If the program that fills the file complains of a lock, point the board at a copy.

## Data files

```yaml
id: visits
title: Visits
datasource: files
sql: select day, page, visits from read_csv('data/visits.csv')
result_columns:
  - {name: day, type: date, filterable: true, groupable_rows: true, grains: [day, month]}
  - {name: page, filterable: true, groupable: true}
  - {name: visits, type: integer, measures: [sum]}
view: {chart: line, rows: [day], measures: [{field: visits, aggregation: sum}]}
```

`read_parquet('data/*.parquet')` and `read_json_auto('data/*.json')` work the same way.

## A read-only account

yamlboard rolls back its transaction, but the SQL of a report runs as written: the account's rights are the limit. On
PostgreSQL, a person who administers the database runs:

```sql
create role reporting login password '…';
grant usage on schema public to reporting;
grant select on all tables in schema public to reporting;
```

Propose this text; do not create accounts or grant rights yourself.

## What differs between databases

- The report's SQL is in the database's own language. yamlboard adds the grouping, the filters and the limits around it.
- `median`, `p90` and `p95` do not exist on MariaDB, MySQL, BigQuery and SQL Server: leave them out of `measures`. On SQLite,
  `median` needs SQLite 3.47.
- ClickHouse and Trino commit each statement at once: the account must be read-only.
- SQL Server does not accept a `with` at the start of a report's SQL: write sub-queries.
- SQLite has no date type: keep dates as text `YYYY-MM-DD` and declare the field `type: date`.
- Unquoted names are in upper case on Snowflake and Oracle. A field's `name` finds its column in any case.
- Every session is in UTC, and so are the days yamlboard counts, unless a `board.yml` says `time_zone`
  ([time zones](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/time-zone/)).

One page per database: <https://jeanmicheldurand.github.io/yamlboard/docs/concepts/datasources/>. A report can also read a REST
API or join several databases:
<https://jeanmicheldurand.github.io/yamlboard/docs/how-to/join-datasources/>.
