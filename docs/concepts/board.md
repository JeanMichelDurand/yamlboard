---
title: "The board: what readers see and can do"
description: "What readers see on the yamlboard board: parameters and periods, chart, pivot and detail views, filters by click, saved views, downloads, caching and the page address."
---

# The board

`yamlboard run DIR` shows the reports of a folder. The chart and the rows get the room.

```bash
yamlboard run reports [--datasources FILE] [--log-dir DIR] [--audit FILE] [--cache-ttl SECONDS] [--today DAY] [--edit] [streamlit options]
```

Started without a folder, the board opens empty and asks for one in the sidebar (*Import a folder*). An imported
folder runs its SQL on the machine running yamlboard, so that board listens on `localhost` only; a board started on
a folder, the one you serve to others, never offers the import.

With `--edit`, reports are [changed from their own page](../how-to/edit-reports.md). With `--history`, a report's page shows [who changed it, when and why](../how-to/report-history.md).

## What a reader gets

A report runs as it opens, unless its author has it [run on request](../how-to/run-on-request.md).

- **Parameters.** A range is a *period ending now* (*Last hour* to *Last 12 months*), a period of the calendar (*Yesterday*, *This month*,
  *This year*, whole) or *Custom dates*. The dates it covers are written under it, in the board's [time zone](../how-to/time-zone.md). A period is kept
  by its name and turned into two bounds on every run, so it never goes stale. Only the periods the report's rules
  allow are offered.
- **Filters.** On a date field, *Filters* offers the same periods, then *Custom dates*; no setting is needed in the
  report beyond `filterable: true`. *Edit* changes the values of a filter where it is; *Apply* runs the report on them.
  A list too long to show can be [searched](../how-to/search-a-long-list.md).
- **Group by**, **Split by**, **Measures**, and a date step for each date (see
  [Dates, times and grains](time.md)).
- **Views.** *Chart*, *Map*, *Graph*, *Gantt* where the report has them, and *Detail*; *Pivot* in advanced mode. Several can be
  stacked. When *Detail* is under another view, *See the rows* beside the views goes to it.
- **A split into more than eight values names eight.** The largest in what is shown, by the sum of their absolute values, have a colour and a place in
  the legend; the others are grey, and their name is in the tooltip and in the *Table*. Every value given a colour (*Colours*, or `colors` in the
  report) is named too, past eight if there are more. Those named stay while they are still shown. The HTML page names the same as the screen; an email, and a
  browser-only site made with `yamlboard lite`, name the largest of what they show.
- **A click on the chart filters the whole report**: a bar, a stacked segment, a slice, a line or a legend entry.
  Only when every field the chart can pick is filterable.
- **Detail** pages the rows. A click on a column header sorts every row in the database by it; Shift+click adds a
  column. The *Columns* icon picks the columns shown; the *Number format* icon sets decimals and separators.
- **Table**, on a chart, a map, a graph or a Gantt chart: its numbers as a table ([Accessibility](accessibility.md)).
- **Full screen** shows one view alone across the window.
- **Advanced mode** adds the *Pivot* view, the *SQL* of each result with its run id, and *Auto-refresh*.
- **Downloads.** CSV and JSON (dates as ISO-8601 UTC strings), Excel (real dates and numbers, in UTC); the report's
  `formats` limits them. In *Detail*, the file has every row that the parameters and the filters keep, not the page alone, with the columns
  shown and the page's sort, up to [100,000 rows](../how-to/export.md#how-many-rows): each choice says how many. *This page* gives those on screen. The rows are read on
  the click. When they cannot be, the button says *Failed to generate file for download*, and the menu says why once the page is drawn
  again. A text that a spreadsheet would run as a formula stays a text in Excel, and gets an
  apostrophe in front in CSV.
- **Saved views.** *Save this view* writes the report's choices to a JSON file; *Open a saved view* applies one. A
  period is saved by name, so *Last 7 days* ends when the view is opened.
- **The page address** holds the report, the chart type, the row and column groups, the measures, the filters, the
  period and the parameters, so a shared link reopens them ([Share a filtered view](../how-to/share-a-link.md)). The board also keeps each report's choices in the browser's local storage, on the reader's
  machine only; *Back to the report's defaults* drops them. With a [storage](../how-to/storage.md) and sign-in, it keeps
  them there instead, for each person.

## Operating it

- **Rows of a file.** `--max-rows N` sets how many rows a download of *Detail* holds at most (default 100,000):
  [how many rows](../how-to/export.md#how-many-rows).
- **Cache.** A query result is reused for 600 s; `--cache-ttl SECONDS` changes it, `0` turns it off. A report or
  its datasource can set its own `cache:`, which wins over any value but `0` ([Cache query results](../how-to/cache.md)).
- **Clock.** `--today 2026-08-17` (or `YAMLBOARD_TODAY`) sets the board's today for data that stops on a known day,
  such as an export.
- **Language.** The board's buttons, labels and messages are in English, in French (`--language fr`), or in the language of
  each reader's browser (`--language auto`). Your reports stay as you wrote them ([The board's language](../how-to/language.md)).
- **Theme.** The board starts on a light theme, navy for selected controls. A `theme.yml` puts your logo and colours on
  it, light and dark ([Your logo and colours](../how-to/theme.md)). A `STREAMLIT_THEME_*` variable or a `--theme.*`
  option wins.
- **Toolbar.** `yamlboard run` shows readers Streamlit's viewer toolbar, without the *Deploy* button and the developer
  options. So does `yamlboard dev`. `STREAMLIT_CLIENT_TOOLBAR_MODE` or `--client.toolbarMode` overrides it.
- **Usage statistics.** `yamlboard run` and `yamlboard dev` turn Streamlit's usage statistics off.
  `STREAMLIT_BROWSER_GATHER_USAGE_STATS=true` or `--browser.gatherUsageStats=true` turns them on.
- **Garbage collection.** Streamlit collects the memory of the whole process after each click, and every other reader waits.
  `yamlboard run` and `yamlboard dev` turn that off, and Python collects when it needs to. `--runner.postScriptGC=true`,
  `STREAMLIT_RUNNER_POST_SCRIPT_GC=true` or Streamlit's `config.toml` turns it on again. Try it if the memory of a board with
  very large results grows.
- **Streamlit's magic.** Streamlit can show an expression written alone on a line of a page, and rewrites each page for it. yamlboard's pages
  have none, so `yamlboard run` and `yamlboard dev` turn it off. `--runner.magicEnabled=true`, `STREAMLIT_RUNNER_MAGIC_ENABLED=true` or
  Streamlit's `config.toml` turns it on again.
- **Everything runs in the database.** Only an aggregated result or one page of rows comes back to the server.
- **Connect with a read-only account.** The report SQL comes from the YAML file and runs as written. yamlboard opens a transaction and rolls
  it back, except on ClickHouse and Trino, but only the account's rights protect the data. On DuckDB, SQL can also
  [read and write files](../how-to/duckdb.md#what-the-sql-can-reach) of the server.
