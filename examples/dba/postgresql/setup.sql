-- The account of the DBA pack, with the least it needs. Run it as a superuser, once in EACH database you follow:
--   psql -d mydb -v ON_ERROR_STOP=1 -f setup.sql
-- then give the account its password with \password yamlboard_dba (nothing secret is written here).
-- PostgreSQL 14 or later.

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'yamlboard_dba') then
    create role yamlboard_dba login connection limit 10;
  end if;
end $$;

-- Reads the statistics views in full: other people's sessions and SQL text, sizes, replication. No table's rows.
grant pg_monitor to yamlboard_dba;

-- A guard, not a right: read-only transactions, no query over 30 seconds, no wait on a lock over 2 seconds.
alter role yamlboard_dba set default_transaction_read_only = on;
alter role yamlboard_dba set statement_timeout = '30s';
alter role yamlboard_dba set lock_timeout = '2s';

do $$
begin
  execute format('grant connect on database %I to yamlboard_dba', current_database());
end $$;

-- "Heaviest statements" reads pg_stat_statements. The server must load it first, which takes a restart:
--   shared_preload_libraries = 'pg_stat_statements'
create extension if not exists pg_stat_statements;

-- "Estimated bloat" needs the average width of each table's rows. PostgreSQL shows it (pg_stats) only to an account
-- that may read the table. This view gives the widths and nothing else: no value of any column. Its owner must be able to
-- read pg_statistic, as a superuser can. A managed service may not allow it: the script then says so and goes on, and only
-- "Estimated bloat" does not work.
do $$
begin
  if not has_table_privilege('pg_catalog.pg_statistic', 'select') then
    raise notice 'yamlboard_dba.row_widths not created: % may not read pg_statistic. "Estimated bloat" will not work.', current_user;
    return;
  end if;
  create schema if not exists yamlboard_dba;
  create or replace view yamlboard_dba.row_widths as
  select s.starelid as table_oid,
         sum((1 - s.stanullfrac) * s.stawidth) as row_width,
         max(s.stanullfrac) as max_null_fraction,
         count(*) as analyzed_columns
  from pg_catalog.pg_statistic s
  join pg_catalog.pg_attribute a on a.attrelid = s.starelid and a.attnum = s.staattnum and not a.attisdropped
  where not s.stainherit
  group by s.starelid;
  grant usage on schema yamlboard_dba to yamlboard_dba;
  grant select on yamlboard_dba.row_widths to yamlboard_dba;
end $$;
