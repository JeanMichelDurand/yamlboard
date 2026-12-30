-- YOUR STATES, by the name that ServiceNow shows, once for the incidents and their history: which are started, which are over. Any
-- other is "To do". These are ServiceNow's own in English; an instance in French shows other names.
case when {{ state }} in ('In Progress', 'On Hold') then 'In progress'
     when {{ state }} in ('Resolved', 'Closed', 'Canceled') then 'Done'
     else 'To do' end
