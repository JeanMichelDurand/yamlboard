---
title: "Edit reports on the board"
description: "Change a yamlboard report from its own page, or start a new one from a table or a query, without writing YAML: yamlboard run --edit."
---

# Edit reports on the board

```bash
yamlboard run reports --edit
```

Whoever opens this board writes the files of `reports` and runs SQL on its datasources. So it listens on this machine
only: it does not start if Streamlit is set to another address, nor on a folder with `access.yml`. Nor does it start with an [audit trail](audit-trail.md), which would miss the rows a test run shows. Without `--edit`, the board has no editing button.

On a board that others use, people can [propose a change](propose.md) instead: it goes to a review.

## Change a report

1. Open the report and press *Edit*, beside its title.
2. Change what you need: the title and the description at the top, the rest in the tabs. Nothing is written yet.
3. Press *Save*: the page shows the new report, with your filters. *Close* leaves the file as it was, and
   asks first if you changed something.

| Tab | What you change |
|---|---|
| Fields | Each column's label and type, and whether readers may filter, group or split by it. *Date steps* are the periods a date is grouped by; *Measures*, what readers may compute |
| Chart | The chart the report opens on: its type, its measures, what it is grouped and split by. *Open on what the page shows now* takes the page's chart, with its filters, colour and axes |
| Settings | Parameters, and the pairs of dates picked as one period |
| SQL | The query. *Test the SQL* shows its first 50 rows. When its columns or its parameters changed, a button makes the report follow. The Fields tab says it too, with the same button |
| YAML | The whole file, for the rest: colours, tests, alerts, a map |

A mistake is shown in the tab that causes it, and *Save* writes nothing until it is corrected. When the query, a field or a
parameter changed, *Save* runs the query first, with the values of the SQL tab, and does not save if it fails. *Test the SQL* and *Save* do not
run SQL that holds several statements: a report is [one query](ci.md).

Only the lines you change are written again. Comments, the order of the keys and the keys yamlboard does not know stay.
If the page is reloaded before you save, your changes come back: see [Changes not saved](#changes-not-saved).
If a comment must go with the lines it is on, the dialog says which before you save. If the file changed since you
opened it, it is not overwritten.

In a Git folder, *History* shows [who changed the report before you](report-history.md), and says when your own change is not
committed yet.

## Choose the opening chart on the page

Set the chart as you want it on the report's page, then press *Open on this chart*, beside the title. It shows the chart
the report opens on today and the one it would open on. *Save* writes it. The period and the parameters are not part of
it. A date step (day, week, month) is, only if you picked it.

## Changes not saved

If you reload the page, the report editor and the [dashboard editor](../concepts/dashboards.md) open again on what you
had not saved.

- The board keeps these changes in its memory, not on disk, for 12 hours after the last one. They are lost when the board
  is restarted, when the tab is closed, and when a board on several replicas answers from another one.
- The browser tab holds only a random key. With sign-in, your changes come back for you alone, and signing out deletes them.
- They hold what you typed and picked, filter values included. The rows of a test run are never kept.
- The board keeps 500 of them for everyone, and 20 for each person who signs in; the oldest go first. One that takes more than
  200,000 bytes is not kept. Without sign-in, the board cannot tell people apart: one visitor who opens many can push the others' out.
- [A proposal](propose.md#a-reload-loses-the-proposal) is not kept.

## Start a report

*New report*, in the sidebar, asks for a title and a table, or a query. *Continue* reads the first rows and drafts the
report; the same dialog opens on it. *Save* writes it at the top of the folder and opens it.

The database must be in the folder's `datasources.yml`: *Datasources*, in the sidebar, [adds it](add-a-datasource.md). A report on a REST API, or one that joins several datasources,
starts from its YAML: see [Join several datasources](join-datasources.md).
