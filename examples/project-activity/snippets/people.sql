-- SAMPLE DATA: replace with a SELECT on your own table. One row per person expected to log time.
--   name, email, team, weekly_hours (what a full week expects of them),
--   start_date (first day here, NULL: before any period), end_date (last day, included, NULL: still here)
-- With no such dates, write cast(null as date) for both.
-- Made up around this week's Monday: Farid started last Wednesday, Gita left last Tuesday.
select t.name, t.email, t.team, t.weekly_hours,
       cast(w.monday + t.joins as date) as start_date, cast(w.monday + t.leaves as date) as end_date
from (values
  ('Ana',   'ana@example.com',   'Web',  37.5, null, null),
  ('Bo',    'bo@example.com',    'Web',  37.5, null, null),
  ('Chloe', 'chloe@example.com', 'Data', 37.5, null, null),
  ('Dev',   'dev@example.com',   'Data', 37.5, null, null),
  ('Eli',   'eli@example.com',   'Data', 37.5, null, null),
  ('Farid', 'farid@example.com', 'Data', 37.5,   -5, null),
  ('Gita',  'gita@example.com',  'Web',  37.5, null,   -6),
  ('Noor',  'noor@example.com',  'Web',  37.5, null, null)
) t(name, email, team, weekly_hours, joins, leaves)
cross join (select cast(date_trunc('week', current_date) as date) as monday) w
