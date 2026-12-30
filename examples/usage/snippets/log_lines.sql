-- The log's records: one row per line that starts one (the SQL and the values under it are left out here).
-- Lines that cannot be read (bytes that are not UTF-8, longer than 2 MB) are skipped: a record's first line is never one.
-- In a log written before 1.10, a carriage return typed by a reader could start a line here: read those logs with care.
-- A record found in two files is one: copies of a container's log can overlap.
select cast(replace(p.h.day_time, 'T', ' ') as timestamp) as logged_at, p.h.level as level, p.h.context as context,
       p.h.message as message, min(p.written_by) as written_by, min(p.file) as file
from (
  select regexp_extract(line,
           '^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3})(\+00:00|Z) ([A-Z]+) yamlboard( \[([^\]]*)\])? (.*)$',
           ['day_time', 'zone', 'level', 'brackets', 'context', 'message']) as h,
         filename as file,
         case when regexp_matches(parse_filename(filename), 'export') then 'Export'
              when regexp_matches(parse_filename(filename), 'send') then 'Mailing'
              when regexp_matches(parse_filename(filename), 'dev') then 'Dev app'
              else 'Board' end as written_by
  from read_csv({{ snippet('log_files') }}, columns = {'line': 'VARCHAR'}, header = false, delim = chr(0), quote = '',
                escape = '', auto_detect = false, filename = true, strict_mode = false, ignore_errors = true)
  where line like '2___-__-__T%'
) p
where p.h.day_time <> ''
group by all
