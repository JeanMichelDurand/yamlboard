---
title: "Show the board in French, or in each reader's language"
description: "yamlboard run --language: the board's buttons, labels, messages and emails in English or in French, or in the language of each reader's browser. What is translated, and what stays as it is."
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

- **Your words and your data**: titles, labels, descriptions, values. Write the reports in your readers' language.
- **Numbers and dates**: `10,000` and `2026-03-31`, but for the counts in the board's own messages. A grouped week or quarter
  reads `2026-W05`, `2026-Q1`.
- **`(empty)`** in a chart and its legend, where a value is missing.
- **CSV and Excel files**: the columns the board adds to a file keep their English names, so that a script reads the same file
  whatever the language.
- **What is for the person who runs the board**: the commands, the logs, the audit trail, the alerts of a report's YAML and of a
  channel, and the details of a mistake in a YAML file or a datasource. A database's own message is in the database's language.
- **The dev app and yamlboard lite**, in English.
- **What Streamlit writes itself**: its menu, the calendar, the box where a file is dropped, *No results* in a list.

## Links and saved files

A link, a saved view or a dashboard made in one language opens in the other. The address of a report holds the names of the
chart and of the measures as its reader saw them (`sales:chart=Barres`); the board understands those of every language, and
writes them again in the reader's.
