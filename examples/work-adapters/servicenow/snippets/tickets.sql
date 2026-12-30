-- THE MODEL, tickets (docs/how-to/work-pack.md). `Support` is the project that the dashboard of that name opens on.
-- Without SLAs on the first answer, first_answered stays empty, and the reports say so.
select sys_id as id, number as key, coalesce(nullif(title, ''), '(no title)') as title, opened_at as created, state_name as status, status_group,
       case when status_group = 'Done' then coalesce(resolved_at, closed_at) end as resolved,
       'Support' as project, nullif(team, '') as team, nullif(category, '') as type, nullif(priority, '') as priority,
       nullif(assignee, '') as assignee, nullif(requester, '') as requester, cast(null as date) as start,
       cast(due_date as date) as due,
       (select min(a.answered_at) from answers a where a.incident = i.sys_id) as first_answered,
       cast(null as double) as estimate_hours, cast(null as double) as spent_hours, nullif(parent, '') as parent,
       cast(null as varchar) as url
from (select *, {{ snippet('status_group', state='state_name') }} as status_group from incidents) i
