-- Your project: the manifest.json of its last run. Change the path. The dependencies between its nodes, tests included.
select unnest(m.value) as parent, m.key as child
from (select unnest(map_entries(parent_map), recursive := false) as m
      from read_json('target/manifest.json', maximum_object_size = 1073741824, columns = {parent_map: 'MAP(VARCHAR, VARCHAR[])'})) e
