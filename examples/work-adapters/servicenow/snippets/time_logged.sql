-- THE MODEL, time_logged: not read from ServiceNow, where few teams log time on an incident. No row.
select cast(null as varchar) as ticket_id, cast(null as date) as day, cast(null as double) as hours, cast(null as varchar) as person
where false
