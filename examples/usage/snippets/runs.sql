-- One row per query the log holds, and one per result the cache served: logged_at, run_id, report, view, dashboard, reader (their
-- email, else their id; NULL without sign-in), outcome (ok, failed, cancelled, dropped, unfinished, cached), rows, seconds,
-- written_by (Board, Export, Mailing, Dev app), prepared (the board read it ahead of its readers: nobody opened it). The reader is
-- for counting: no report shows it but usage_readers.
select logged_at, run_id, nullif(url_decode(regexp_extract(' ' || context || ' ', ' report=([^ ]*) ', 1)), '') as report,
       nullif(url_decode(regexp_extract(' ' || context || ' ', ' view=([^ ]*) ', 1)), '') as view,
       -- a dashboard readers keep in the board's storage has an id: its name is a reader's own words
       case when context like '%dashboard\_id=%' escape '\' then 'A dashboard of the storage'
            else nullif(url_decode(regexp_extract(' ' || context || ' ', ' dashboard=([^ ]*) ', 1)), '') end as dashboard,
       coalesce(nullif(url_decode(regexp_extract(' ' || context || ' ', ' email=([^ ]*) ', 1)), ''),
                nullif(url_decode(regexp_extract(' ' || context || ' ', ' sub=([^ ]*) ', 1)), '')) as reader,
       outcome, rows, seconds, written_by, context like '% prepared=yes%' or context like 'prepared=yes%' as prepared
from (
  select min(logged_at) as logged_at, run_id, coalesce(max(context), '') as context, min(written_by) as written_by,
         case when bool_or(rest like ' failed after %') then 'failed' when bool_or(regexp_matches(rest, '^: \d+ rows in ')) then 'ok'
              when bool_or(rest like ' cancelled after %') then 'cancelled' when bool_or(rest like ' dropped%') then 'dropped' else 'unfinished' end as outcome,
         max(try_cast(nullif(regexp_extract(rest, '^: (\d+) rows in ', 1), '') as bigint)) as rows,
         max(try_cast(nullif(regexp_extract(rest, '^(: \d+ rows in| failed after| cancelled after) ([\d.]+) s', 2), '') as double)) as seconds
  from (select *, substr(message, 5, 36) as run_id, substr(message, 41) as rest from ({{ snippet('log_lines') }}) l
        where regexp_matches(message, '^run [0-9a-f-]{36}') and not regexp_matches(message, '^run [0-9a-f-]{36} served from the cache$'))
  group by run_id
  union all
  select logged_at, substr(message, 5, 36), coalesce(context, ''), written_by, 'cached', null, null
  from ({{ snippet('log_lines') }}) l
  where regexp_matches(message, '^run [0-9a-f-]{36} served from the cache$')
) r
