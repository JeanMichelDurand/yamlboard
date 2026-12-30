-- THE MODEL, time_logged: Jira gives the time log ticket by ticket, which yamlboard does not ask. The total of each ticket
-- (spent_hours) is used. No row.
select cast(null as varchar) as ticket_id, cast(null as date) as day, cast(null as double) as hours, cast(null as varchar) as person
where false
