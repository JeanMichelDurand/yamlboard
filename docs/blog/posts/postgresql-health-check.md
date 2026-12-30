---
date: 2026-12-30T12:00:00Z
slug: postgresql-health-check
authors: [yamlboard]
title: "PostgreSQL: find a blocked session, a useless index and a missing one"
description: "Ten minutes with a throwaway PostgreSQL: make three common problems on purpose, then find each one on a board of ready-made reports, with an account that cannot read your tables."
---

# PostgreSQL: find a blocked session, a useless index and a missing one

PostgreSQL knows who blocks whom and which index nobody uses. It tells you in system views that few people can query from memory. We make
[yamlboard](https://github.com/JeanMichelDurand/yamlboard), an open source board for SQL reports, and it comes with thirteen reports on those
views. Here we make three problems on purpose, then find them.

<!-- more -->

You need Python 3.10 or later, Docker and Git. Nothing here touches a database you care about.

## 1. A database with problems

```bash
docker run -d --name pg-demo -p 127.0.0.1:5433:5432 -e POSTGRES_PASSWORD=demo postgres:17 \
  -c shared_preload_libraries=pg_stat_statements
git clone --depth 1 --branch v1.13.0 https://github.com/JeanMichelDurand/yamlboard.git
pip install "yamlboard[postgres]==1.13.0"
```

Save this as `shop.sql`: 20,000 customers and 500,000 orders.

```sql
create table customers (customer_id bigint primary key, name text not null);
create table orders (
  order_id bigint primary key,
  customer_id bigint not null references customers,
  status text not null,
  ordered_on date not null
);
insert into customers select i, 'Customer ' || i from generate_series(1, 20000) i;
insert into orders
select i, 1 + i % 20000, case i % 10 when 0 then 'open' else 'shipped' end, date '2026-01-01' + (i % 360)::int
from generate_series(1, 500000) i;
create index orders_status on orders (status);
create index orders_ordered_on on orders (ordered_on);
create index orders_ordered_on_status on orders (ordered_on, status);
analyze;
select count(*) from orders where ordered_on = '2026-06-01' and status = 'open';
```

Load it, then create the account that the reports use:

```bash
docker exec -i pg-demo psql -q -U postgres -v ON_ERROR_STOP=1 < shop.sql
docker exec -i pg-demo psql -q -U postgres -v ON_ERROR_STOP=1 < yamlboard/examples/dba/postgresql/setup.sql
docker exec pg-demo psql -q -U postgres -c "alter role yamlboard_dba password 'demo'"
```

`setup.sql` is worth reading before you use it on a real server. The account may read the statistics of the server, and no row of your tables.

## 2. The board

```bash
cp -r yamlboard/examples/dba/postgresql pg-board
rm -r pg-board/optional
echo 'default: "postgresql+psycopg://yamlboard_dba:${DBA_PG_PASSWORD}@127.0.0.1:5433/postgres"' > pg-board/datasources.yml
export DBA_PG_PASSWORD=demo
yamlboard check pg-board
yamlboard run pg-board
```

`check` runs each report once and says `ok` thirteen times. The folder `optional` holds a report that needs one more extension.
The board opens on <http://localhost:8501>. A yellow note says that everyone can see these reports: true, and fine on your own machine.

## 3. Who blocks whom

In a second terminal, one person changes an order and goes for coffee. Another wants the same row:

```bash
docker exec -d pg-demo psql -U postgres -c "begin; update orders set status = 'shipped' where order_id = 10; select pg_sleep(300)"
sleep 1
docker exec -d pg-demo psql -U postgres -c "update orders set status = 'open' where order_id = 10"
```

Open *Locks and blocked sessions*. The red session blocks, the blue one waits:

![A graph of two sessions: an arrow named public.orders goes from the first, in red, to the second, in blue](../../images/blog-postgresql.png)

*Detail* gives the SQL of both, and how long the second has waited. The figure is the time when the page ran: run it again and it grows.

## 4. The indexes

Open *Indexes*, then *Detail*. Two of the five have a finding:

| Index | Finding | Why |
|---|---|---|
| `orders_ordered_on` | Redundant | `orders_ordered_on_status` starts with the same column, so it can do the same work |
| `orders_status` | Unused | Nothing has read it since the counters started |

Now *Foreign keys without an index*. It has one line: `orders.customer_id`. Each time you delete a customer, PostgreSQL reads all 500,000 orders
to see if one is theirs. The report gives the command to consider:

```sql
create index concurrently on public.orders (customer_id)
```

`concurrently` lets people write to the table meanwhile, but it waits for the transactions already open: ours from section 3 would hold it for
up to five minutes. So end that forgotten session first, then create the index:

```bash
docker exec pg-demo psql -U postgres -c "select pg_terminate_backend(pid) from pg_stat_activity where query like 'begin;%' and pid <> pg_backend_pid()"
docker exec pg-demo psql -U postgres -c "create index concurrently on public.orders (customer_id)"
```

Run the report again, and the line is gone.

## On a real server

**Do not drop an index because a report says "unused".** It only says that this server has not read it since its counters started. A
yearly report may need it, or a replica, which counts apart. The [guide](../../how-to/dba.md) says what each figure means, what it costs to ask,
and what we have not tested: a managed service, for one.

These reports show people's SQL and names. Set up a [sign-in](../../concepts/sign-in.md) before you share the board.

To clean up: `docker rm -f pg-demo`.

*Run on 2026-12-30 with yamlboard 1.13.0, PostgreSQL 17 in Docker and Python 3.13, on Linux. The same reports gave the same findings on
PostgreSQL 16.*
