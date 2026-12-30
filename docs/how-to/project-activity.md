---
title: "Project activity report pack"
description: "Four ready-made yamlboard reports and a dashboard for a project leader: missing timesheets, time logged against estimate, progress of the backlog and schedule, on your own database or joined across several."
---

# Project activity report pack

[`examples/project-activity`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/project-activity) holds
four reports and a dashboard. They run at once on made-up data, with dates around today:

```bash
yamlboard run examples/project-activity
```

| Report | What it shows | Names people |
|---|---|---|
| Missing timesheets | Hours expected, logged and missing for each person, in the period | Yes: the person is the point |
| Time logged against estimate | Hours logged to date against the estimate, by project, team and task | No |
| Progress of the backlog | Items by project and status, and when they were opened and closed | No |
| Schedule | Each task on a [Gantt chart](../concepts/views.md#gantt-charts): planned against done | No |

The dashboard *Project activity* shows them together, filtered by team or project. A report shows a person only where
its author selects one: the three others add up the time per task before anything reaches the board. A reader who may
not see names needs more than that: give the timesheets report its own [`rights`](../concepts/sign-in.md).

For reports on tickets, projects and support, whatever the tool, see the [project and support pack](work-pack.md).

## Point it at your database

The made-up data is in the files of `snippets/`, one per table. Each report reads them with
[`{{ snippet('name') }}`](snippets.md), so replacing a file changes every report that uses it. The reports' own SQL
stays as it is.

| File | One row per | Columns |
|---|---|---|
| `people.sql` | person expected to log time | `name`, `email`, `team`, `weekly_hours`, `start_date`, `end_date` (the last day; NULL: still here) |
| `leave.sql` | person and day off, **one row only** | `email`, `day` (a date), `hours` (off that day; NULL: a whole day) |
| `working_days.sql` | day already over that people are expected to log | `day` (a date; leave out holidays and today) |
| `time_log.sql` | entry of the time log | `email`, `task_id`, `day` (a date), `hours` |
| `tasks.sql` | task or work package | `task_id`, `project`, `team`, `task`, `status`, `estimate_hours` (NULL: none), `planned_start`, `planned_end`, `start_date`, `end_date` |
| `backlog_items.sql` | ticket, story or incident | `item`, `project`, `team`, `status`, `opened_on`, `closed_on` |

1. In `datasources.yml`, give `default` your database, with the password in the environment:

   ```text
   default: "postgresql+psycopg://reporting:${REPORTING_PASSWORD}@db.internal/projects"
   ```

2. Replace each file of `snippets/` with one `SELECT` that returns those columns, without `ORDER BY` or `;`. For
   instance, `time_log.sql`:

   ```sql
   select u.email, e.task_id, cast(e.spent_on as date) as day, e.duration_hours as hours
   from time_entry e
   join app_user u on u.id = e.user_id
   ```

   Every date (`day`, `start_date`, `end_date`) must be without a time of day: with one, the last day of a period is
   lost, and people are reminded of hours they did log. `cast(x as date)` removes it in most databases, **but not in
   Oracle**, whose `DATE` holds a time: write `trunc(e.spent_on) as day` there. On SQLite, write `date(e.spent_on)`.
3. Map your statuses to `To do`, `In progress` and `Done` with a `case`, or change the colours and the
   `accepted_values` test of the reports.
4. Run `yamlboard check` and `yamlboard test`, then compare a few totals with the tool the data comes from:

   ```bash
   yamlboard check examples/project-activity -p start=2026-03-02 -p end=2026-03-08
   yamlboard test examples/project-activity -p start=2026-03-02 -p end=2026-03-08
   ```

A person is expected `weekly_hours / 5` for each working day of the period from their `start_date` to their
`end_date`, less the `hours` that `leave.sql` gives for those days, and never less than 0. Leave on a weekend, a holiday
or outside their dates counts for nothing, and leave that starts today changes nothing to last week. Addresses are
compared without case.

- **Empty `hours` (NULL) is a whole day of `weekly_hours / 5`.** Give the hours for a half day (3.75), and for a
  part-timer whose days are longer than that: on 24 hours over three days of 8, one day off with `hours` 8 leaves 16
  expected, and the three days leave 0. With NULL, each would take off 4.8 only, and they would be reminded of hours
  they do not owe. The report does not know which days a part-timer works.
  Hours are taken as you give them: more on a day than was owed on it also lowers the other days of the period.
- **One row per person and day.** Sum two half days into one, and remove the lines your records hold twice, for
  instance:

  ```sql
  select email, day, sum(hours) as hours
  from (select distinct request_id, email, cast(day_off as date) as day, hours from absence) a
  group by email, day
  ```

  (on Oracle, `trunc(day_off)`). Given several rows for a day, the report counts the largest one only, and
  `yamlboard test` fails on *leave has one row per person and day*. A whole day is one row, with NULL or its hours.
- **A contract that changes in the middle of a week cannot be expressed**: `people.sql` has one row and one
  `weekly_hours` per person. The week of the change is expected at the hours your `SELECT` returns, so its reminder may
  be wrong.

If you have no leave data, `leave.sql` returns no row:

```sql
select email, end_date as day, cast(null as decimal(5, 2)) as hours from ({{ snippet('people') }}) p where 1 = 0
```

Everybody is then expected on every working day, so **a person on holiday gets a reminder** and appears as missing.
With no start and end dates either, write `cast(null as date) as start_date` and `cast(null as date) as end_date` in
`people.sql`: someone who joined mid-week is then expected the whole week, and take out of the list whoever has left.

A task key can be text, such as `WEB-1`: change the type of the field `task_id` in `time_vs_estimate.yml` to
`string`.

Time logged on a task that `tasks.sql` does not return is shown as *Unknown*, so that the totals still add up.

The reports are tested on DuckDB, where the made-up data lives, and on a SQLite file of the same data. All four were
also run, with their snippets replaced, on Oracle Free 23 and on MySQL 8.4, with the same rows as on DuckDB. Oracle 19c
and every other database are untried. Their SQL is plain, but check it on yours; on SQL Server, write `round(x, 0)` in
*Time logged against estimate*. The made-up data itself is DuckDB's SQL.

## Alerts for missing timesheets

The report has two alerts, as [`examples/timesheets`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/timesheets)
does: an email to each person with more than 2.5 hours missing last week, and the list to the project leader. Put your
mail server and addresses in `channels.yml`, then try it: nothing is sent with `--dry-run`.

```bash
yamlboard alert examples/project-activity --dry-run
```

Run it on a schedule: see [Alerts](alerts.md), also for reminders and for the rules on monitoring people at work.
Nothing from this pack has been sent to a real mail server.

## Join several databases

When the data is in several places, give a report [`sources`](join-datasources.md): each query runs in its own
database, and the report's `sql` joins their rows in DuckDB. Here the time log is in MySQL, the tasks and their
estimates in Oracle, and the tickets in ServiceNow.

!!! warning
    **ServiceNow and Oracle 19c have not been tried for real.** The test of this page runs the report on stand-ins.
    Joined sources were tried on real MariaDB and Oracle 23 servers, not on this report. See
    [ServiceNow](servicenow.md) before you connect it.

`datasources.yml` (install `yamlboard[mariadb,oracle]`):

```yaml
timelog: "mysql+pymysql://reporting:${TIMELOG_PASSWORD}@timelog.internal/timelog"
business: "oracle+oracledb://reporting:${BUSINESS_PASSWORD}@erp.internal/?service_name=ERP"
servicenow:
  api: https://example.service-now.com
  auth:
    type: oauth2
    token_url: https://example.service-now.com/oauth_token.do
    client_id: ${SERVICENOW_CLIENT_ID}
    client_secret: ${SERVICENOW_CLIENT_SECRET}
```

The report, by team, since ServiceNow knows the team (the assignment group) of a ticket. A team's name must be the
same in Oracle and in ServiceNow.

```yaml
id: team_activity
title: Time against estimate and open tickets
description: By team, hours logged to date against the estimate, and the tickets still open
sources:
  logged:
    datasource: timelog
    sql: select task_id, sum(hours) as hours from time_entry group by task_id
  tasks:
    datasource: business
    sql: select task_id, team, estimate_hours from work_package
  tickets:
    datasource: servicenow
    request:
      path: /api/now/table/incident
      query:
        sysparm_query: "active=true^ORDERBYsys_id"
        sysparm_fields: number,assignment_group.name
        sysparm_display_value: "false"
        sysparm_exclude_reference_link: "true"
      records: result
      error: error
      fields:
        number: number
        team: assignment_group.name
      paging:
        type: offset
        offset: sysparm_offset
        limit: sysparm_limit
        size: 1000
        total_header: X-Total-Count
        hidden_rows: true
sql: |
  with hours as (
    select coalesce(t.team, 'Unknown') as team,
           sum(t.estimate_hours) as estimate_hours,
           sum(case when t.estimate_hours is not null then coalesce(l.hours, 0) else 0 end) as logged_estimated,
           sum(case when t.estimate_hours is null then coalesce(l.hours, 0) else 0 end) as logged_unestimated
    from tasks t
    full join logged l on l.task_id = t.task_id
    group by 1
  ),
  still_open as (
    select coalesce(nullif(team, ''), 'Unknown') as team, count(*) as open_tickets from tickets group by 1
  )
  select team, estimate_hours, coalesce(logged_estimated, 0) as logged_estimated,
         coalesce(logged_unestimated, 0) as logged_unestimated, coalesce(open_tickets, 0) as open_tickets
  from hours
  full join still_open using (team)
result_columns:
  - {name: team, label: Team, filterable: true, groupable: true}
  - {name: estimate_hours, label: Estimate (h), type: number, measures: [sum]}
  - {name: logged_estimated, label: Logged (h), type: number, measures: [sum]}
  - {name: logged_unestimated, label: No estimate (h), type: number, measures: [sum]}
  - {name: open_tickets, label: Open tickets, type: integer, measures: [sum]}
view:
  chart: bar
  rows: [team]
  measures:
    - {field: estimate_hours, aggregation: sum}
    - {field: logged_estimated, aggregation: sum}
```

Put it in a folder of its own with that `datasources.yml`, and change the table and column names to yours. The other
reports of the pack turn into joined reports the same way: each file of `snippets/` becomes a source's `sql` or
`request`. A join inside the report's `sql` is DuckDB's, whatever the sources are.
