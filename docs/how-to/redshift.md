---
title: "Use Amazon Redshift with yamlboard"
description: "Connect yamlboard to Amazon Redshift: the redshift extra, the URL, a read-only account, what differs from PostgreSQL, and what is not yet tested."
---

# Amazon Redshift

!!! warning "Not tested on Redshift yet"
    No cluster and no serverless workgroup has run this. The SQL follows Redshift's documentation; it is checked as text, parsed by
    sqlglot and sent through a mocked connection (`tests/test_more_databases.py`). Amazon's driver was tried by hand on a PostgreSQL 17
    server in place of Redshift: periods, aggregates and filters gave what DuckDB gives, and the time limit stopped a query. Run `yamlboard check` first, and
    report what you find on [GitHub](https://github.com/JeanMichelDurand/yamlboard/issues).

```bash
pip install "yamlboard[redshift]"                 # Amazon's driver, redshift-connector, and sqlalchemy-redshift
```

The [Docker image](docker.md) leaves this driver out: build one with it,
`docker build --build-arg EXTRAS="redshift auth" -t yamlboard .`.

```yaml
# reports/datasources.yml
rs: "redshift+redshift_connector://reporting:${REDSHIFT_PASSWORD}@my-cluster.abc123.eu-west-1.redshift.amazonaws.com:5439/dev"
```

The connection is encrypted and the server's certificate checked (`sslmode=verify-full`), unless the URL says otherwise.
Signing in with IAM was not tried.

Use an account that only reads:

```sql
create user reporting password '…';
grant usage on schema sales to reporting;
grant select on all tables in schema sales to reporting;
```

yamlboard rolls back every transaction, but the report SQL runs as written: the account's rights are what limits it.

## What differs from PostgreSQL

- **One `median` in a query.** Redshift refuses two medians of different fields in one query: *within group ORDER BY clauses for
  aggregate functions must be the same*. Show them one at a time.
- **Names keep their case.** yamlboard sets `enable_case_sensitive_identifier` on its connections, because Redshift otherwise puts
  the quoted names of a result in lower case. In the report's SQL, a quoted name must then be written as it is stored;
  unquoted names are lower case, as before.
- **An average of integers keeps its decimals**, where Redshift's `avg()` gives an integer. That is for the averages yamlboard
  writes: in the report's own SQL, write `avg(cast(qty as double precision))`.
- **The time limit** of [`timeout`](query-timeout.md) is `statement_timeout`, which counts the wait in the queue.
- Sessions run in UTC.
