-- Jira gives each status one of three categories, set by its administrators: often there is nothing to write here. If a status is in
-- the wrong one for you, write its name in one of the two lists, in place of ''.
case when {{ status }} in ('') then 'In progress'
     when {{ status }} in ('') then 'Done'
     when {{ category }} = 'done' then 'Done'
     when {{ category }} = 'indeterminate' then 'In progress'
     else 'To do' end
