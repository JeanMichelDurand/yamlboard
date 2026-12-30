-- The issues of both lists, each once. A pull request is an issue for GitHub: it is left out here.
select distinct on (number) *, coalesce(json_extract_string(labels, '$[*].name'), []) as names
from (select * from changed_issues union all by name select * from open_issues) i
where pull_request is null
order by number
