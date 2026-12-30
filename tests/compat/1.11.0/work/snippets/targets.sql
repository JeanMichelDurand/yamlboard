-- YOUR TARGETS, in calendar hours after a ticket is created. One row per priority, as your tool writes it; a priority that
-- is not here has no target. Kept when you change tool.
select * from (values
  ('High',    4,  24),
  ('Medium',  8,  72),
  ('Low',    24, 168)
) t(priority, first_answer_hours, resolution_hours)
