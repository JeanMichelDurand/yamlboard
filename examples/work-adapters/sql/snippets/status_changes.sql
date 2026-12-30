-- THE MODEL, status_changes, from `history`. Without a history, keep the names and return no row:
-- select null as ticket_id, cast(null as timestamp) as changed_at, null as from_group, null as to_group where false
select * from (
  select cast(issue_id as varchar) as ticket_id, changed_at,
         case when old_status is not null then {{ snippet('status_group', status='old_status') }} end as from_group,
         {{ snippet('status_group', status='new_status') }} as to_group
  from history
) c where from_group is distinct from to_group   -- from one status to another of the same group: no change
