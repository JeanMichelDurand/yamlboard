---
title: "Project and support report pack"
description: "Thirteen ready-made yamlboard reports and two dashboards on tickets, for project management and support, that read the same four tables whatever the tool."
---

# Project and support report pack

[`examples/work`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/work) holds thirteen reports and two
dashboards on tickets. They run at once on made-up data, with dates around today:

```bash
yamlboard run examples/work
```

| Projects | Support |
|---|---|
| Progress by status, and resolved each week | Open tickets by age and priority |
| Late and at risk | Time to answer and to resolve: median and 90th percentile |
| Created against resolved, with those still open | Share within the target of each priority |
| Cycle time: median and 90th percentile | Reopened tickets |
| Workload by team | Oldest without an answer |
| Time against estimate | Volume by day and category |
| Schedule | |

For timesheets, see the [project activity pack](project-activity.md).

## The model

Every tool stores tickets its own way. So the reports read four standard tables, and your tool is described in one place,
the folder `snippets/`. A report is never edited.

**`tickets`**, one row per ticket still open, or changed in the last 180 days:

| Column | | |
|---|---|---|
| `id`, `key`, `title` | required | `key` is what people call it, such as `WEB-12` |
| `created` | required | a timestamp in UTC |
| `status` | required | as your tool writes it |
| `status_group` | required | `To do`, `In progress` or `Done` |
| `resolved` | required | a timestamp in UTC when the group is `Done`, NULL otherwise |
| `project`, `team`, `type`, `priority` | optional | shown as *None* when NULL |
| `assignee`, `requester` | optional | names |
| `start`, `due` | optional | dates |
| `first_answered` | optional | a timestamp in UTC |
| `estimate_hours`, `spent_hours` | optional | `spent_hours` is the ticket's total, used when `time_logged` has no row for it |
| `parent`, `url` | optional | no report reads them yet |

**`status_changes`**: `ticket_id`, `changed_at`, `from_group`, `to_group`. **`time_logged`**: `ticket_id`, `day`, `hours`,
`person`. **`people`**: `person`, `team`; it gives a team to the tickets that have none, through their assignee. These three may
have no row at all.

An optional column stays in the `SELECT`, as NULL: `cast(null as date) as due`.

### Without the optional parts

| Your tool does not have | What the reports do |
|---|---|
| `status_changes` | *Cycle time* counts the tickets under *no known start*, with no figure; *Reopened tickets* is empty |
| `first_answered` | The time to first answer is empty, its target and *Oldest without an answer* too: never 0 hours, nor all late. This is by project |
| `due` | *Late and at risk* and *Schedule* are empty |
| `start` | *Schedule* starts a bar on the day the ticket was created |
| `estimate_hours` | *Time against estimate* shows the hours as logged with no estimate; *Workload* counts tickets, with no hours left |
| `priority` | Shown as *None*, which has no target |

## Use your own data

An adapter is a `datasources.yml` and a `snippets/` folder that turn one tool's data into the model.
[`examples/work-adapters`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/work-adapters) has one for
[a SQL database](#a-sql-database) and one for [GitHub](#github). Copy it over the pack's:

```bash
cp -r examples/work my-reports
cp -r examples/work-adapters/github/. my-reports
```

Then fill in what the next sections say, set your targets and your dashboards' projects (steps 4 and 5 below), and check
(step 6).

### A SQL database

The adapter `sql` is a template on made-up table names. Three files to change:

- `sources.yml`: the queries, in your database's SQL. Keep their window: open tickets, and those changed in the last 180 days.
- `status_group.sql`: which of your statuses are started, and which are over. It serves the tickets and their history.
- `tickets.sql`: only if a column is missing, or a time is not in UTC.

Without a table for the history or for the hours, delete its source; `status_changes.sql` and `time_logged.sql` say what to write
instead. Tried on PostgreSQL 16 and DuckDB, with the template's own tables.

### GitHub

The adapter `github` reads the issues of one repository through GitHub's REST API, with a token that only reads issues, in
`GITHUB_TOKEN`.

- In `sources.yml`, write your repository in the four paths, and the date in the two `since`: a request cannot say "180 days
  ago" to GitHub, so move it forward now and then.
- In `labels.sql`, write your labels. GitHub has no priority and no "in progress": labels say them.
- The first answer is the first comment by a member of the project who is neither the author nor a bot.
- GitHub has no estimate, no time log and no start: these columns are empty. The due date is the milestone's.
- **Requests**: a page is 100 rows. 1,000 issues, 2,000 comments and 6,000 events are about 90 requests for all the reports,
  kept an hour (`cache: 1h`). The events cannot be asked from a date: past 20,000 (200 pages), the reports stop with an error.
  `max_pages` in `paging` moves that limit, and a source's `max_rows` the 200,000 rows.

**What was tried.** On GitHub's own API, on 2026-12-30, with this project's repository, whose 74 pull requests were read as
tickets: their number, status, days of creation and closing and the median time to resolution were those worked out apart
from the same API, read in pages of 20. That repository has no issue, no label for a priority or a start, no reopened ticket and
a single comment. So labels, first answers, milestones and reopened issues were only tried on made-up answers.

### My tool is not in the list

You write the adapter; the reports do not change.

1. Copy the pack to a folder of yours, and declare your tool in its `datasources.yml`.
2. In `snippets/sources.yml`, write what to read: `sql` on a database, a [`request`](rest-api.md) to an API. Every report has
   [`sources: shared`](join-datasources.md#share-them-between-reports), so a whole dashboard reads your tool once.
3. In the `.sql` files beside it, turn these rows into the model. This SQL is always DuckDB's, whatever your database is.
4. Set your targets in `targets.sql`, with the priorities as your tool writes them.
5. In `dashboards/`, or with *Edit*, set the projects of each dashboard: *Support* opens on the project *Support*.
6. Check, then compare a few totals with your tool's own pages:

   ```bash
   yamlboard validate my-reports
   yamlboard check my-reports
   yamlboard test my-reports
   ```

Read only what is open or changed in the last 180 days, in the query itself: a source is refused past 200,000 rows. The two
reports with a period and *Created against resolved* do not look further back.

Start with `tickets` and its required columns, with NULL for all the others and no row in the three other tables. Every report
then opens, and [each column you add](#without-the-optional-parts) fills some more. For an API, look for:

- a list of tickets that can be asked by date of change, and how it gives its next page ([paging](rest-api.md#paging));
- the name of its open, started and closed statuses, for `status_group`;
- the history of statuses: a list of its own, or inside each ticket. A list inside a ticket arrives as JSON text, which
  DuckDB's JSON functions read, as `issues.sql` of the GitHub adapter does for labels.

## Read the figures

- **Hours and days are calendar ones**: nights, weekends and holidays count. Set targets that allow for it.
- **Median and 90th percentile, not an average**: a few very long tickets move an average, and hide how most of them went.
  They are worked out for each project, by team or by priority. They cannot be added, so when several projects are shown
  together, the highest is shown: filter on one project.
- *Created against resolved*: the open tickets are those at the end of each week. Read them one week at a time.
- A ticket still waiting counts as late once its target is past.
- Days are in UTC.

## People

The reports work by team. Two lists name the assignee, so that somebody acts on the ticket: *Late and at risk* and *Oldest
without an answer*. To leave names out, delete the line of `assignee` in their `result_columns`, and the column in their
`sql`. To keep a list for some readers, give it [`rights`](../concepts/sign-in.md).
