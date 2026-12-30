-- The class of each failure's error, by run id: never the error's text, which can quote a value or the SQL. The class can be on a
-- line under the record's first one, after the SQL. Its last word starts with a capital, which most names in SQL do not.
select run_id, coalesce(min_by(error_class, line_number), 'Not said: look the run up in the log') as error_class
from (
  select run_id, line_number,
         case when failure <> '' then coalesce(
                nullif(regexp_extract(failure, '^\(([A-Za-z_]\w*(\.\w+)*\.[A-Z]\w*)\) ', 1), ''),
                nullif(regexp_extract(failure, '^Execution failed on sql ''.*?'': \(([A-Za-z_]\w*(\.\w+)*\.[A-Z]\w*)\) ', 1), ''),
                nullif(regexp_extract(failure, '^(\w+ error( \w+)*)\. Its text is left out', 1), ''),
                nullif(regexp_extract(failure, '^([A-Z][a-z]+( [A-Z][a-z]+)? Error): ', 1), ''),
                'The API ' || nullif(regexp_extract(failure, ' (answered \d{3})\b', 1), ''),
                case when regexp_matches(failure, '^stopped after \d+ s, the longest') then 'Stopped at the time limit' end)
              when opening like 'Execution failed on sql ''%' then nullif(regexp_extract(line, '^.*?'': \(([A-Za-z_]\w*(\.\w+)*\.[A-Z]\w*)\) ', 1), '')
         end as error_class
  from (
    select line, line_number, regexp_extract(line, ' yamlboard( \[[^\]]*\])? run [0-9a-f-]{36} failed after [\d.]+ s: (.*)$', 2) as failure,
           -- the run of the last record that starts at or above this line; '' for a record that is no failure
           last_value(case when head then regexp_extract(line, '^\S+ WARNING yamlboard( \[[^\]]*\])? run ([0-9a-f-]{36}) failed after ', 2) end
                      ignore nulls) over w as run_id,
           last_value(case when head then regexp_extract(line, ' failed after [\d.]+ s: (.*)$', 1) end ignore nulls) over w as opening
    from (
      select line, filename, row_number() over () as line_number, regexp_matches(line, '^\d{4}-\d\d-\d\dT[\d:.]+(\+00:00|Z) [A-Z]+ yamlboard ') as head
      from read_csv({{ snippet('log_files') }}, columns = {'line': 'VARCHAR'}, header = false, delim = chr(0), quote = '',
                    escape = '', auto_detect = false, filename = true, strict_mode = false, ignore_errors = true)
    ) x
    where head or line like '%'': (%'
    window w as (partition by filename order by line_number)
  ) y
  where run_id <> ''
) z
group by run_id
