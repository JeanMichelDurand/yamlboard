-- THE MODEL, time_logged, from `hours`. Without a time log, keep the names and return no row:
-- select null as ticket_id, cast(null as date) as day, cast(null as double) as hours, null as person where false
select cast(issue_id as varchar) as ticket_id, cast(spent_on as date) as day, cast(hours as double) as hours, person
from hours
