---
title: "Command line: every yamlboard command"
description: "The yamlboard commands: init, assistant, import, validate, check, deploy, mcp, sql, dbt, schema, run, dev, theme, lite, log, export, compare, store, send, fetch and cases, with their options and the environment variables they read."
---

# Command line

```bash
# a ready project that runs at once
yamlboard init [FOLDER] [--for TOOL]...
# the instructions of an AI assistant: claude, codex, copilot, kiro, coco, coco-workspace, genie
yamlboard assistant [FOLDER] --for TOOL...
# drafts from Metabase's or Redash's saved SQL
yamlboard import metabase|redash FILE [FILE …] [--out DIR] [--datasource NAME] [--database ID=NAME] [--run]
# exit 1 if a file does not load
yamlboard validate DIR [--datasources FILE] [--channels FILE] [--theme FILE] [--strict] [--format text|github|json]
yamlboard check DIR [--datasources FILE] [-p [REPORT_ID:]NAME=VALUE]... [--probe-only] [--format text|github|json]
yamlboard changes DIR --from REF [--post]
yamlboard test DIR [--datasources FILE] [--select REPORT_ID]... [-p [REPORT_ID:]NAME=VALUE]... [--format text|github|json]
yamlboard deploy DIR ADDRESS [--replace] [--no-sign-in] [--dry-run] [--strict] [--datasources FILE]
# tools for an AI assistant, over MCP
yamlboard mcp DIR [--datasources FILE] [--database]
yamlboard alert DIR [--datasources FILE] [--channels FILE] [--state FILE] [--select REPORT_ID]...
                [--store URL] [--audit FILE] [--dry-run] [--send-people-to ADDRESS]
yamlboard dbt MANIFEST OUT [--datasource NAME] [--select MODEL]...
yamlboard sql REPORT.yml [-p NAME=VALUE]... [-r NAME=V1,V2]... [--dialect NAME]
yamlboard run [DIR|ADDRESS] [--datasources FILE] [--log-dir DIR] [--audit FILE] [--cache-ttl SECONDS] [--today DAY] [--charts ENGINE]
              [--max-rows N] [--theme FILE] [--language en|fr|auto] [--store URL] [--store-keep DAYS] [--metrics [HOST:]PORT] [--hints [HOST:]PORT] [--history] [--copy-outage SECONDS]
              [--propose URL] [--propose-branch BRANCH] [--propose-folder FOLDER] [--propose-service github|gitlab]
yamlboard dev [--url CONNECTION | --file PATH] [--yaml REPORT.yml] [--datasources FILE] [--log-dir DIR] [--cache-ttl SECONDS] [--charts ENGINE]
              [--max-rows N]
# every component and chart in a folder's theme, with its contrasts
yamlboard theme FOLDER [--theme FILE]
yamlboard lite OUT [--url https://host/path/] [--gallery DIR] [--charts ENGINE]
yamlboard schema [-o FILE]
yamlboard fetch [HOST...] --path DIR [--pattern GLOB] [--from T --to T | --last D | --all]
yamlboard cases [--delete NAME]
# who ran what, from the run log
yamlboard log [--since WHEN] [--reader WHO] [--report ID] [--format table|csv]
              [--log-dir DIR] [--file NAME]
# a report to a file, no browser
yamlboard export REPORT --reports DIR --format csv|xlsx|html -o PATH
                 [--view aggregate|detail] [-p NAME=VALUE]... [--rights NAME[,NAME]]
                 [--max-rows N] [--datasources FILE] [--log-dir DIR] [--audit FILE]
# a report beside the one it replaces: a CSV or Excel export, a SQL query, another report
yamlboard compare REPORT OLD --reports DIR [-p NAME=VALUE]... [--rights NAME[,NAME]] [--datasources FILE]
                  [--view aggregate|detail] [--by FIELD[:GRAIN]]... [--measure FIELD:AGG]... [--filter FIELD=VALUE]...
                  [--key COLUMN]... [--column OLD=NEW]... [--ignore COLUMN]... [--tolerance N]
                  [--old-complete] [--report-complete]
                  [--decimal .|,] [--date-format FORMAT] [--timezone ZONE] [--empty TEXT]... [--sheet NAME] [--show N] [--audit FILE]
# the storage's tables
yamlboard store upgrade|status [--store URL]
yamlboard store downgrade --to N [--yes] [--store URL]
yamlboard store purge [--store-keep DAYS] [--store URL]
yamlboard store forget --email ADDRESS [--shared-too] [--yes] [--store URL]
# the dashboards people asked for by email
yamlboard send DIR [--store URL] [--datasources FILE] [--channels FILE] [--log-dir DIR] [--audit FILE]
               [--dry-run] [--send-people-to ADDRESS]
```

