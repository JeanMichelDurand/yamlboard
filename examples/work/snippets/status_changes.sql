-- THE MODEL, status_changes: one row per change of status group of these tickets, or no row at all. Without them, cycle
-- time and reopened tickets are not known.
--   ticket_id*, changed_at* (a timestamp in UTC), from_group (NULL: not known), to_group* (To do, In progress or Done)
-- SAMPLE DATA: replace with your tool's.
select cast(id as varchar) as ticket_id, started as changed_at, 'To do' as from_group, 'In progress' as to_group
from raw_tickets where started is not null
union all
select cast(id as varchar), resolved, 'In progress', 'Done' from raw_tickets where resolved is not null
union all   -- reopened six hours after it was done a first time
select cast(id as varchar), reopened - to_hours(6), 'In progress', 'Done' from raw_tickets where reopened is not null
union all
select cast(id as varchar), reopened, 'Done', 'In progress' from raw_tickets where reopened is not null
