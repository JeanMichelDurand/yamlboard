-- The last result of each node, on each target, and how long it has been in that state. Same columns as `results`, and:
--   state (OK, Warning, Failed, Skipped), since (the first of the runs in a row in that state), runs_in_a_row,
--   last_ok_at (NULL: never in the runs kept)
with states as (
  select r.*, case when status in ('success', 'pass', 'no-op') then 'OK' when status = 'warn' then 'Warning'
                   when status = 'skipped' then 'Skipped' else 'Failed' end as state,
         row_number() over (partition by node, target order by run_at desc, run_id desc) as nth
  from ({{ snippet('results') }}) r
),
marked as (
  select s.*, sum(case when s.state = l.state then 0 else 1 end) over (partition by s.node, s.target order by s.nth) as changes
  from states s join states l on l.node = s.node and l.target = s.target and l.nth = 1
)
select m.* exclude (nth, changes), h.since, h.runs_in_a_row, h.last_ok_at
from marked m
join (select node, target, min(run_at) filter (where changes = 0) as since, count(*) filter (where changes = 0) as runs_in_a_row,
             max(run_at) filter (where state = 'OK') as last_ok_at
      from marked group by node, target) h on h.node = m.node and h.target = m.target
where m.nth = 1
