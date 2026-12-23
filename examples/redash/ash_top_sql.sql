-- Top SQL over the same period and wait classes as ash_activity.sql, with the start of its text.
-- Redash, Oracle data source. Holds the yamlboard report's detail columns (sql_id, plan, SQL text).
-- Reads DBA_HIST_ACTIVE_SESS_HISTORY and DBA_HIST_SQLTEXT (Oracle Diagnostics Pack licence).
-- No trailing semicolon: the Oracle driver refuses it.
select a.sql_id as "sql_id",
  a.top_level_sql_id as "top_level_sql_id",
  to_char(a.sql_plan_hash_value) as "sql_plan_hash_value",
  a.samples as "samples",
  round(100 * ratio_to_report(a.samples) over (), 1) as "pct",
  dbms_lob.substr(t.sql_text, 400, 1) as "sql_text"
from (
  select h.dbid, h.sql_id, h.top_level_sql_id, h.sql_plan_hash_value, count(*) as samples
  from dba_hist_active_sess_history h
  where h.dbid = (select dbid from v$database)
    and h.sql_id is not null
    and h.sample_time_utc >= to_timestamp('{{ period.start }}', 'YYYY-MM-DD')
    and h.sample_time_utc < least(to_timestamp('{{ period.end }}', 'YYYY-MM-DD'),
                                  to_timestamp('{{ period.start }}', 'YYYY-MM-DD') + interval '1' day)
                            + interval '1' day
    and ('ALL' in ({{ wait_class }}) or coalesce(h.wait_class, 'CPU') in ({{ wait_class }}))
  group by h.dbid, h.sql_id, h.top_level_sql_id, h.sql_plan_hash_value
) a
left join dba_hist_sqltext t on t.dbid = a.dbid and t.sql_id = a.sql_id
order by a.samples desc
fetch first 50 rows only
