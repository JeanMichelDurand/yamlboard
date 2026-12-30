-- THE MODEL, tickets: one row per ticket still open, or changed in the last 180 days. Columns with * are required, the
-- others may be NULL. Times are timestamps in UTC, start and due are dates.
--   id*, key*, title*, created*, status*, status_group* (To do, In progress or Done), resolved* (NULL while it is open),
--   project, team, type, priority (as in targets.sql), assignee, requester, start, due, first_answered,
--   estimate_hours, spent_hours (its total, used when time_logged has no row for it), parent (the id of another), url
-- One more column, first_answer, may be left out: for a ticket whose first_answered is NULL because the tool does not say when,
--   'Answered' if somebody did, 'Not known' if nobody can tell. The reports then do not call it unanswered.
-- SAMPLE DATA: replace with your tool's.
select cast(id as varchar) as id, key, title, created, status, status_group,
       resolved,
       project, team, type, priority, assignee, requester, start, due, first_answered,
       cast(estimate_hours as double) as estimate_hours, cast(null as double) as spent_hours,
       cast(parent as varchar) as parent, cast(null as varchar) as url
from raw_tickets
