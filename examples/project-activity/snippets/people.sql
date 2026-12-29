-- SAMPLE DATA: replace with a SELECT on your own table. One row per person expected to log time.
--   name, email, team, weekly_hours (what a full week expects of them), on_leave (1: left out, 0: expected)
select * from (values
  ('Ana',   'ana@example.com',   'Web',  37.5, 0),
  ('Bo',    'bo@example.com',    'Web',  37.5, 0),
  ('Chloe', 'chloe@example.com', 'Data', 37.5, 0),
  ('Dev',   'dev@example.com',   'Data', 37.5, 1),
  ('Eli',   'eli@example.com',   'Data', 37.5, 0),
  ('Noor',  'noor@example.com',  'Web',  37.5, 0)
) t(name, email, team, weekly_hours, on_leave)
