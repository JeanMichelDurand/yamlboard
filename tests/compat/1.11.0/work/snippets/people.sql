-- THE MODEL, people: the team of each person, or no row at all. It gives a team to the tickets that have none.
--   person* (as in tickets.assignee, one row each), team
-- SAMPLE DATA: every ticket has its team, so no row.
select cast(null as varchar) as person, cast(null as varchar) as team where false
