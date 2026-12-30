-- The tickets as the reports read them: the team of the assignee where the ticket has none, "None" for what is missing,
-- and the time now, in UTC. `first_answer` is NULL for the tools that do not have this column. Not to be edited.
select t.* exclude (project, team, type, priority),
       coalesce(t.project, 'None') as project, coalesce(t.team, p.team, 'None') as team,
       coalesce(t.type, 'None') as type, coalesce(t.priority, 'None') as priority,
       t.status_group <> 'Done' as is_open, cast(now() at time zone 'UTC' as timestamp) as now_utc
from (select * from ({{ snippet('tickets') }}) x
      union all by name select cast(null as varchar) as first_answer where false) t
left join ({{ snippet('people') }}) p on p.person = t.assignee
