-- SAMPLE DATA: replace with a SELECT on your time log. One row per entry:
--   email, task_id, day (a date, without a time of day: cast(x as date), on Oracle trunc(x)), hours
-- Made up around today: eight full weeks, and this week's days that are over. Noor logs nothing, Bo logs Monday to
-- Wednesday, Eli skips Fridays and logged 4 hours on a Saturday, Chloe was off last Wednesday. Ana's first task is
-- written with capitals: addresses are compared without case.
select p.email, p.task_id, cast(w.monday + cast(i.weekday - 7 * k.weeks_ago as integer) as date) as day, p.hours
from (values
  -- email, task, first week (weeks ago), last week, days a week from Monday, hours a day
  ('Ana@Example.com',    1, 8, 6, 5, 7.5),
  ('ana@example.com',    2, 5, 2, 5, 7.5),
  ('Ana@Example.com',    3, 1, 0, 5, 7.5),
  ('bo@example.com',     4, 8, 3, 3, 7.5),
  ('bo@example.com',     5, 2, 0, 3, 7.5),
  ('chloe@example.com',  6, 8, 5, 5, 7.5),
  ('chloe@example.com',  7, 4, 0, 5, 7.5),
  ('eli@example.com',    8, 8, 0, 4, 7.5)
) p(email, task_id, first_week, last_week, days, hours)
cross join (select cast(date_trunc('week', current_date) as date) as monday) w
cross join range(0, 9) k(weeks_ago)
cross join range(0, 5) i(weekday)
where k.weeks_ago between p.last_week and p.first_week and i.weekday < p.days
  and cast(w.monday + cast(i.weekday - 7 * k.weeks_ago as integer) as date) < current_date
  and not (p.email = 'chloe@example.com' and k.weeks_ago = 1 and i.weekday = 2)
union all
select 'eli@example.com', 8, cast(date_trunc('week', current_date) as date) - 2, 4.0
