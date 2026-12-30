-- SAMPLE DATA: replace with your calendar. One row per day people are expected to log, the days already over:
--   day (a date, without a time of day: cast(x as date), on Oracle trunc(x))
-- Here: the weekdays up to yesterday. Leave your public holidays out.
select cast(d as date) as day
from range(current_date - 400, current_date, interval 1 day) t(d)
where isodow(d) < 6
