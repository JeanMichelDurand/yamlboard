-- The tickets as the reports read them: the team of the assignee where the ticket has none, "None" for what is missing,
-- and the time now, in UTC. Not to be edited.
select t.* exclude (project, team, type, priority),
       coalesce(t.project, 'None') as project, coalesce(t.team, p.team, 'None') as team,
       coalesce(t.type, 'None') as type, coalesce(t.priority, 'None') as priority,
       t.status_group <> 'Done' as is_open, cast(now() at time zone 'UTC' as timestamp) as now_utc
from ({{ snippet('tickets') }}) t
left join ({{ snippet('people') }}) p on p.person = t.assignee
