-- Your runs: every run_results.json kept in a folder, one file per run. Change the path below, once. It starts where
-- yamlboard was started; /** looks in the folders inside too. Written for the format v6 of dbt 1.8 and later.
-- Runs that build or test nothing (compile, docs generate, list...) are left out, and a file kept twice counts once.
with files as (
  select distinct metadata, args, results, elapsed_time
  from read_json('dbt_history/**/*.json', format = 'auto', maximum_object_size = 268435456, columns = {
    metadata: 'STRUCT(invocation_id VARCHAR, generated_at VARCHAR)',
    args: 'STRUCT(which VARCHAR, target VARCHAR)',
    elapsed_time: 'DOUBLE',
    results: 'STRUCT(unique_id VARCHAR, status VARCHAR, execution_time DOUBLE, failures BIGINT, message VARCHAR, adapter_response JSON)[]'})
)
select f.metadata.invocation_id as run_id,
       cast(cast(f.metadata.generated_at as timestamptz) at time zone 'UTC' as timestamp) as run_at,
       f.elapsed_time as run_seconds, f.args.which as command, coalesce(f.args.target, '(default)') as target,
       r.unique_id as node, split_part(r.unique_id, '.', 1) as kind, split_part(r.unique_id, '.', 3) as name,
       r.status, r.execution_time as seconds, try_cast(r.adapter_response ->> 'rows_affected' as bigint) as rows_affected,
       r.failures, r.message
from files f, unnest(f.results) as u(r)
where f.args.which in ('build', 'run', 'test', 'seed', 'snapshot', 'retry')
