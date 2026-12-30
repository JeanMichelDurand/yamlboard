-- THE MODEL, tickets (docs/how-to/work-pack.md), from `issues`. What you do not have stays, as NULL:
-- cast(null as date) as due. A time must be in UTC: a column without a zone, in Paris time, is
-- (created_at at time zone 'Europe/Paris') at time zone 'UTC'.
select cast(id as varchar) as id, issue_key as key, title, created_at as created, status, status_group,
       case when status_group = 'Done' then coalesce(closed_at, created_at) end as resolved,
       project, team, kind as type, priority, assignee, requester,
       cast(planned_start as date) as start, cast(due_date as date) as due, first_reply_at as first_answered,
       cast(estimate_hours as double) as estimate_hours, cast(null as double) as spent_hours,
       cast(parent_id as varchar) as parent, cast(null as varchar) as url
from (select *, {{ snippet('status_group', status='status') }} as status_group from issues) i
