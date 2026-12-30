---
title: "Use Databricks SQL with yamlboard"
description: "Connect yamlboard to Databricks SQL: the databricks extra, a SQL warehouse URL with a token, Unity Catalog, and what is not yet tested."
---

# Databricks SQL

```bash
pip install "yamlboard[databricks]"               # databricks-sqlalchemy
```

The [Docker image](docker.md) leaves this driver out: build one with it,
`docker build --build-arg EXTRAS="databricks auth" -t yamlboard .`.

```yaml
# reports/datasources.yml
dbx: "databricks://token:${DATABRICKS_TOKEN}@adb-1234567890123456.7.azuredatabricks.net?http_path=/sql/1.0/warehouses/abcdef1234567890&catalog=sales&schema=reporting"
```

To run the board itself in Databricks, see [Run as a Databricks App](databricks-apps.md).

The host and `http_path` are on the SQL warehouse's **Connection details** tab. `catalog` and `schema` are where
the report SQL's unqualified table names are looked up. Sign in with a personal access token, or better, a service
principal's token, from `${VAR}`.

Give that principal `USE CATALOG`, `USE SCHEMA` and `SELECT` only, and pick a small serverless warehouse that
stops itself when idle: each report view runs a query on it.

Names match ignoring case, and are quoted with backticks when they must be. Sessions run in UTC
(`SET TIME ZONE 'UTC'` on each connection). A NULL sorts last, as on the other databases. `median`, `p90` and `p95` are exact.

The dev app's table list reads the catalog's `information_schema`: Unity Catalog only, not `hive_metastore`.

!!! warning "Not tested on a workspace yet"
    The Databricks dialect's SQL is checked as text, parsed by sqlglot, and sent through a mocked connection
    (`tests/test_more_databases.py`); no workspace has run the test suite. Report what you find on
    [GitHub](https://github.com/JeanMichelDurand/yamlboard/issues).
