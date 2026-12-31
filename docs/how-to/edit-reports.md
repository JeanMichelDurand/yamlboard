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
2. Change what you need. Nothing is written yet.
3. Press *Save*: the page shows the new report, with your filters. *Cancel* leaves the file as it was, and
   asks first if you changed something.

| Tab | What you change |
|---|---|
| Fields | Each column's label and type, and whether readers may filter, group or split by it. *Date steps* are the periods a date is grouped by; *Calculations*, what readers may compute |
| Chart | What the report opens on. Set the chart on the page first, then press *Open on what the page shows now* |
| Settings | Title, description, parameters, and the pairs of dates picked as one period |
| SQL | The query. *Test the SQL* shows its first 50 rows. When its columns or its parameters changed, a button makes the report follow |
| YAML | The whole file, for the rest: colours, tests, alerts, a map |

A mistake is shown in the tab that causes it, and *Save* writes nothing until it is corrected. When the query, a field or a
parameter changed, *Save* runs the query first, with the values of the SQL tab, and does not save if it fails. *Test the SQL* and *Save* do not
run SQL that holds several statements: a report is [one query](ci.md).

Only the lines you change are written again. Comments, the order of the keys and the keys yamlboard does not know stay.
If a comment must go with the lines it is on, the dialog says which before you save. If the file changed since you
opened it, it is not overwritten.

In a Git folder, *History* shows [who changed the report before you](report-history.md), and says when your own change is not
committed yet.

## Start a report

*New report*, in the sidebar, asks for a title and a table, or a query. *Continue* reads the first rows and drafts the
report; the same dialog opens on it. *Save* writes it at the top of the folder and opens it.

The database must be in the folder's `datasources.yml`. A report on a REST API, or one that joins several datasources,
starts from its YAML: see [Join several datasources](join-datasources.md).
