-- Database activity: active sessions sampled every 10 seconds, by wait class (or another field).
-- Redash, Oracle data source. Migrated from examples/reports/ash_activity.yml.
-- Sessions not waiting are counted as CPU. Times are UTC (SAMPLE_TIME_UTC, Oracle 12.2 or later).
-- Reads DBA_HIST_ACTIVE_SESS_HISTORY, which needs the Oracle Diagnostics Pack licence.
-- The period is capped at its start day and the next one (the yamlboard rule max_days: 1).
-- No trailing semicolon: the Oracle driver refuses it.
select "sample_time", "series", count(*) as "samples"
from (
  select
    case '{{ grain }}'
      when 'minute' then trunc(h.sample_time_utc, 'MI')
      when 'hour' then trunc(h.sample_time_utc, 'HH24')
      else trunc(h.sample_time_utc, 'DD')
    end as "sample_time",
    case '{{ split_by }}'
      when 'wait_class' then coalesce(h.wait_class, 'CPU')
      when 'event' then coalesce(h.event, 'CPU')
      when 'top_level_sql_id' then h.top_level_sql_id
      when 'sql_id' then h.sql_id
      when 'sql_plan_hash_value' then to_char(h.sql_plan_hash_value)
      when 'machine' then h.machine
      when 'program' then h.program
    end as "series"
  from dba_hist_active_sess_history h
  where h.dbid = (select dbid from v$database)
    and h.sample_time_utc >= to_timestamp('{{ period.start }}', 'YYYY-MM-DD')
    and h.sample_time_utc < least(to_timestamp('{{ period.end }}', 'YYYY-MM-DD'),
                                  to_timestamp('{{ period.start }}', 'YYYY-MM-DD') + interval '1' day)
                            + interval '1' day
    and ('ALL' in ({{ wait_class }}) or coalesce(h.wait_class, 'CPU') in ({{ wait_class }}))
)
group by "sample_time", "series"
order by "sample_time", "series"
