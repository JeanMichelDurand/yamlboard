# Projects and support, whatever the tool

Thirteen reports and two dashboards on tickets: progress, late tickets, created against resolved, cycle time, workload, time
against estimate and schedule for projects; age, answer and resolution times, targets, reopened tickets and volume for
support. They run at once on made-up data, with dates around today:

    yamlboard run examples/work

The reports read four standard tables and never your tool's own: `tickets`, `status_changes`, `time_logged` and `people`.
What turns a tool into these tables is in `snippets/`, the only files to change:

| File | What it holds |
|---|---|
| `sources.yml` | What is read from the tool, once for all the reports: queries on a database, or requests to an API |
| `tickets.sql`, `status_changes.sql`, `time_logged.sql`, `people.sql` | Each table of the model, from what `sources.yml` read. The columns are written on top |
| `targets.sql` | Your targets for the first answer and the resolution, by priority: the only place they are in |
| `work.sql` | Shared by the reports; leave it as it is |

Only two reports show a person's name, the assignee, so that somebody acts on the ticket: *Late and at risk* and *Oldest
without an answer*. To leave names out, delete the line of `assignee` in their `result_columns`, and the column in their `sql`.
The others work by team. Hours and days are calendar ones: nights and weekends count.

*Open, answer not known* lists the open tickets of which the tool cannot tell whether they had a first answer. It is empty for most
tools.

`check.yml`, *Check of the model*, is for whoever changes `snippets/`: it says what is wrong in the model. Delete it, or give it
`rights`, once the pack is in use.

[The how-to](../../docs/how-to/work-pack.md) says how to use your own data, and what each report does without the columns
your tool does not have. [Another page](../../docs/how-to/work-pack-adapter.md) is for a schema that nobody described to you.
