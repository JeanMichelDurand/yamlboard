---
title: "Connect the project and support pack to an unknown schema"
description: "Which questions to ask of a tracker's database you do not know, and how to turn it into the four tables of yamlboard's project and support pack step by step, checking each step."
---

# My tool is not in the list

The [project and support pack](work-pack.md) reads [four tables](work-pack.md#the-model), and no two trackers store their
tickets alike. This page is for the person who has a database, or an API, and no documentation. You change files of
`snippets/` only, one step at a time, and a report, *Check of the model*, says after each step what is wrong.

Allow for the first three steps before you show anything: with them, the reports on progress, volume, age and created
against resolved are right. The other steps each fill some more.

## Before you start

Copy the pack, then the adapter `sql`, and for Oracle or MySQL the queries in their SQL:

```bash
cp -r examples/work my-reports
cp -r examples/work-adapters/sql/. my-reports
cp -r examples/work-adapters/sql-oracle/. my-reports     # or sql-mysql: MySQL and MariaDB
```

Set your address in `datasources.yml`, with an account that only reads. Then, after each step:

```bash
yamlboard check my-reports     # does everything run?
yamlboard test my-reports      # is something wrong in the model?
yamlboard run my-reports       # open "Check of the model": what is Wrong, what to look at
```

## Find the tables

Look for the columns, not for the tables' names. In PostgreSQL, MySQL and MariaDB:

```sql
select table_schema, table_name, column_name, data_type
from information_schema.columns
where lower(column_name) like '%status%' or lower(column_name) like '%priorit%' or lower(column_name) like '%assign%'
order by table_schema, table_name
```

In Oracle, `all_tab_columns` with `owner`, `table_name`, `column_name`, `data_type`. Then open one ticket you know in the tool, and
look for it: search its number, then its title. The table that holds it once is the tickets' table. Note every value of that
row, and compare it with the tool's screen: this answers most of the questions below.

## The questions

| Question | How to find out | What you write |
|---|---|---|
| **What is one row?** A ticket, or one version of it? | Count the rows, and the distinct numbers | A version: keep the last, `where is_current = 1`, or the greatest version |
| **Which rows are no tickets?** Deleted, archived, templates, test projects | Look for `deleted`, `archived`, `is_template`. Compare a count with the tool | Leave them out in `sources.yml` |
| **Is the status a text, a code, or the id of another table?** | `select status, count(*) from … group by status` | Join the other table; or a `case` |
| **Which statuses are started, which are over?** | Ask a user. Only they know that *Pending* means waiting for a customer | `status_group.sql` |
| **When was it closed?** A column, or only the history? | Is the column filled for closed tickets, and empty for one opened again? | The column; else the last change to a closed status |
| **In which time zone are the times?** | Create a ticket, or take the last one: is `created_at` the time in UTC, or yours? | [Convert to UTC](#step-3-times-in-utc) |
| **Where is the history?** | A table with an old and a new value, or one with a field's name, or none | [Step 5](#step-5-the-history) |
| **In which unit is time logged?** | Log one hour, or find an entry you know | `seconds / 3600.0` |
| **Are some fields rows of another table?** `field`, `value` | The screen shows a value that is not in the ticket's row | [One join per field](#step-4-the-optional-columns) |

## Step 1: the tickets

In `sources.yml`, delete `history` and `hours` for now. Replace the query of `issues` with yours, and give each column the name that
`tickets.sql` reads. What you have not found yet stays, as NULL: `cast(null as date) as due_date`. In `status_changes.sql` and
`time_logged.sql`, write the line that their comment gives: no row.

Keep the window in the query: tickets still open, or changed in the last 180 days.

**Check.** *Tickets*: the same count as the tool, for the same projects. *Tickets given twice* must be 0: if not, a join finds
several rows, such as two assignees for a ticket. Keep one: `min(...)` with a `group by`, in a query of its own.

## Step 2: the statuses

Fill in `status_group.sql`. A status you do not list is *To do*.

**Check.** *Status "Pending" read as To do*: read these lines with a user of the tool, one by one. This is where most of the errors
are. *Done without a date* is not 0: a closed status has no closing date in your data. Take the date of the last change instead,
or put the status in its right group.

## Step 3: times in UTC

| Times are kept | Write |
|---|---|
| in UTC | nothing |
| in Paris time, PostgreSQL | `(created_at at time zone 'Europe/Paris') at time zone 'UTC'` |
| in Paris time, Oracle | `cast(from_tz(cast(created_at as timestamp), 'Europe/Paris') at time zone 'UTC' as timestamp)` |
| in Paris time, MySQL | `convert_tz(created_at, 'Europe/Paris', 'UTC')`: NULL if the server has no time zone tables |
| with their zone, Oracle | `sys_extract_utc(created_at)` |
| as a number, seconds since 1970 | in `tickets.sql`: `to_timestamp(created_at) at time zone 'UTC'` |

Name the zone, not an offset: with `+01:00`, half of the year is wrong. Do it for every time: created, closed, first
answered, and later the history.

**Check.** Create a ticket in the tool, then refresh. *Hours since the last ticket was created* must be 0. An hour or two, always the
same: the zone is wrong. *Created in the future* must be 0.

## Step 4: the optional columns

Add them one at a time: `priority`, `type`, `team`, `assignee`, `due`, `first_answered`, `estimate_hours`. A field kept as rows of another
table takes one join each:

```sql
left join custom_value due on due.ticket_id = t.id and due.field = 'due_date'
```

When a field can have several rows for a ticket, this gives the ticket twice: step 1's check says so.

- **First answer**: the first public message by someone of your team, not by the requester nor by a robot. If the tool does
  not tell who is of your team, leave it NULL. A wrong first answer is worse than none.
- **Team**: if only people have one, fill `people.sql` and leave the ticket's NULL.
- **Targets**: `targets.sql` has your priorities, spelled as they are in the data.

**Check.** *Tickets with due*: about as many as you expect. *Priority "P1" without a target*: add it to `targets.sql`.

## Step 5: the history

It gives the cycle time and the reopened tickets. Three shapes are usual:

| Your table has | Write in `sources.yml` |
|---|---|
| the old and the new status | the adapter's query, with your names |
| the new status only | `lag(status) over (partition by ticket_id order by changed_at) as old_status` |
| any field: its name, the old and the new text | the same as the first, `where field = 'status'` |

Without a history, but with a column such as `started_at`, two changes a ticket are enough for the cycle time, in
`status_changes.sql`: one to *In progress* at `started_at`, one to *Done* at `closed_at`.

**Check.** *Done, but its changes end more than a day apart* and *Done, with a history that never says so* must be 0, or few and
explained: a history kept for a year only, tickets imported from an older tool.

## Step 6: the time logged

**Check.** *Entries of more than 24 hours*: minutes or seconds taken for hours. *Entries on a ticket that is not here*: another id
than the ticket's, or tickets older than the window; the query should have the same window.

## Before you show it

1. `yamlboard test my-reports` passes.
2. Three tickets you know, one open, one closed, one reopened: every value of theirs is right in *Progress by status*.
3. Three totals of one project and one month are those of the tool: created, closed, still open.
4. Delete `check.yml`, or give it [`rights`](../concepts/sign-in.md): it is for you, not for readers.

## A whole example

A tracker with short codes, its custom fields and its history as rows, times in seconds since 1970 and work in minutes.
These four files are all that changes; the test of this page runs them.

`snippets/sources.yml`:

```yaml
issues:
  datasource: default
  sql: |
    select t.id, t.ref as issue_key, t.summary as title, q.label as project, cast(null as varchar(50)) as team,
           t.kind, pr.label as priority, st.label as status, u.full_name as assignee, t.opened_by as requester,
           t.opened_ts, t.closed_ts, due.val as due_text, est.val as estimate_text
    from tk t
    join tk_queue q on q.id = t.queue_id
    join tk_status st on st.code = t.st
    left join tk_prio pr on pr.code = t.prio
    left join usr u on u.id = t.owner_id
    left join tk_custom due on due.tk_id = t.id and due.fld = 'due_date'
    left join tk_custom est on est.tk_id = t.id and est.fld = 'estimate_min'
    where t.is_deleted = 0 and (t.closed_ts is null or t.updated_ts >= extract(epoch from current_date - 180))
history:
  datasource: default
  sql: |
    select l.tk_id as issue_id, l.ts, old.label as old_status, new.label as new_status
    from tk_log l
    join tk_status new on new.code = l.new_val
    left join tk_status old on old.code = l.old_val
    where l.fld = 'st'
hours:
  datasource: default
  sql: select tk_id as issue_id, work_day, minutes, person from tk_work
```

`snippets/tickets.sql`:

```sql
select cast(id as varchar) as id, issue_key as key, title, to_timestamp(opened_ts) at time zone 'UTC' as created,
       status, status_group,
       case when status_group = 'Done' then to_timestamp(closed_ts) at time zone 'UTC' end as resolved,
       project, team, kind as type, priority, assignee, requester, cast(null as date) as start,
       try_cast(due_text as date) as due, cast(null as timestamp) as first_answered,
       try_cast(estimate_text as double) / 60 as estimate_hours, cast(null as double) as spent_hours,
       cast(null as varchar) as parent, cast(null as varchar) as url
from (select *, {{ snippet('status_group', status='status') }} as status_group from issues) i
```

`snippets/status_changes.sql`:

```sql
select * from (
  select cast(issue_id as varchar) as ticket_id, to_timestamp(ts) at time zone 'UTC' as changed_at,
         case when old_status is not null then {{ snippet('status_group', status='old_status') }} end as from_group,
         {{ snippet('status_group', status='new_status') }} as to_group
  from history
) c where from_group is distinct from to_group
```

`snippets/time_logged.sql`:

```sql
select cast(issue_id as varchar) as ticket_id, cast(work_day as date) as day, minutes / 60.0 as hours, person from hours
```

`status_group.sql` has this tracker's statuses, *Doing* and *Pending* as started, *Solved* as over.

## An API

The steps and the checks are the same. `sources.yml` holds [requests](rest-api.md) in place of queries. Look for:

- a list of tickets that can be asked by date of change, and how it gives its next page ([paging](rest-api.md#paging));
- the history of statuses: a list of its own, or inside each ticket. A list inside a ticket arrives as JSON text, which DuckDB's
  JSON functions read, as `issues.sql` of the [GitHub adapter](work-pack.md#github) does for labels;
- how many requests an hour it allows. All the reports share one load; `cache: 1h` beside `api` keeps it.

An API whose history must be asked ticket by ticket cannot be read this way: leave `status_changes` without a row.
