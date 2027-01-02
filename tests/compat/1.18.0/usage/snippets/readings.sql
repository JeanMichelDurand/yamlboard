-- What people opened: the board's rows of runs.sql that belong to a report, these reports left out. Those that are `prepared` were
-- read ahead of everybody: they say how long a query takes, and are no reading.
--   reader_day: one reader on one day, the unit of a reading. A click runs the page again and logs its results again, and the
--   log has no session, so its lines are not openings. Without sign-in the reader is unknown: a day then counts once.
--   reader_number: a number in place of the reader, for counting them
select n.*, cast(n.day as varchar) || ' ' || coalesce(cast(n.reader_number as varchar), 'unknown') as reader_day
from (
  select r.*, cast(r.logged_at as date) as day,
         case when r.reader is not null then dense_rank() over (order by md5(r.reader)) end as reader_number
  from ({{ snippet('runs') }}) r
  where r.written_by = 'Board' and r.report is not null
    and r.report not in ({{ snippet('own_reports') }})
) n
