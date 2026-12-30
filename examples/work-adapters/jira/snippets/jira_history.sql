-- Each change of status, from the history inside each issue. An issue whose history Jira cut short is left out: a part of it would
-- give a wrong cycle time. The report *Jira: history cut short* lists them.
select issue_id, {{ snippet('jira_time', text="h ->> '$.created'") }} as changed_at, item ->> '$.from' as from_id, item ->> '$.to' as to_id,
       item ->> '$.fromString' as from_name, item ->> '$.toString' as to_name
from (select issue_id, h, unnest(cast(h -> '$.items' as json[])) as item
      from (select id as issue_id, unnest(cast(histories as json[])) as h from issues
            where histories_total <= json_array_length(histories)) a) b
where item ->> '$.field' = 'status'
