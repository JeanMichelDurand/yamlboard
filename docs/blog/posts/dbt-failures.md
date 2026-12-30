---
date: 2026-12-30T11:00:00Z
slug: dbt-failures
authors: [yamlboard]
title: "dbt: which model failed, and since when?"
description: "Ten minutes to a board on your dbt runs: break a model in a tiny DuckDB project, then see what failed, since which run, and what it kept from being built. No dbt package, no warehouse."
---

# dbt: which model failed, and since when?

dbt says what failed in **this** run. It does not say whether it also failed yesterday. The answer is in a file that dbt writes at each run, and
writes over at the next one. Keep the files and you have a history. We make [yamlboard](https://github.com/JeanMichelDurand/yamlboard), an open
source board for SQL reports, which has four reports that read those files.

<!-- more -->

You need Python 3.10 or later and Git. The project below uses DuckDB, so there is no warehouse to connect to.

## 1. A small dbt project

```bash
git clone --depth 1 --branch v1.13.0 https://github.com/JeanMichelDurand/yamlboard.git
pip install "yamlboard==1.13.0"
python -m venv dbt-env && dbt-env/bin/pip install "dbt-core==1.12.8" "dbt-duckdb==1.12.0"
mkdir -p shop/models && cd shop
cat > dbt_project.yml <<'EOF'
name: shop
version: "1.0"
profile: shop
EOF
cat > profiles.yml <<'EOF'
shop:
  target: dev
  outputs:
    dev: {type: duckdb, path: shop.duckdb}
EOF
echo "select i as order_id, i % 100 as customer_id, (i * 7) % 90 as amount from range(1000) t(i)" > models/stg_orders.sql
echo "select order_id, customer_id, amount from {{ ref('stg_orders') }} where amount > 0" > models/orders.sql
echo "select customer_id, sum(amount) as revenue from {{ ref('orders') }} group by 1" > models/customers.sql
cat > models/schema.yml <<'EOF'
models:
  - name: orders
    columns:
      - name: order_id
        data_tests: [unique, not_null]
EOF
```

dbt has an environment of its own: it and yamlboard need not agree on the versions of their libraries.

## 2. Keep each run

This is the only thing to change in a real project. Save it as `run.sh`:

```bash
cat > run.sh <<'EOF'
../dbt-env/bin/dbt build "$@"; status=$?
mkdir -p dbt_history && cp target/run_results.json "dbt_history/$(date -u +%Y%m%dT%H%M%S).json"
exit $status
EOF
sh run.sh
```

It ends with `PASS=5`. Now break a model, with a typing mistake in a column, and run twice, as two bad nights would:

```bash
sed -i.bak 's/customer_id, amount/customer_id, amout/' models/orders.sql
sh run.sh
sh run.sh
```

Each run now ends with one error and three skipped: `PASS=1 WARN=0 ERROR=1 SKIP=3`.

## 3. The board

```bash
cp -r ../yamlboard/examples/dbt-runs dbt-board
cp dbt-board/from_dbt/*.sql dbt-board/snippets/
yamlboard check dbt-board
yamlboard run dbt-board
```

The second line replaces the sample data by two queries that read `dbt_history/` and `target/manifest.json`. In your own project, write your
paths there.

Open *Failures and warnings*, then *Detail*. Four lines:

| Name | State | Runs in a row |
|---|---|---|
| `orders` | Failed | 2 |
| `customers` | Skipped | 2 |
| `not_null_orders_order_id` | Skipped | 2 |
| `unique_orders_order_id` | Skipped | 2 |

*Since* gives the first bad run, *Last OK* the last good one, and *What dbt said* names the column `amout`. One line is a mistake, and the three others
wait for it. Open *What depends on what* and choose *Graph* to see it at a glance:

![A graph of three models: stg_orders, then orders, in red, then customers](../../images/blog-dbt.png)

Repair the model, run again, and *Failures and warnings* is empty:

```bash
mv models/orders.sql.bak models/orders.sql
sh run.sh
```

## What it does not say

- A run that stops before its first model, on a mistake in the project, writes no result: it is in none of the reports.
- *Slower than usual* needs five earlier runs of a model before it says anything.
- If dbt runs in a container that is thrown away, copy the files to a place that stays.

The [guide](../../how-to/dbt-runs.md) has the rest, with what we have not tested: dbt Cloud, for one.

*Run on 2026-12-30 with yamlboard 1.13.0, dbt Core 1.12.8, dbt-duckdb 1.12.0 and Python 3.13, on Linux.*
