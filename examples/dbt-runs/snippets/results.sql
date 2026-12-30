-- SAMPLE DATA. For your own runs, copy ../from_dbt/results.sql over this file. One row per run and node:
--   run_id, run_at (UTC, when the run ended), run_seconds, command, target, node (dbt's unique_id), kind (model, test, seed,
--   snapshot), name, status (dbt's own), seconds, rows_affected, failures, message
-- Made up: a build every morning for 30 days, up to yesterday. `orders` slows down day after day. In the last run `customers` took
-- three times its usual, `customer_lifetime` broke, so `marketing_audience` was skipped, and a test on `orders` failed for the
-- third time in a row.
with runs as (
  select 29 - i as days_ago, cast(current_date - 1 - cast(29 - i as integer) as timestamp) + interval '5 hours 30 minutes' as run_at,
         'run-' || lpad(cast(i as varchar), 2, '0') as run_id
  from range(0, 30) t(i)
),
nodes as (
  select * from (values
    (1, 'seed',     'countries',                       2.0,  0.0,  249),
    (2, 'model',    'stg_customers',                   4.0,  0.0,  null),
    (3, 'model',    'stg_orders',                      5.0,  0.0,  null),
    (4, 'model',    'stg_payments',                    5.0,  0.0,  null),
    (5, 'snapshot', 'customers_history',              21.0,  0.0,  310),
    (6, 'model',    'orders',                         60.0,  4.0,  41000),
    (7, 'model',    'customers',                      35.0,  0.0,  5200),
    (8, 'model',    'customer_lifetime',              80.0,  0.0,  5200),
    (9, 'model',    'marketing_audience',             18.0,  0.0,  1900),
    (10, 'test',    'unique_orders_order_id',          3.0,  0.0,  null),
    (11, 'test',    'relationships_orders_customer_id', 6.0, 0.0,  null),
    (12, 'test',    'not_null_customers_email',        2.0,  0.0,  null)
  ) t(n, kind, name, base_seconds, more_a_day, rows_a_run)
),
results as (
  select r.run_id, r.run_at, r.days_ago, 'build' as command, 'prod' as target, n.kind || '.shop.' || n.name as node, n.kind, n.name,
         case when n.name = 'customer_lifetime' and r.days_ago = 0 then 'error'
              when n.name = 'marketing_audience' and r.days_ago = 0 then 'skipped'
              when n.name = 'relationships_orders_customer_id' and r.days_ago < 3 then 'fail'
              when n.name = 'not_null_customers_email' then 'warn'
              when n.kind = 'test' then 'pass' else 'success' end as status,
         round(cast((n.base_seconds + n.more_a_day * (29 - r.days_ago) + case when n.name = 'customers' and r.days_ago = 0 then 70 else 0 end) * (0.9 + ((r.days_ago * 7 + n.n * 3) % 5) * 0.05) as double), 1)
           as seconds,
         n.rows_a_run as rows_affected
  from runs r cross join nodes n
)
select run_id, run_at, sum(case when status = 'skipped' then 0 else seconds end) over (partition by run_id) / 2 as run_seconds,
       command, target, node, kind, name, status,
       case when status = 'skipped' then 0 else seconds end as seconds,
       case when status in ('error', 'skipped') then null else rows_affected end as rows_affected,
       case status when 'fail' then 14 - days_ago * 4 when 'warn' then 7 when 'pass' then 0 end as failures,
       case status when 'error' then 'Database Error in model customer_lifetime: column "refund_total" does not exist'
                   when 'fail' then 'Got ' || (14 - days_ago * 4) || ' results, configured to fail if != 0'
                   when 'warn' then 'Got 7 results, configured to warn if != 0' end as message
from results
