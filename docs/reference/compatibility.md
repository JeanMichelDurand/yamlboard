---
title: "Compatibility: what a yamlboard 1.x upgrade never breaks"
description: "What stays the same from one yamlboard 1.x version to the next: report files, datasources.yml, channels.yml, access.yml, dashboards, command-line options and exit codes. And what may change."
---

# Compatibility

You can upgrade from any 1.x version to a later 1.x without editing your files or your scripts, but for the
[exceptions below](#what-past-versions-broke). The tests of yamlboard hold each version to this page: they load the
example reports of the released versions, compare what a reader is offered with what those versions offered, and
compare every key and option with those of the last release.

## What an upgrade never breaks

| | What stays |
|---|---|
| **Report files** | Every key, its type, its accepted values and its default. The older names of a key are still read. No new key is required, and no limit is added to an existing one. |
| **What a report offers** | The fields a reader can filter, group and measure, their date steps, and the columns of the default view |
| **`datasources.yml`** | A name and its URL, `${VAR}`, and the keys of a REST API |
| **`access.yml`** | Every key, and what it grants |
| **`theme.yml`** | Every key |
| **`board.yml`** | Every key, and the first day of the week of each region. The changes of a time zone follow its government's |
| **`channels.yml`** | Every key of the email, Slack and Teams channels |
| **Dashboards and saved views** | The JSON files the board saved: a later version opens them with all their charts and settings |
| **Addresses** | The parameters of [a shared link](../how-to/share-a-link.md): `report`, `open`, `<id>:filters`, `<id>:period:<start>`, `<id>:param:<name>`; on the Dashboards page only, `dashboard`, `period`, `from`, `to`, `grain`, `filter:<field>`. `none` is a reserved word of `period` and `grain`. A JSON list in `filter:<field>` means "is one of" (on a date, from the first day to the last); a JSON object is refused with a notice, and reserved for later |
| **Command line** | Every command and option, its default and its accepted values |
| **Exit codes** | Those of the [command line](cli.md): 0 for success, and the same number for the same failure |
| **State of the alerts** | A later version reads the file `yamlboard alert` keeps: an upgrade sends nothing twice |

## What may change in any version

- **New keys, values and options.** A report file ignores a key it does not know, so a key you invented can get a
  meaning later. Keep your own notes in YAML comments, or in `readme`.
- **Going back.** A file that uses a new key may not work on an older version, nor a dashboard saved by a newer one.
- **The SQL yamlboard writes**, and the text of its messages. The rows of a view stay the same, unless they were wrong:
  the changelog says so.
- **How the board looks**: its layout, colours and labels, and the internal names of its widgets.
- **The run log's line format.** `yamlboard log` reads the lines of older versions.
- **Python code.** What the [Python library](library.md) page shows is meant to last, but no test holds it to that yet.
  Any other module, function or class is internal.
- **Minimum versions** of Python, of the drivers and of the libraries.
- **A refusal that protects data.** If a version let a reader see what they should not, the fix may refuse a file or a
  request that was accepted. The changelog says so under *Security* or *Fixed*.

## What past versions broke

Known differences between 1.x versions, found by running the older versions' examples and tests on the current code:

| Version | What changed | To keep what you had |
|---|---|---|
| 1.3.0 | `rights` in a report was read but not enforced. With an `access.yml` it is; without one every reader still sees the report, and the board and `validate` say so. | Write an `access.yml`, or remove `rights` |
| 1.3.0 | The date format of the run log's lines | `yamlboard log` reads both |
| 1.4.0 | The minimum versions became DuckDB 1.5 and pandas 2.2.2 | |
| 1.7.0 | No executable for macOS any more | Install with `uv` or `pip` |
| 1.7.0 | `{{ snippet('…') }}` in a report's SQL is replaced by the snippet's text | |
| 1.8.0 | A field that lists no `measures` offers every aggregation of its type. It offered none. | Write `measures: []` on the field |
| 1.1.0 to 1.9.0 | `map`, `cache`, `tests`, `snippets`, `alerts`, `sources` and `gantt` became keys of a report. A file that already had one, ignored until then, may fail to load. | Rename your key, or make it a comment |
| 1.10.0 | `--log-dir -` is standard output, not a folder named `-` | Write `./-` |
| 1.10.0 | In a CSV file, a text that a spreadsheet could run as a formula gets an apostrophe in front | A program that needs the exact text can read JSON |
| 1.11.0 | `owner`, `tags` and `deprecated` became keys of a report, `link` a key of a field, `kpi` and `sort_by_value` keys of `view`, `good` a key of a measure, `reader` and `sees` keys of a data test, as above | Rename your key, or make it a comment |
| 1.12.0 | `validate`, `check` and `test` return 1 for a folder that is not there. They returned 0, having checked nothing. | Create the folder, even empty |
| 1.12.0 | `aggregations` became a key of a report, and `parts_add_up` and `split_first` keys of `view`, as above | Rename your key, or make it a comment |
| 1.12.0 | `check` returns 1 when a measure of the default view needs numbers and its column holds a text. It said `ok`, and the page failed. | Cast the column in the SQL, or declare it `string` |
| 1.12.0 | A chart whose total was wrong is drawn otherwise: a pie, a percent chart, a stack or a split area of `avg`, `min`, `max`, `median` or `count_distinct` becomes bars, columns or lines, and [says so](../how-to/aggregations.md#say-whether-its-results-add-up). The report, dashboard or saved view still opens, and its file does not change. | `view.parts_add_up: true`, if the parts do add up; not for `median` |
| 1.13.0 | Two measures with the same name on one chart are called *Average of Orders (web)* and *Average of Orders (shop)*, with the field's name. They had one name, and each showed the values of both. Links, saved views and dashboards made before still open them. | Give the two fields different labels |
| 1.13.0 | An `access.yml` that is a folder, or a link to nothing, closes the board; `validate` returns 1 and `export` 2. It was taken for no file, which opened every report to everyone. Removing the file from a running board does not open it any more. | Put the file there; to open the board, remove it and restart |
| 1.13.0 | `init` writes nothing and returns 1 when a folder it needs is a link that leads out of the project. It wrote there. | Replace the link with a folder |
| 1.14.0 | A board in French writes its figures `1 234,56` and its days `31/12/2026`. It wrote them as in English. | `numbers` and `dates` in [`board.yml`](../how-to/region.md) |
| 1.14.0 | `translations`, `numbers`, `dates` and `money` became keys of a report, `currency` and `local_time` keys of a field, `local_time` a key of a parameter, as above | Rename your key, or make it a comment |
| 1.14.0 | Of two reports with the same title, an address made before with that title alone opens the first. It opened the last. | Give them different titles |
| 1.14.0 | A `board.yml` in the reports folder that is not a report holds the board's regional settings, and the board shows nothing when they do not load. | Rename a file of yours that has this name |
| 1.14.0 | On a board with an `access.yml`, a changed dashboard file shows within a minute. It showed at the next click. | |
| 1.15.0 | `check` and `test` return 1 for a report that is not one query: several statements, or a parenthesis closed that it did not open. The board still opens it. | Write one `select`, with a `with` for the steps |
| 1.15.0 | `yamlboard export --view detail` writes up to 100,000 rows. It stopped at 10,000, with exit code 3: a result between the two now comes whole, with exit code 0. | `--max-rows 10000`, or `YAMLBOARD_MAX_ROWS`, for the limit it had |
| 1.15.0 | A board without a `theme.yml`, started with `STREAMLIT_THEME_BASE=dark` or `--theme.base=dark`, is dark, charts included. It stayed light. | Leave the setting out for a light board |
| 1.16.0 | A query whose snippets make over 10,000 calls, 10,000,000 characters or 50 levels is refused. Such a report could stop the board. | Write a part of it in the query, or make a view in the database |
| 1.16.0 | An address (`https://…`) given where a command expects a folder or a file is an error, with exit code 2. `run` warned, and started an empty board. | Give the path of the folder. `run`, `alert`, `send` and `export` read the address of [a deployed copy](../how-to/deploy.md), and `deploy` writes to it |
| 1.16.0 | `validate --format json`: a report that uses a value of the reader that `access.yml` does not define, or in a folder without `access.yml`, is no longer in `passed`. It was there and in the errors. The exit code is the same. | |
| 1.18.0 | `version` and `run` became keys of a report, `choices` a key of a field and of a parameter, `multiple` a key of a parameter. An older report that holds something else under one of them still loads: it is ignored as before, and `validate` says so. One that looks like the new key and does not fit, such as `choices: {value: 1}`, is refused. | Rename your key, or make it a comment |
| 1.19.0 | `explore` became a key of a report. An older report that holds something else under it still loads: it is ignored as before, and `validate` says so. One that has a `time`, a `key` or a `longest` in it, and does not fit, is refused. | Rename your key, or make it a comment |
| 1.18.0 | A chart split into more than eight values names the eight largest and draws the others in grey. It named them all. | Give a colour to each value that must be named, with `colors` |
| 1.18.0 | A query that no reader waits for any more is stopped on PostgreSQL, DuckDB and SQLite. It is `cancelled` in the run log and in the metrics. | An alert on `outcome!="ok"` leaves it out |
| 1.18.0 | The board loads its libraries before it answers. At rest it holds 240 to 260 MiB in place of 70, and its health check answers 1.2 s after the command in place of 0.5. Once a page is open, older versions held about as much. | Look at a container's memory limit, and at a probe that waits less |
| 1.19.0 | A pie, a percent chart, a stack or a split area of `avg`, `min`, `max`, `median` or `count_distinct` is drawn as asked, with a warning, as before 1.12. From 1.12 to 1.18 it became bars, columns or lines. | Ask for `column`, `bar` or `line` to keep those |

## Before an upgrade

`yamlboard validate reports` checks every file with the new version, without a database. `yamlboard check reports` runs
each report too. Both can run [in CI](../how-to/ci.md) on the change that raises the version.
