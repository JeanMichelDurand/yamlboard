---
title: "Project and support report pack"
description: "Thirteen ready-made yamlboard reports and two dashboards on tickets, for project management and support, that read the same four tables whatever the tool."
---

# Project and support report pack

[`examples/work`](https://github.com/JeanMichelDurand/yamlboard/tree/main/examples/work) holds thirteen reports and two
dashboards on tickets. They run at once on made-up data, with dates around today. Two more reports are apart: *Open, answer
not known*, empty for most tools, and *Check of the model*, for whoever connects a tool.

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
| `first_answer` | may be left out | for a ticket with no `first_answered` because the tool does not say when: `Answered`, or `Not known`. *Oldest without an answer* leaves both out, and *Open, answer not known* lists the second |
| `estimate_hours`, `spent_hours` | optional | `spent_hours` is the ticket's total, used when `time_logged` has no row for it |
| `parent`, `url` | optional | no report reads them yet |

**`status_changes`**: `ticket_id`, `changed_at`, `from_group`, `to_group`. **`time_logged`**: `ticket_id`, `day`, `hours`,
`person`. **`people`**: `person`, `team`; it gives a team to the tickets that have none, through their assignee. These three may
have no row at all.

An optional column stays in the `SELECT`, as NULL: `cast(null as date) as due`. Only `first_answer` may be left out.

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
[a SQL database](#a-sql-database), one for [GitHub](#github), one for
[ServiceNow](#servicenow) and one for [Jira](#jira). Copy it over the pack's:

```bash
cp -r examples/work my-reports
cp -r examples/work-adapters/github/. my-reports
```

Then fill in what your tool's section says, and follow [the last one](#in-every-case).

### A SQL database

The adapter `sql` is a template on made-up table names. Three files to change:

- `sources.yml`: the queries, in your database's SQL. Keep their window: open tickets, and those changed in the last 180 days.
- `status_group.sql`: which of your statuses are started, and which are over. It serves the tickets and their history.
- `tickets.sql`: only if a column is missing, or a time is not in UTC.

Without a table for the history or for the hours, delete its source; `status_changes.sql` and `time_logged.sql` say what to write
instead.

The queries are PostgreSQL's. For Oracle or MySQL, copy `sql-oracle` or `sql-mysql` over the result: they only bring their own
`datasources.yml` and `sources.yml`. Tried with the template's own tables on PostgreSQL 16, Oracle 18c and 23, MySQL 8.4,
MariaDB 11.4 and DuckDB. **Never on Oracle 19c**, of which there is no free image: 18c is the nearest before it.

Your schema looks nothing like this one? [Start here](work-pack-adapter.md).

### GitHub

The adapter `github` reads the issues of one repository through GitHub's REST API, with a token that only reads issues, in
`GITHUB_TOKEN`.

- In `sources.yml`, write your repository in the four paths.
- In `labels.sql`, write your labels. GitHub has no priority and no "in progress": labels say them.
- The first answer is the first comment by a member of the project who is neither the author nor a bot. Comments are read
  from 180 days ago, so for an issue opened before, the date of the first answer is not given. *Oldest without an answer* leaves these
  issues out, and *Open, answer not known* lists the open ones that had no answer in the 180 days.
- GitHub has no estimate, no time log and no start: these columns are empty. The due date is the milestone's.
- **Requests**: a page is 100 rows. 1,000 issues, 2,000 comments and 6,000 events are about 90 requests for all the reports,
  kept an hour (`cache: 1h`). The events cannot be asked from a date: past 20,000 (200 pages), the reports stop with an error.
  `max_pages` in `paging` moves that limit, and a source's `max_rows` the 200,000 rows.

**What was tried.** On GitHub's own API, on 2026-12-30, with this project's repository, whose 74 pull requests were read as
tickets: their number, status, days of creation and closing and the median time to resolution were those worked out apart
from the same API, read in pages of 20. That repository has no issue, no label for a priority or a start, no reopened ticket and
a single comment. So labels, first answers, milestones and reopened issues were only tried on made-up answers.

### ServiceNow

The adapter `servicenow` reads the incidents through the Table API. Sign in as [the ServiceNow page](servicenow.md) says, with
**an account whose time zone is GMT**.

- In `status_group.sql`, check the names of your states: ServiceNow sends them in the language of the account.
- In `targets.sql`, write your priorities as ServiceNow shows them, such as `1 - Critical`.
- The team is the assignment group. Every incident is in the project *Support*, on which the dashboard *Support* opens.
- **History**: the metric *Incident State Duration*, which gives the cycle time and the reopened incidents. If your instance does not
  record it, both are empty. The states that ended in the last 180 days are read. An incident opened before, whose first states are
  missing, has **no cycle time rather than a wrong one**, and is not in *Reopened tickets*: *ServiceNow: history cut short* lists them.
- **First answer**: the end of the SLA whose target is *Response*, whatever its age. Without such an SLA, it is empty.
- The account needs to read `incident`, `metric_instance` and `task_sla`. If the last two are refused, the reports stop: delete the
  source, and return no row or NULL in `status_changes.sql` and `tickets.sql`, as their first lines say of the model.
- **Requests**: a page is 1,000 rows, so 5,000 incidents with 20,000 states and 5,000 answers are about 30 requests an hour for all
  the reports.

!!! warning
    **This has never run on a real ServiceNow.** It was tested on made-up answers. The paging and the dates follow
    [the ServiceNow page](servicenow.md); [the metric][metric] and [`gs.daysAgoStart`][days] were read in search extracts of
    ServiceNow's documentation. That `^OR` joins only the two conditions beside it comes from [the same guide][days]; the query of
    `answers` needs it. The names of the states and the fields of the SLA (`sla.target`, `stage`, `end_time`, `task.active`,
    `task.sys_updated_on`) are written from memory. A condition that ServiceNow does not understand is ignored, so compare the counts of *Check of the model* with the lists
    in ServiceNow before you rely on a report.

[metric]: https://docs.servicenow.com/bundle/washingtondc-platform-administration/page/use/reporting/concept/c_MetricInstance.html
[days]: https://servicenow.github.io/sdk/guides/encoded-query-guide

### Jira

The adapter `jira` reads the issues of Jira Cloud or Jira Data Center through the REST API, never through Jira's database, where
an issue is spread over many tables. As it stands, it is for Cloud.

1. **Sign in**, in `datasources.yml`: on Cloud, the email of an account that only reads and an API token; on Data Center, a personal
   access token. The lines for Data Center are there, as comments.
2. **Your projects**, in `jql` of `sources.yml`. Keep the rest of it: open issues, and those changed in the last 180 days.
3. **On Data Center**, change `path` and `paging` and delete `maxResults`, as the comments beside them say. Nothing else differs.
4. **Your custom fields.** A field such as *Team* has another number on each site, so three lines of `sources.yml` hold them, and the list
   `fields` of the query names them again. To find a number, ask Jira for its fields, and look for the name you see on the screen:

   ```bash
   curl -s -u "$JIRA_EMAIL:$JIRA_TOKEN" https://example.atlassian.net/rest/api/2/field | jq -r '.[] | [.id, .name] | @tsv'
   ```

   On Data Center, `-H "Authorization: Bearer $JIRA_TOKEN"` in place of `-u`. A field you do not have: leave the line, its column is empty.
5. **Your priorities**, in `targets.sql`.

- **Statuses**: Jira puts each one in a category, to do, in progress or done, which the adapter reads. Correct one in `status_group.sql`.
  **A status deleted from Jira since** has no category: a change to it or from it is left out, without a word. An issue that started
  or was reopened through such a status has a wrong cycle time or number of reopenings.
- **First answer**: *Time to first response*, of Jira Service Management. Without it, it is empty.
- **History**: it comes inside each issue. Users report that Cloud gives only a part of a long one. An issue whose history is cut short
  has **no cycle time rather than a wrong one**: *Jira: history cut short* lists these issues, and `yamlboard test` fails while there is
  one. If you accept them, delete `jira_history.yml`.
- **Time logged**: the total of each issue. Jira gives the entries issue by issue, which yamlboard does not ask.
- **Requests**: with 100 issues a page, 5,000 issues are 51 requests for all the reports, kept an hour. Jira may give fewer a page.
  yamlboard stops at 200 pages: `max_pages` in `paging` moves that limit.

!!! warning
    **This has never run on a real Jira**, Cloud or Data Center. It was tested on made-up answers of both kinds. Atlassian's
    documentation could not be read from where it was written. From search extracts: the search of Cloud, `search/jql`, and its paging by
    token; the paging of Data Center, and its limit of rows a page, which an administrator sets. From memory: everything else, among it
    the shape of the history, the categories of statuses, the fields *Team* and *Start date* of Cloud, that of the first response, and
    the 100 issues a page. Compare the count of *Check of the model* with the same `jql` typed in Jira before you rely on a report.

### My tool is not in the list

You write the adapter; the reports do not change. [This page](work-pack-adapter.md) says which questions to ask of a schema you do
not know, and how to fill the model step by step, checking each step.

### In every case

1. Set your targets in `targets.sql`, with the priorities as your tool writes them.
2. In `dashboards/`, or with *Edit*, set the projects of each dashboard: *Support* opens on the project *Support*.
3. Check, and open *Check of the model*, a report for whoever writes `snippets/`: it says what is wrong in the model, which status
   was read as what, and how many tickets have each optional column. `yamlboard test` fails while something is wrong.

   ```bash
   yamlboard check my-reports
   yamlboard test my-reports
   yamlboard run my-reports
   ```

4. Compare a few totals with your tool's own pages. Then delete `check.yml`, or give it [`rights`](../concepts/sign-in.md).

A source is refused past 200,000 rows: read only what is open or changed in the last 180 days. The two reports with a period and
*Created against resolved* do not look further back.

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
