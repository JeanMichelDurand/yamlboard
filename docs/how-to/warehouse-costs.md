---
title: "Warehouse costs: reports for Snowflake, BigQuery and Databricks"
description: "Ready-made yamlboard reports on the cost of Snowflake, BigQuery or Databricks: cost per day and warehouse, idle time, what grew in a week, the costliest queries and people."
---

# Follow what your data warehouse costs

[`examples/warehouse-costs`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/warehouse-costs) holds three reports and a
dashboard, for Snowflake, BigQuery and Databricks. They read the warehouse's own usage views, never your tables.

!!! warning "Not run on a real warehouse yet"
    No Snowflake, BigQuery or Databricks account has run these queries. They were run on small tables with the columns the documentation
    names, translated to DuckDB, and gave the figures counted by hand. Run `yamlboard check` first, compare a month with your
    invoice, and [tell us](https://github.com/JeanMichelDurand/yamlboard/issues) what is wrong.

| Report | What it answers |
|---|---|
| What we spend | The cost of each day, by service and by warehouse, against the period before, and what was paid while nothing ran |
| What grew | The last 7 days that are over against the 7 before, for each warehouse |
| Who and what costs | The costliest queries and people. A query run with other values is the same query |

Try them first on made-up data, from a checkout of yamlboard:

```bash
yamlboard run examples/warehouse-costs
```

## On your warehouse

```bash
cp -r examples/warehouse-costs costs
cp costs/snippets/sources-snowflake.yml.example costs/snippets/sources.yml      # or -bigquery, -databricks
```

1. Write your address under `warehouse` in `costs/datasources.yml`. The driver is an extra: `pip install "yamlboard[snowflake]"`,
   `[bigquery]` or `[databricks]`.
2. Write your price in `costs/snippets/price.sql`: a number, nothing else.
3. Check, then open. `check` runs the queries on the warehouse, which costs a little too:

```bash
yamlboard check costs -p start=2026-12-01 -p end=2026-12-31
yamlboard run costs
```

| | Snowflake | BigQuery | Databricks |
|---|---|---|---|
| Reads | `SNOWFLAKE.ACCOUNT_USAGE` | `INFORMATION_SCHEMA.JOBS` of a region: write yours in place of `region-eu` | `system.billing.usage` and `list_prices` |
| The account needs | The database roles `USAGE_VIEWER` and `GOVERNANCE_VIEWER` | `bigquery.jobs.listAll` and `bigquery.jobs.create` on the project | `select` on both tables |
| `price.sql` | What you pay for a credit | What you pay for a TiB read | The part of the list price you pay: `0.8` for a 20 % discount |
| Idle cost | Yes, but not for adaptive warehouses | No | No |
| Not counted | Storage | Storage, and what runs in a reservation, which is paid by the slot | The cloud provider's own bill for machines and disks |
| By query | Yes | Yes | No: by person and by warehouse, job or cluster |
| History | A year | 180 days | See its documentation |
| Its documentation | [Account Usage](https://docs.snowflake.com/en/sql-reference/account-usage/warehouse_metering_history) | [JOBS view](https://docs.cloud.google.com/bigquery/docs/information-schema-jobs) | [Billable usage](https://docs.databricks.com/aws/en/admin/system-tables/billing) |

!!! warning "Who runs what"
    *Who and what costs* names people and shows the first 300 characters of their queries, which can hold personal data. It
    carries `rights: [cost_details]`, but **rights restrict nothing without an `access.yml`**. Copy `access.yml.example` to
    `access.yml` and set your [sign-in](../concepts/sign-in.md) before anyone else can reach the board. Readers without the
    right then do not see that report, and the dashboard drops its two charts for them. The other reports show to everyone
    you let in.

## What the figures are

- **An estimate.** Usage times one price: no commitment, no free tier, no currency rate. The invoice is what counts.
- **Late.** Snowflake's views are three to eight hours behind. *What grew* leaves today out for that reason, and yesterday can still
  grow a little.
- **The queries add up to less than the total.** Idle time is in none of them, Snowflake leaves out those of a tenth of a second or
  less and those of adaptive warehouses, and only the 200 costliest of each day are read.
- **Databricks: usage without a price counts for nothing.** Usage that has no list price in US dollars in `list_prices` has no
  cost, and the totals leave it out without a word, though its units are counted. To find it, run the query of
  `snippets/sources.yml` on Databricks and look for a `cost` that is NULL.
- **Another warehouse**: write a `snippets/sources.yml` that gives the same columns. They are listed at the top of the sample's.

A dashboard opened often asks the warehouse often. The three reports share one load of the two queries; give the datasource a
[`cache`](cache.md) of some hours, since the views are late anyway:

```yaml
warehouse:
  url: "snowflake://…"
  cache: 6h
```

To be told when the cost goes past an amount, add an [alert](alerts.md) to *What we spend*.
