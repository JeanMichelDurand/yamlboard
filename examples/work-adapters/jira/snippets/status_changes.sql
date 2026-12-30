-- THE MODEL, status_changes: the group of a status is that of today. A status deleted since is not known: its change is left out.
select * from (
  select h.issue_id as ticket_id, h.changed_at,
         {{ snippet('status_group', status='h.from_name', category='f.category') }} as from_group,
         {{ snippet('status_group', status='h.to_name', category='t.category') }} as to_group
  from ({{ snippet('jira_history') }}) h
  join statuses f on f.id = h.from_id
  join statuses t on t.id = h.to_id
) c where from_group <> to_group
