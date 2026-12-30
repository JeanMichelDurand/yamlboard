-- THE MODEL, tickets (docs/how-to/work-pack.md). An issue that is done without a resolution, as some workflows leave it, takes the
-- date of its last change of status. Without a history either, its date stays empty, and *Check of the model* says so.
select i.id, i.key, coalesce(i.title, '(no title)') as title, {{ snippet('jira_time', text='i.created') }} as created, i.status, i.status_group,
       case when i.status_group = 'Done' then coalesce({{ snippet('jira_time', text='i.resolved') }}, c.last_change) end as resolved,
       i.project, i.team, i.type, i.priority, i.assignee, i.reporter as requester, i.start, i.due,
       to_timestamp(i.first_response_ms / 1000) at time zone 'UTC' as first_answered,
       i.estimate_seconds / 3600.0 as estimate_hours, i.spent_seconds / 3600.0 as spent_hours, i.parent, cast(null as varchar) as url
from (select *, {{ snippet('status_group', status='status', category='status_category') }} as status_group from issues) i
left join (select issue_id, max(changed_at) as last_change from ({{ snippet('jira_history') }}) h group by issue_id) c on c.issue_id = i.id
