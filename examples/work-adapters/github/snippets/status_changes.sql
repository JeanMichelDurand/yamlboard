-- THE MODEL, status_changes: an issue is in progress from the day it gets that label.
select cast(e.number as varchar) as ticket_id, e.created_at as changed_at,
       case e.event when 'reopened' then 'Done' end as from_group,
       case e.event when 'closed' then 'Done' when 'reopened' then 'To do' else 'In progress' end as to_group
from events e cross join ({{ snippet('labels') }}) l
where e.event in ('closed', 'reopened') or (e.event = 'labeled' and e.label = l.in_progress)
