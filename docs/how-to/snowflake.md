---
title: "Use Snowflake with yamlboard"
description: "Connect yamlboard to Snowflake: the snowflake extra, password, key-pair or single sign-on URLs, upper-case name folding, and what is not yet tested."
---

# Snowflake

```bash
pip install "yamlboard[snowflake]"                # snowflake-sqlalchemy
```

```yaml
# reports/datasources.yml
sf: "snowflake://reporting:${SF_PASSWORD}@myorg-myaccount/SALES/PUBLIC?warehouse=REPORTING_WH&role=REPORTER"
```

The URL is `account/database/schema`, with the warehouse and role as query parameters. Sign in with:

- a password from `${VAR}`, as above;
- a key pair: `?private_key_file=…`;
- single sign-on: `?authenticator=externalbrowser`.

To run the board itself in Snowflake, see [Run in Snowflake](snowflake-services.md).

Use a role that can only `select`, on a small warehouse set to suspend itself.

Unquoted names fold to upper case in Snowflake. A field `name` still matches its column ignoring case, so
`orderDate` in the YAML finds `ORDERDATE` (see [Report files](../concepts/reports.md#names-and-case)). Output keys
keep the `name` as written. Sessions run in UTC.

!!! warning "Not tested on an account yet"
    The Snowflake dialect's SQL is checked as text only; no Snowflake account has run the test suite. Report what
    you find on [GitHub](https://github.com/JeanMichelDurand/yamlboard/issues). The test is ready:
    `YAMLBOARD_TEST_SNOWFLAKE_URL=… uv run pytest tests/test_sql_databases.py`.