`--dialect` is `duckdb`, `postgresql`, `snowflake`, `oracle`, `mariadb`, `mysql`, `clickhousedb`, `trino`, `redshift`, `databricks`,
`bigquery`, `mssql` or `sqlite`. `run` and `dev` pass other options
to Streamlit.

`yamlboard COMMAND --help` lists every option; `yamlboard --version` prints the version.

| Command | What it does |
|---|---|
| `init` | [Writes a new project](../how-to/new-project.md) into FOLDER (default: here); overwrites nothing. `--for`: with the instructions of `assistant` |
| `assistant` | Writes into a project the [instructions of an AI assistant](../how-to/ai-assistants.md); keeps the files you changed |
| `import` | [Drafts a report per saved SQL question](../how-to/import.md) of Metabase or Redash, from their JSON; lists what it cannot convert |
| `validate` | Loads every report and `datasources.yml` of a folder and checks `access.yml`; prints what is wrong and exits 1. `--strict` also refuses [misspelt keys and dashboards that would leave something out](../how-to/ci.md#strict-misspelt-keys-and-dashboards) |
| `check` | Runs each report on its database, a probe then the default view; exit 1 if any fails, or is not one query: [reports in CI](../how-to/ci.md) |
| `mcp` | Serves the folder to an AI assistant [over MCP](../how-to/mcp.md), on standard input and output: no rows, no port. It runs a report on its database only with `--database` |
| `deploy` | Checks a reports folder as it is in the last commit and [copies it](../how-to/deploy.md) to object storage or a database, for boards to read; exit codes there |
| `alert` | Checks the reports' [alerts](../how-to/alerts.md) and tells their channels what started or ended; exit codes there |
| `sql` | Prints the SQL of a report's default view, with its binds, for a dialect. `-r NAME=V1,V2` gives a reader value for a report that binds `:reader_NAME` (`NAME=` for none): [row-level security](../concepts/row-level-security.md) |
| `dbt` | Drafts a report file per model of a dbt `manifest.json`; keeps what is already there: [reports from dbt](../how-to/dbt.md) |
| `run` | The [board](../concepts/board.md), on a folder or on a [deployed copy](../how-to/deploy.md#the-board). No folder: starts empty, imports one from the sidebar |
| `dev` | The [dev app](../concepts/dev-app.md), on a database or a file; listens on localhost |
| `lite` | Writes [yamlboard lite](../concepts/lite.md) as a static site into OUT (its `app/` is replaced); `--gallery`: the [example packs](../how-to/gallery.md) it offers |
| `test` | Runs the [data tests](../how-to/data-tests.md) of the reports on their databases; exit 1 if one fails |
| `schema` | Prints the [JSON Schema](../how-to/editor.md) of a report file; `-o FILE` writes it |
| `log` | Lists who ran what, when, from the [run log](../how-to/run-log.md#read-it-back-yamlboard-log) |
| `export` | Runs a report headless and writes a CSV, Excel or HTML file, or a dashboard as an HTML file: [scheduled exports](../how-to/export.md); exit codes there |
| `compare` | [Compares a report](../how-to/compare-reports.md) with the one it replaces: the same, different or not proved, with the differences; exit codes there |
| `store` | Makes, upgrades and empties the tables of the [storage](../how-to/storage.md); exit codes there |
| `send` | [Sends the dashboards](../how-to/send-dashboards.md) that people asked for on the board, by email or to Slack and Teams; exit codes there |
| `fetch`, `cases` | [Production logs](../how-to/fetch.md) over SSH, and the cases they leave |

`validate`, `check` and `test` take `--format json`: [one JSON document](answer-json.md), with the file, the line and the key of each problem.

## Options and environment

| Option | Variable | Meaning |
|---|---|---|
| `--log-dir DIR` | `YAMLBOARD_LOG_DIR` | Where the [run log](../how-to/run-log.md) is written (default `logs/`); `-`: [standard output only](../how-to/run-log.md#in-a-container-standard-output-only), and for `log`, read from standard input |
| `--audit FILE` | `YAMLBOARD_AUDIT` | Where the [audit trail](../how-to/audit-trail.md) is written, on `run`, `export` and `compare`; `-`: standard output (default: none) |
| | `YAMLBOARD_LOG_LEVEL` | `WARNING` keeps only the failures |
| `--cache-ttl SECONDS` | `YAMLBOARD_CACHE_TTL` | How long a query result is reused: 600 s on `run` and `dev`, 60 s on the dev app's *File* page; a report's `cache:` wins; `0`: off, for every report |
| | `YAMLBOARD_RESULTS_MB` | On `run`: the memory, in megabytes, of each replica for the results kept under a [version of the data](../how-to/cache.md#read-again-when-the-data-changes), and for the reports that [run on request](../how-to/run-on-request.md). Default: 64 |
| `--max-rows N` | `YAMLBOARD_MAX_ROWS` | [The most rows](../how-to/export.md#how-many-rows) in a file of a report's rows, on `run`, `dev` and `export`: 100,000 by default, 1,000,000 at most |
| `--today DAY` | `YAMLBOARD_TODAY` | The board's today, for data that stops on a known day |
| `--charts ENGINE` | `YAMLBOARD_CHARTS` | What draws the charts: `vega` (default) or [`plotly`](../how-to/plotly.md), on `run` and `dev`; `lite` takes the option only |
| `--theme FILE` | `YAMLBOARD_THEME` | The board's [logo and colours](../how-to/theme.md), on `run`; `validate` takes the option only. Default: `theme.yml` in the reports folder, if any |
| `--language en\|fr\|auto` | `YAMLBOARD_LANGUAGE` | [The board's own words](../how-to/language.md), on `run`; the emails of `send` and of readers' alerts read the variable. Default: `en` |
| `--store URL` | `YAMLBOARD_STORE` | The PostgreSQL [storage](../how-to/storage.md), on `run`, `store`, `send` and `alert` (for the [alerts readers set](../how-to/reader-alerts.md)): each person's reports reopen as they left them |
| `--store-keep DAYS` | `YAMLBOARD_STORE_KEEP` | How long the storage keeps someone who no longer opens the board (default 365) |
| `--metrics [HOST:]PORT` | `YAMLBOARD_METRICS` | Serves [Prometheus metrics](../how-to/metrics.md) on this port, on `run`: without sign-in, on this machine only unless HOST says otherwise (default: none) |
| `--hints [HOST:]PORT` | `YAMLBOARD_HINTS` | On `run`: lets the job that publishes data [ask for a look now](../how-to/cache.md#let-the-job-that-loads-the-data-call), with the token of `YAMLBOARD_HINT_TOKEN`. On this machine only unless HOST says otherwise (default: none) |
| `--propose URL` | `YAMLBOARD_PROPOSE_TOKEN`: the token | On `run`: people [propose changes to reports](../how-to/propose.md) from the board, as pull or merge requests on this repository. `--propose-branch`, `--propose-folder` and `--propose-service` say more of it |
| `--history` | | On `run`: readers see [who changed each report](../how-to/report-history.md), from the folder's Git history or the one in a deployed copy |
| `--copy-outage SECONDS` | `YAMLBOARD_COPY_OUTAGE` | On `run` with a [deployed copy](../how-to/deploy.md#the-board): how long the board goes on when the storage does not answer (default 3600; `0`: not at all) |
| `--datasources FILE` | | Default: `datasources.yml` in the reports folder |
| | `YAMLBOARD_CASES` | Where `fetch` keeps its cases (default `~/yamlboard-cases`) |
| `--server.address`, `--theme.*`, … | `STREAMLIT_*` | Streamlit's own options, passed through by `run` and `dev` |

`dev` and a `run` without a folder listen on `localhost` unless `--server.address` says otherwise, with a warning:
whoever reaches them runs SQL. `run FOLDER` listens on every address of the machine. Without an `access.yml`, it says so when it
starts: add `--server.address localhost` to keep the board to this machine, or ask for a [sign-in](../concepts/sign-in.md).
