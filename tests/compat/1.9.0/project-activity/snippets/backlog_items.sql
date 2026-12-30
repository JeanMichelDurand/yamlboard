-- SAMPLE DATA: replace with a SELECT on your tracker's table. One row per ticket, story or incident:
--   item, project, team, status (To do, In progress or Done), opened_on, closed_on (NULL: still open)
-- 60 items opened over the last twelve weeks.
select 'BL-' || (101 + i) as item, project, team,
       case when closed_on is not null then 'Done' when i % 3 = 0 then 'In progress' else 'To do' end as status,
       opened_on, closed_on
from (
  select i,
         case i % 10 when 0 then 'Website' when 1 then 'Website' when 2 then 'Website' when 3 then 'Mobile app'
                     when 4 then 'Mobile app' when 5 then 'Data platform' when 6 then 'Data platform'
                     when 7 then 'Data platform' else 'Support' end as project,
         case when i % 10 in (5, 6, 7, 8, 9) then 'Data' else 'Web' end as team,
         cast(current_date - 84 + cast(i * 7 / 5 as integer) as date) as opened_on,
         -- closed some days after it was opened, if that day is over and the item is not a stubborn one
         case when i % 8 <> 0 and current_date - 84 + cast(i * 7 / 5 as integer) + cast(4 + (i * 7) % 23 as integer) < current_date
              then cast(current_date - 84 + cast(i * 7 / 5 as integer) + cast(4 + (i * 7) % 23 as integer) as date) end as closed_on
  from range(0, 60) t(i)
) items
