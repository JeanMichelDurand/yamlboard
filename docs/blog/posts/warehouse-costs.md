---
date: 2026-12-30T09:00:00Z
slug: warehouse-costs
authors: [yamlboard]
title: "Warehouse costs: what grew this week, and what ran for nothing?"
description: "Three questions on a data warehouse bill, on made-up data you can check by hand, then how to point the same reports at Snowflake, BigQuery or Databricks, where we have not run them yet."
---

# Warehouse costs: what grew this week, and what ran for nothing?

!!! warning "We have not run this on a real warehouse"
    The first part runs on made-up data, on your machine, and we ran all of it. The last part, on Snowflake, BigQuery or Databricks, was written from their
    documentation. **No real account has run it.** If you try, [tell us](https://github.com/JeanMichelDurand/yamlboard/issues) what is wrong.

The bill of a data warehouse comes once a month, with one large number. By then the query that doubled it is three weeks old. We make
[yamlboard](https://github.com/JeanMichelDurand/yamlboard), an open source board for SQL reports, and it has three reports for this.

<!-- more -->

## 1. Open it on made-up data

You need Python 3.10 or later and Git.

```bash
git clone --depth 1 --branch v1.13.0 https://github.com/JeanMichelDurand/yamlboard.git
pip install "yamlboard==1.13.0"
yamlboard run yamlboard/examples/warehouse-costs
```

Open *Dashboards*. The company is invented: it pays 3.00 a unit, for three warehouses and some small tasks.

![Columns of the cost per day, stacked by warehouse: the BI warehouse grows in the last ten days](../../images/blog-costs.png)

## 2. What ran for nothing?

*Paid while nothing ran* shows the idle cost: a warehouse that is on, with no query. Get the figures as a file, in another terminal:

```bash
yamlboard export cost_spend --reports yamlboard/examples/warehouse-costs --view detail \
  -p start=2026-12-01 -p end=2026-12-29 --format csv -o spend.csv
python -c "import duckdb; duckdb.sql('''select resource, round(sum(cost), 2) cost, round(sum(idle_cost), 2) idle,
  round(100 * sum(idle_cost) / sum(cost)) percent from 'spend.csv' group by 1 order by 2 desc''').show()"
```

| Warehouse | Cost | Idle | Share |
|---|---|---|---|
| `LOADING_WH` | 1,563.30 | 156.33 | 10 % |
| `BI_WH` | 874.26 | 218.56 | 25 % |
| `SANDBOX_WH` | 434.97 | 347.98 | 80 % |
| `(all)`, the small tasks | 144.99 | not known | |

The smallest warehouse wastes the most: four fifths of what it costs. A shorter delay before it stops by itself is the usual answer.

You can check this. The made-up data is in `snippets/sources.yml`, where the idle shares are written: 0.10, 0.25 and 0.80. The costs of `BI_WH` depend on the day you
run it, because its cost doubles "ten days ago". The others do not.

## 3. What grew?

Open *What grew*. It compares the last 7 days that are over with the 7 before. On 2026-12-30, `BI_WH` was up by 46 %, and the others by 1 to 3 %.
Then *Who and what costs* says why: a new query of `bi_service`, on `marts.events`, that did not exist eleven days ago.

That is the whole method: which warehouse, since when, which query.

## 4. On your warehouse

This is the part we have not run.

```bash
cp -r yamlboard/examples/warehouse-costs costs
cp costs/snippets/sources-snowflake.yml.example costs/snippets/sources.yml
```

There is a file for BigQuery and one for Databricks too. Then:

1. Write your address in `costs/datasources.yml`, and what you pay for a unit in `costs/snippets/price.sql`.
2. Install the driver: `pip install "yamlboard[snowflake]==1.13.0"`, or `bigquery`, or `databricks`.
3. Run `yamlboard check costs -p start=2026-12-01 -p end=2026-12-29`. It runs the queries, which costs a little too.
4. **Compare one full month with your invoice before you show it to anyone.**

Idle cost exists for Snowflake only. The figures are usage times one price: no discount, no free tier. The [guide](../../how-to/warehouse-costs.md) has the
rights that the account needs, and what is not counted.

One of the reports names people and shows their queries. Set your [sign-in](../../concepts/sign-in.md) before you share it.

*The first three parts were run on 2026-12-30 with yamlboard 1.13.0 and Python 3.13, on Linux.*
