---
date: 2026-12-30T10:00:00Z
slug: leave-metabase-or-redash
authors: [yamlboard]
title: "Metabase and Redash: take your SQL questions out, as files"
description: "Turn the saved SQL of Metabase or Redash into YAML reports: get the file, import it, read what could not be converted, and compare the figures. Tried on both, with what is lost."
---

# Metabase and Redash: take your SQL questions out, as files

The SQL that your company saved in a BI tool is work worth keeping. In Metabase and Redash it lives in the tool's own database. We make
[yamlboard](https://github.com/JeanMichelDurand/yamlboard), an open source board where each report is a YAML file, and `yamlboard import` turns
that SQL into such files. It does not take everything. This article shows both sides.

<!-- more -->

You need Python 3.10 or later, an API key of your Metabase or Redash, and an account on your database that can only **read**.

## 1. Get the file

yamlboard never connects to the other tool. You fetch one file. For Metabase:

```bash
export METABASE_API_KEY=...
curl -H "X-API-Key: ${METABASE_API_KEY}" https://metabase.example.com/api/card -o cards.json
```

For Redash:

```bash
export REDASH_API_KEY=...
curl -H "Authorization: Key ${REDASH_API_KEY}" \
  "https://redash.example.com/api/queries?page=1&page_size=250" -o queries.json
```

The file holds your SQL, and Redash's can hold keys. Do not commit it, and delete it when you are done.

## 2. Import it

```bash
pip install "yamlboard[postgres]==1.13.0"
mkdir reports
echo 'default: "postgresql+psycopg://reporting:${PGPASSWORD}@db.example.com:5432/shop"' > reports/datasources.yml
export PGPASSWORD=...
yamlboard import metabase cards.json --out reports --run
yamlboard check reports
```

For Redash, write `import redash queries.json`. `--run` runs each query once, to learn the names and types of its columns.

We tried it on a new Metabase with three SQL questions of our own. This is the end of what it said:

```text
wrote  reports/best-customers.yml
wrote  reports/orders-per-month.yml

Not converted (41):
  ...
  43 (Orders by status): made in the query builder (not SQL)
  question 42 (Orders, optional status): has an optional [[ ]] clause

2 drafted, 41 not converted. Then: yamlboard check reports
```

**Read that list first.** Forty questions were made with Metabase's query builder: thirty-nine examples that a new Metabase comes with, and one of
ours. They have no SQL to take. If most of yours are like that, this command will not help you much. The last one has an optional clause, `[[and status = {{status}}]]`, which
has no equal: rewrite it, or drop the filter, since readers can filter on the board.

On Redash, one query of our two came through. The other was `select * from {{ table }}`. Redash puts that text into the SQL as it is, and
yamlboard refuses to: a value typed by a reader is never SQL.

## 3. Compare the figures

Do not trust an import, ours included. Export the same question from both, and compare. In yamlboard:

```bash
yamlboard export orders-per-month --reports reports --view detail --format csv -o ours.csv
```

In Metabase, download the question's result as CSV. For our *Orders per month*, both files had the same 24 lines, and the orders added up to the
500,000 in the table.

**With Redash, name the period.** A date range becomes a period that the reader picks, and the report opens on the last 7 days, not on the dates
saved in Redash. Without this, our first comparison was wrong:

```bash
yamlboard export orders-per-month --reports reports --view detail --format csv -o ours.csv \
  -p period_start=2026-01-01 -p period_end=2026-12-31
```

With the dates, it gave the same 24 lines again.

## 4. Give readers something more

Until now it is the same table in another place. Open `reports/orders-per-month.yml`. Under `status`, the draft says `groupable: true`, so a reader can already
split the months by status. `view` says what the report opens on. To open on that split:

```yaml
view:
  rows: [month]
  columns: [status]
  measures: [{field: orders, aggregation: sum}]
  chart: line
```

Then `yamlboard run reports`. The file goes into Git, and the next change to it goes through a review.

## What is lost

Charts, dashboards, alerts, schedules and permissions are not imported. The drafts name no right, so everyone who opens the board sees them all: set your
[sign-in](../../concepts/sign-in.md) first. The [guide](../../how-to/import.md) lists what is converted and what is not. If your colleagues build their own
questions with a mouse, [Metabase is the better tool](../../compare/metabase.md) for them.

*Run on 2026-12-30 with yamlboard 1.13.0, Metabase 0.66.4, Redash 25.8.0 and PostgreSQL 16, on Linux. The table is `orders` of the
[PostgreSQL article](postgresql-health-check.md), so you can make it too.*

??? note "The questions we saved"

    Metabase, *Orders per month*, with `since` a date that is 2026-01-01 by default:

    ```sql
    select date_trunc('month', ordered_on)::date as month, status, count(*) as orders
    from orders
    where ordered_on >= {{since}}
    group by 1, 2
    order by 1, 2
    ```

    Redash, the same, with `where ordered_on between '{{ period.start }}' and '{{ period.end }}'` and `period` a date range, from 2026-01-01 to 2026-12-31.
