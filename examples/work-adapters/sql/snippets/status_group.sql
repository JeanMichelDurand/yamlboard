-- YOUR STATUSES, once for the tickets and their history: which are started, which are over. Any other is "To do".
case when {{ status }} in ('In progress', 'In review', 'Waiting for customer') then 'In progress'
     when {{ status }} in ('Closed', 'Resolved', 'Rejected') then 'Done'
     else 'To do' end
