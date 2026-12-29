# Project activity

Four reports and a dashboard for a project leader: missing timesheets, time logged against estimate, progress of the
backlog and schedule. They run at once on made-up data, with dates around today:

    yamlboard run examples/project-activity
    yamlboard alert examples/project-activity --dry-run    # the reminders for missing timesheets; sends nothing

Only *Missing timesheets* names people: the person is the point of that list. The three others add up time per task.

To use your own data, set `default` in `datasources.yml` to your database and replace each file of `snippets/` with a
`SELECT` on your tables; the columns are written at the top of each file. Dates must have no time of day (on Oracle,
`trunc(x)`, not `cast(x as date)`). To join several databases, and for the
rest, see [the how-to](../../docs/how-to/project-activity.md). ServiceNow and Oracle 19c have not been tried for real.
The alerts follow [../timesheets](../timesheets); nothing has been sent to a real mail server.
