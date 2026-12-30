-- THE MODEL, people: the team of each person, by login. Without it, the reports show the team "None". For instance:
-- select * from (values ('ana-login', 'Web'), ('bo-login', 'Data')) t(person, team)
select cast(null as varchar) as person, cast(null as varchar) as team where false
