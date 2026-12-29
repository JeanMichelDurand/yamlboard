-- SAMPLE DATA: replace with a SELECT on your tasks or work packages. One row per task:
--   task_id, project, team, task, status, estimate_hours (NULL: none), planned_start, planned_end,
--   start_date, end_date (NULL: not started, or not finished)
-- Dates are made up around this week's Monday.
select t.task_id, t.project, t.team, t.task, t.status, t.estimate_hours,
       cast(w.monday + t.planned_from as date) as planned_start, cast(w.monday + t.planned_to as date) as planned_end,
       cast(w.monday + t.started as date) as start_date, cast(w.monday + t.finished as date) as end_date
from (values
  (1,  'Website',       'Web',  'Website design',    'Done',        100, -56, -40, -56, -38),
  (2,  'Website',       'Web',  'Build the pages',   'Done',        180, -35,  -7, -35, -10),
  (3,  'Website',       'Web',  'Write the content', 'In progress',  60,  -7,  11,  -7, null),
  (9,  'Website',       'Web',  'Accessibility',     'To do',        40,   7,  18, null, null),
  (4,  'Mobile app',    'Web',  'App screens',       'Done',        120, -56, -21, -56, -19),
  (5,  'Mobile app',    'Web',  'Offline sync',      'In progress',  90, -14,  11, -14, null),
  (11, 'Mobile app',    'Web',  'Store release',     'To do',        20,  14,  25, null, null),
  (6,  'Data platform', 'Data', 'Data model',        'Done',        150, -56, -35, -56, -31),
  (7,  'Data platform', 'Data', 'Pipelines',         'In progress', 220, -28,  18, -28, null),
  (10, 'Data platform', 'Data', 'Reporting layer',   'To do',        60,  14,  32, null, null),
  (8,  'Support',       'Data', 'User requests',     'In progress', null, -56, 25, -56, null)
) t(task_id, project, team, task, status, estimate_hours, planned_from, planned_to, started, finished)
cross join (select cast(date_trunc('week', current_date) as date) as monday) w
