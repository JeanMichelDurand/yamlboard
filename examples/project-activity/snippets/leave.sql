-- SAMPLE DATA: replace with a SELECT on your leave or absence records. One row per person and day off:
--   email, day (a date, without a time of day: cast(x as date), on Oracle trunc(x))
-- With no leave data, return no row (everybody is then expected on every working day):
--   docs/how-to/project-activity.md shows the SELECT
-- Made up: Chloe took last Wednesday off, Dev has been away for two weeks and is this week, Noor's leave starts today.
select 'chloe@example.com' as email, cast(date_trunc('week', current_date) as date) - 5 as day
union all
select 'dev@example.com', cast(d as date)
from range(cast(date_trunc('week', current_date) as date) - 14, cast(date_trunc('week', current_date) as date) + 5,
           interval 1 day) t(d)
union all
select 'noor@example.com', cast(d as date)
from range(current_date, current_date + 7, interval 1 day) t(d)
