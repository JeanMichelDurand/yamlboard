-- THE MODEL, status_changes: a state that starts is a change from the one before it. An incident whose first states were not read is
-- left out: a part of them would give a wrong cycle time. The report *ServiceNow: history cut short* lists them.
select * from (
  select ticket_id, changed_at, lag(to_group) over (partition by ticket_id order by changed_at, sys_id) as from_group, to_group
  from (select sys_id, incident as ticket_id, started_at as changed_at,
               {{ snippet('status_group', state='state_name') }} as to_group from states
        where incident not in (select sys_id from ({{ snippet('cut_short') }}) x)) s
) c where from_group is distinct from to_group
