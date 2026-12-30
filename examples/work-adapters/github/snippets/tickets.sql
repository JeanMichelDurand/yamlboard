-- THE MODEL, tickets (docs/how-to/work-pack.md). GitHub has no estimate, no time log and no start date.
-- The first answer is the first comment of a member of the project, other than the author, and not a bot.
select cast(i.number as varchar) as id, '#' || i.number as key, i.title, i.created_at as created,
       case when i.state = 'closed' then 'Closed' when list_contains(i.names, l.in_progress) then l.in_progress else 'Open' end as status,
       case when i.state = 'closed' then 'Done' when list_contains(i.names, l.in_progress) then 'In progress' else 'To do' end as status_group,
       i.closed_at as resolved,
       regexp_extract(i.url, 'github\.com/([^/]+/[^/]+)/', 1) as project, cast(null as varchar) as team,
       [x for x in l.types if list_contains(i.names, x)][1] as type,
       replace([x for x in i.names if starts_with(x, l.priority_prefix)][1], l.priority_prefix, '') as priority,
       i.assignee, i.author as requester, cast(null as date) as start, cast(i.due_on as date) as due,
       (select min(c.created_at) from comments c
        where cast(regexp_extract(c.issue_url, '(\d+)$', 1) as bigint) = i.number and c.author <> i.author
          and c.association in ('OWNER', 'MEMBER', 'COLLABORATOR') and c.kind <> 'Bot') as first_answered,
       cast(null as double) as estimate_hours, cast(null as double) as spent_hours,
       regexp_extract(i.parent, '(\d+)$', 1) as parent, i.url
from ({{ snippet('issues') }}) i cross join ({{ snippet('labels') }}) l
