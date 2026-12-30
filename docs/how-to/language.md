---
title: "Board and report language: French, or each reader's own"
description: "yamlboard run --language: the board's buttons, labels, messages and emails in English or in French, or in the language of each reader's browser. What is translated, what stays as it is, and one report in several languages."
---

# The board's language

```bash
yamlboard run reports --language fr      # in French for everyone
yamlboard run reports --language auto    # in the language of each reader's browser: French, else English
```

Without the option, `$YAMLBOARD_LANGUAGE` says it, else the board is in English (`en`).

## What is translated

- The pages of the board: controls, help, messages, the sign-in page, the dashboard editor, and *Edit* and *New report* of
  `run --edit`.
- What the board writes around your data: *Montant (somme) par Région*, the axis titles, the periods (*7 derniers jours*).
- The emails of [`yamlboard send`](send-dashboards.md) and of the [alerts readers set](reader-alerts.md). They read
  `YAMLBOARD_LANGUAGE`: set it for these commands too. With `auto`, an email is in English, as no browser says otherwise.
- The [HTML page](export.md#an-html-file) of a report or a dashboard: in the language of who downloads it. `yamlboard export`
  reads `YAMLBOARD_LANGUAGE`, as an email does.

## What stays as it is

- **Your data**: the values. And **your words**, titles, labels and descriptions, unless the report has its
  [translations](#a-reports-own-texts).
- **A grouped week or quarter**: `2026-W05`, `2026-Q1`.
- **`(empty)`** in a chart and its legend, where a value is missing.
- **CSV and Excel files**: the columns the board adds to a file keep their English names, so that a script reads the same file
  whatever the language.
- **What is for the person who runs the board**: the commands, the logs, the audit trail, the alerts of a report's YAML and of a
  channel, and the details of a mistake in a YAML file or a datasource. A database's own message is in the database's language.
- **The dev app, the page of `yamlboard theme` and yamlboard lite**, in English.
- **What Streamlit writes itself**: its menu, the calendar, the box where a file is dropped, *No results* in a list.

## A report's own texts

A report can hold its texts in several languages, in place of a copy of it for each:

```yaml
id: sales
title: Sales
description: Orders by region
result_columns:
  - {name: region, label: Region, filterable: true, groupable: true}
  - {name: amount, label: Amount, type: number}
# …
translations:
  fr:
    title: Ventes
    description: Les commandes par région
    fields:
      region: {label: Région}
      amount: {label: Montant}
```

Each reader sees the texts of the board's language, as `--language` picks it: `fr` or `en`, those the board has. A text left out
shows as the report's own. The report's own texts can be in any language: one written in German takes `en` and `fr`.

| Under `translations.fr` | Is the report's |
|---|---|
| `title`, `description`, `readme`, `deprecated` | keys of the same name |
| `fields.NAME.label`, `fields.NAME.link.label` | field, by its `name`, and the text of its [link](link-reports.md) |
| `parameters.NAME.label` | parameter |
| `aggregations.NAME.label` | [own aggregation](aggregations.md) |
| `view.share.label` | name of the share line |

- The menu, the page, the filters, the charts, the pivot, the tables, the dashboards, the emails and the HTML page take them. The
  title that someone typed for a chart of a dashboard stays as typed.
- Nothing else changes with the language: ids, field names, SQL, rights, saved views and a file's columns, in CSV, JSON and Excel.
- The alerts of a report's YAML are written in English, so with the `en` texts when there are some. An alert's own `name` and
  `message` have no translation, nor have `tags`, `owner`, folders and a dashboard's own texts.
- `yamlboard validate` refuses the name of a field that the report does not have, and a language that the board does not.
  `--strict` also warns of the texts left out in a language the report has, and of two reports with one title in a language:
  the list then shows their ids after it.
- *Edit*, in `run --edit`, shows and changes the report's own texts, whatever the language of who edits; the translations are in its
  YAML tab. A parameter renamed there keeps its translations. So does a column of the SQL replaced by another at the same place and
  of the same type, with *Match the fields to the SQL*. In the YAML, rename a field in both places.

`examples/reports/sales.yml` and `planning.yml` are in English and in French.

## Links and saved files

A link, a saved view or a dashboard made in one language opens in the other. The address of a report holds the names of the
report, of the chart, of the groups and of the measures as its reader saw them (`sales:chart=Barres`); the board understands those of every language, and
writes them again in the reader's.
