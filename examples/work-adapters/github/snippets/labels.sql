-- YOUR LABELS, in one place. GitHub has no priority nor "in progress": labels say them. One row; NULL where you have none.
-- `type` is the first label of the list that an issue has.
select 'in progress' as in_progress, 'priority: ' as priority_prefix, ['bug', 'enhancement', 'documentation', 'question'] as types
