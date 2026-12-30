-- The incidents opened before the 180 days of `states`, whose first state read starts after they were opened, or that have none: earlier
-- states ended before those days. ServiceNow starts them at midnight in a time zone that is not known here, up to 14 hours from UTC: hence 179,
-- one day more of openings. A minute is allowed between the opening and the first state. No row where the metric is not recorded.
select i.sys_id, i.number, i.state_name, i.opened_at, s.first_state
from incidents i left join (select incident, min(started_at) as first_state from states group by incident) s on s.incident = i.sys_id
where i.opened_at < cast(cast(now() at time zone 'UTC' as date) - 179 as timestamp)
  and coalesce(s.first_state > i.opened_at + to_minutes(1), true)
  and exists (select 1 from states)
