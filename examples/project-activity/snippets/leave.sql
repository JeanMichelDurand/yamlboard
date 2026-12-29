-- SAMPLE DATA: replace with a SELECT on your leave or absence records. ONE row per person and day off:
--   email, day (a date, without a time of day: cast(x as date), on Oracle trunc(x)),
--   hours (the hours off that day; NULL: a whole day, weekly_hours / 5: right for five equal days a week. For a
--   part-timer on fewer days, give the hours, or they are reminded by mistake)
-- Sum two half days into one row, and drop lines your records hold twice: the report counts one row a day only.
-- With no leave data, return no row (everybody is then expected on every working day):
--   docs/how-to/project-activity.md shows the SELECT
-- Made up: Chloe took last Wednesday off, Dev has been away for two weeks and is this week, Noor's leave starts today.
select 'chloe@example.com' as email, cast(date_trunc('week', current_date) as date) - 5 as day, cast(null as decimal(5, 2)) as hours
union all
select 'dev@example.com', cast(d as date), null
from range(cast(date_trunc('week', current_date) as date) - 14, cast(date_trunc('week', current_date) as date) + 5,
           interval 1 day) t(d)
union all
select 'noor@example.com', cast(d as date), null
from range(current_date, current_date + 7, interval 1 day) t(d)
