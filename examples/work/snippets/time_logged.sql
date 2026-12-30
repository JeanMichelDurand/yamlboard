-- THE MODEL, time_logged: one row per entry of the time log, or no row at all.
--   ticket_id*, day* (a date), hours*, person (no report shows it)
-- SAMPLE DATA: replace with your tool's.
select cast(ticket_id as varchar) as ticket_id, day, cast(hours as double) as hours, person from raw_time
