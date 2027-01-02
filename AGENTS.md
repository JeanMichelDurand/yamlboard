# AGENTS.md

Instructions for coding agents (Codex, Copilot, Cursor, Claude Code, …) working on yamlboard. People start with
[README.md](README.md); this file holds what an agent needs on top of it to change the code safely.

## What it is

A report is a YAML file: a SQL query and, per result column, what a reader may do with it (filter, group on rows or
columns, bucket by time, aggregate). `yamlboard run DIR` serves those reports as a Streamlit board, `yamlboard dev`
is the app that drafts them from a database or a file, `yamlboard lite` writes the dev app's file side as a static
site run in the browser (stlite + DuckDB-WASM). DuckDB, PostgreSQL, Snowflake, Databricks SQL, BigQuery, SQL Server/Azure SQL, Oracle, MariaDB/MySQL, Amazon Redshift, ClickHouse, Trino and SQLite datasources.

## Commands

```bash
uv sync                                   # the project's own .venv (Python 3.10+; CI runs 3.10, 3.13 and 3.14)
uv run pytest -n 4                        # ~90 s, DuckDB and SQLite, in 4 processes (no -n for a few tests); tests marked db("postgres"…) skip without their URL
                                          # (YAMLBOARD_TEST_PG_URL, _MARIADB_URL, _ORACLE_URL, _CLICKHOUSE_URL, _TRINO_URL, _SNOWFLAKE_URL, _NEO4J_URL,
                                          # _ARANGODB_URL, _S3_URL, _AZURE_URL, _GCS_URL: docs/development.md)
uvx ruff@0.16.10 check src tests packaging examples   # the lint CI runs, pinned: a newer ruff adds rules
uv run yamlboard run examples/reports     # the board on the examples
uv run yamlboard dev --file data.csv      # the dev app on a file (or --url for a database)
uv run yamlboard lite site && python -m http.server -d site 8000   # lite, served locally
uv run --group docs mkdocs build --strict  # the docs site into site/docs/ (CI's docs job); mkdocs serve previews it
```

Run the tests and the lint before calling a change done. CI (`.github/workflows/ci.yml`) also runs
`yamlboard validate examples/reports`, the tests on DuckDB 1.x and 2.x, and the `db` tests on PostgreSQL, MariaDB and
Oracle containers; `nightly.yml` runs Snowflake's when its secret is set. A test that needs a server gets
`@pytest.mark.db(name)` (`tests/conftest.py`), never its own skip.

## Where things are

| Path | What it does |
|---|---|
| `src/yamlboard/schema.py` | The report YAML schema (pydantic): fields, permissions, view, map, graph |
| `src/yamlboard/names.py` | File names, database names and the default colours that a command needs before it loads what reads them |
| `src/yamlboard/snippets.py` | `{{ snippet('name') }}` in a report's SQL, expanded when the report loads; where `sources: shared` reads its sources (`schema.shared_sources`) |
| `src/yamlboard/query.py` | A report plus a reader's choices → SQL. Every value is a bound parameter |
| `src/yamlboard/choices.py` | The list a parameter's or a filter's value is picked from (`choices`), searched in the database: read as a small report, so its statements are `query.py`'s. Pure |
| `src/yamlboard/explore.py` | The statements of a report with `explore` (`docs/design/explore.md`): the bars, the rows, the rows before and after one. All of them go through `Look._begin`, which refuses a period that is too long, and through `opened`, the one place that says which columns may be filtered. Rows are read on from the last one's time and key: `Dialect.blur` says how far the database's time can be from Python's, and the statement then asks for the row's own. Pure |
| `src/yamlboard/explore_view.py` | The Explore page, drawn by `report_view.show` in place of the report's own: the period, which stays as it was chosen (`explore_ends`), and the rows, a fragment that keeps where each page was read on from. Every query goes through `explore.Look` |
| `src/yamlboard/choice_box.py` | The box that searches such a list, a filter's or a parameter's (whose ticks wait for the form's *Run*): a fragment, its ticks, the labels of what is chosen. Its searches go through `board.search`, never `fetch`: a cache and a time limit of their own, and the text typed out of the log (`query.SEARCH_BIND`) |
| `src/yamlboard/on_request.py` | A report with `run: on_request`: the request, which is the session's and never in an address or a file; the page before it, *Cancel*; what the session was shown, which new data does not take away. Its results are in `board.KEPT`, which can be asked without running (`board._on_request`). `report_view` reads such a report through `Page.fetch` only, a dashboard's page with a `Chart`'s `Ask`: both may raise `NotRun` |
| `src/yamlboard/running.py` | Who waits for which result, so that a statement nobody waits for is cancelled (`docs/design/search-and-request.md`): a click leaves its slot with `running.cancel`, never the statement; `running.watched` leaves it when the page is rerun or its tab closed, which `board.waited` reads from Streamlit. What the board asks a database for a page goes through `board.waited`. Pure |
| `src/yamlboard/dialects.py` | The SQL fragments that differ between databases: a new database is one class here |
| `src/yamlboard/refs.py` | `${VAR}` and `${file:/path}`: the one place that reads them; a new use goes through it, or the value is not redacted |
| `src/yamlboard/yaml_text.py` | Reads the YAML that people write: `load`, whose error gives the reason and the line and quotes nothing of the file. A file that is loaded to be used, or whose error is shown, goes through it |
| `src/yamlboard/engine.py` | Datasources, running statements (always rolled back), the run log |
| `src/yamlboard/sources.py` | Reports with `sources:`: loads each one's rows, typed and limited, into the DuckDB that joins them; `engine_at(query.place(…))` is how a page or a command gets its engine (`docs/design/sources.md`). Rows are kept for the slot of `board.cache_key`, or under the versions of the data (`query.Under`); server-only |
| `src/yamlboard/version_query.py`, `results.py` | How a version is asked of the database (not in the run log, no row in an error); the store of the results kept under one, in bytes, which tells `running` who waits for each of its runs. `board._reused` chooses between it and Streamlit's cache: what a page asks of a database goes through it, or the two disagree on who waits |
| `src/yamlboard/prepare.py` | The pages read ahead when new data is there (`prepare` in `board.yml`): what each one asks when it opens, and when it is read (`Rounds`, a thread a datasource; `board.start_preparing`, by the command or the first page). A change to what a page asks as it opens goes there too: `tests/test_prepare.py` opens prepared pages and counts what they still ask. No Streamlit; server-only |
| `src/yamlboard/versions.py` | The version of the data, a small query looked at every few seconds (`docs/design/fresh-data.md`): a number, or None when no recent look confirms it. Take it before the query whose result is kept under it, never after. No Streamlit, no database; server-only |
| `src/yamlboard/hints.py` | `run --hints`: `POST /look` with a token, on a port of its own. Nothing of the call is read but the token, and nothing is imported while it answers; standard library only |
| `src/yamlboard/rest.py` | The HTTP client of API datasources (`api:` in `datasources.yml`, a source's `request:`): sign-in, values encoded in the request, paging, limits, secrets kept out of errors. Knows nothing of reports; standard library only |
| `src/yamlboard/flux.py` | InfluxDB 2 for `rest.py`: a Flux query's values as syntax-tree literals (never text), and annotated CSV as rows |
| `src/yamlboard/neo4j.py` | What a `cypher` request sends to Neo4j's Query API and how its typed answer becomes rows; `rest.py` calls it. Pure |
| `src/yamlboard/arangodb.py` | The same for an `aql` request: the read-only transaction, the batches; `rest._Pages._batches` runs them. Pure |
| `src/yamlboard/report_view.py` | The board's report page: controls, chart, pivot, detail. Shared by the dev app and lite through `source.py` |
| `src/yamlboard/charts.py`, `maps.py`, `graphs.py`, `gantt.py`, `sort_table.py` | The views (Altair, MapLibre, Graphviz, Altair, a CCv2 table) |
| `src/yamlboard/dashboard_editor.py`, `drafts.py` | The drag-and-drop editor of a dashboard's grid (a CCv2 component; browser tests: `YAMLBOARD_TEST_BROWSER=chromium`, the `browser` group); the dashboard being edited: opened, saved, sent from a report |
| `src/yamlboard/kpi.py` | KPI cards (`chart: kpi`): the period before, its statement, the change; drawn by neither chart engine |
| `src/yamlboard/html_file.py`, `html_report.py`, `html_dashboard.py`, `vega/` | The HTML export: the file (its escaping, its policy; its look is `theme.look`'s; knows no report), a chart's figures as a card, a dashboard's page, and the library it carries. Every text goes through `_esc` or `_json`; server-only |
| `src/yamlboard/links.py` | A field's `link`: the address of another report filtered on the row's values, or none when it would not filter on exactly them; what `validate` refuses |
| `src/yamlboard/chart_engine.py`, `charts_plotly.py` | The engine that draws the charts (`--charts`): pages call `chart_engine.show`; Plotly's version of `charts.build` and `gantt.build`. A change to one engine goes to the other, or to the table of `docs/how-to/plotly.md` |
| `src/yamlboard/chart_table.py` | The *Table* icon of a chart: its numbers as an HTML table, for a reader who does not see it. A button that shows an icon alone takes its label from `ui.icon(icon, name)` |
| `src/yamlboard/theme.py` | `theme.yml`: the logo and the colours of the pages (Streamlit's options) and of the charts, light and dark; the contrast warnings. A chart takes its colours from `theme.series()`, never a constant. `theme.look(theme, mode)` gives a side as plain values to what is not a page (an email, an exported page) |
| `src/yamlboard/theme_check.py` | The page of `yamlboard theme`: a theme on every component, on made-up data; server-only |
| `src/yamlboard/formats.py` | How a number and a day are written (`numbers`, `dates`): `formats.of(report)` where it is shown, never before. A day stays ISO text inside, the key of colours, clicks and order; `charts._written` and `charts_plotly._written` change what a finished chart shows. A new figure on screen goes through it |
| `src/yamlboard/region.py` | `board.yml`: the board's regional settings, its formats and the first day of its week, which changes totals. Each report carries it (`Report.first_day`, set by `parse_report`): give it to every `times` function and `Dialect.bucket` that takes one. A dialect cuts another week than Monday's only once `moved` was run on the database (`first_days`, `tests/test_region.py`) (`docs/design/region.md`) |
| `src/yamlboard/times.py` | Dates and times, UTC inside; the clock of a board's zone (`wall`, `utc`, `shifts`), written in the SQL by `Dialect.bucket`. A field and a parameter know their zone (`FieldDef.zone`, None for `local_time`): use `field.now()`, `field.period()`, `times.today(report.time_zone)`, never a bare `today()` or `now()`; a period that ends now takes `times.period_now`, which a page of a report with a version holds still (`Source.clock`); to show one, `times.wall`, `report_view.by_clock`, `export.on_clock`, and `times.place(zone)` for its name. A period of a day or longer is named by its local day, an hour by its instant (`docs/design/time-zone.md`) |
| `src/yamlboard/i18n.py`, `locales/` | The board's own words in the reader's language, by their English: `tr("Text {name}", name=…)`, `trn(one, many, n)`; `mark` a text of a table made at import and `known` it where it is shown; `t("Text")` in a component's script, given `words(JS)`. A new text needs its line in `locales/fr.yml`: `tests/test_i18n.py` names it. A key, a stored value, a download's column and a log stay in English (`charts.measure_key` beside `measure_label`). A report's own texts: `board.workspace` gives each reader the reports as `Report.told(language)` makes them, so a page reads `report.title` as before; what is written to a file, a key or a column takes `report.own` |
| `src/yamlboard/alerts.py`, `channels.py`, `senders/` | `yamlboard alert`: conditions, state, `channels.yml` and the sender interface (`docs/design/alerts-delivery.md`); server-only |
| `src/yamlboard/metrics.py` | `run --metrics`: counters per report and datasource, in Prometheus' text, on a port of their own. A label is a name of the reports folder, never a reader's name or value |
| `src/yamlboard/mailings.py`, `mailings_pg.py`, `mailing_form.py`, `send_cmd.py`, `dashboard_figures.py`, `dashboard_mail.py` | Dashboards sent by email: when, to whom and with whose rights (pure); their table; the board's form; `yamlboard send`; a dashboard's figures with no browser; the message (`docs/design/send-dashboards.md`) |
| `src/yamlboard/reader_alerts.py`, `reader_alerts_pg.py`, `reader_alerts_form.py`, `reader_alerts_run.py` | Alerts a reader sets for themselves: the document and its message (pure), its table, the board's form, their part of `yamlboard alert` (`docs/design/reader-alerts.md`) |
| `src/yamlboard/strict.py` | `validate --strict`: a report's unknown keys, from the JSON Schema's model; what a dashboard would leave out, from `dashboards.plan`. A new key of a dashboard cell's view goes in `settings.KEYS` |
| `src/yamlboard/said.py`, `answers.py` | A mistake's text that knows its key and what it takes (`Said`), given by whatever refuses a file; `--format json` of `validate`, `check` and `test`, whose document is a contract (`python -m yamlboard.answers docs/schema/answer.json`). A new refusal is raised with a `Said`; one that can quote a cell, a name or a number of the data gives a `bare` text without it. A database's error is one of the sentences of `engine._KINDS`, never its own words |
| `src/yamlboard/mcp_server.py` | `yamlboard mcp`: the tools an author's assistant calls (`Folder`), and the MCP library's server around them. No tool returns a row, a value or a secret, saves a file, or reads out of the folder; only with `--database` does a saved report run, through `cli._check` |
| `src/yamlboard/one_statement.py` | Whether a report's SQL is one query that stays in the parentheses it is placed in, read as each database reads it, in each way its settings allow: what is `certain` is refused by `check`, `test` and `yamlboard mcp`; the rest is a warning, which `mcp` refuses to run. Pure |
| `src/yamlboard/deploy.py`, `bundle.py`, `places.py` | `yamlboard deploy`: the folder of a commit, checked, as one zip; what a zip may hold (pure); reading and replacing it in S3, Azure, Google Cloud or a database, and what each error means (`docs/design/deploy.md`); server-only |
| `src/yamlboard/deployed.py` | The board on that copy: a directory a version, the next one, when nothing is shown. `board.settle` keeps a page run on one version: a page or a cache takes its folder from `board.reports_dir()`, never from the environment |
| `src/yamlboard/audit.py` | The audit trail (`--audit`), JSON lines whose keys are a contract; the board writes it through `board.audited` |
| `src/yamlboard/access.py` | `access.yml`: who signs in (Streamlit OIDC, `board.gate`) and which reports each reader sees |
| `src/yamlboard/embed_token.py`, `embedding.py` | A board framed by another application (`docs/design/embedding.md`): its signed token, checked (pure); a frame's session, who and until when. `board.held_rights` is the one place that says what a reader holds |
| `src/yamlboard/serve.py`, `board_pages/embed.py` | What `yamlboard run` starts in place of `app.py` when `access.yml` has `embed`: the same board and its `frame-ancestors` header; the report's page in a frame. `tests/test_embedding_browser.py` tries them in a real one |
| `src/yamlboard/dashboards.py`, `board_pages/` | Dashboards (JSON), and the board's two pages |
| `src/yamlboard/editing.py` | `yamlboard run --edit`: reads and writes a file of the reports folder, atomic, over the version read only. Every write of the board goes through `save` |
| `src/yamlboard/report_editor.py`, `report_forms.py`, `yaml_edit.py` | *Edit* and *New report* of `run --edit`: the dialog; what its forms write and the tab a mistake belongs to; a YAML text changed in place, its comments kept. The last two know no Streamlit |
| `src/yamlboard/discover.py`, `files.py` | The dev app's library side: browse a database, read files, draft a report |
| `src/yamlboard/history.py`, `history_dialog.py` | *History* on a report's page (`run --history`, or `--edit`): `history.of` reads it from the folder's Git history, or in a deployed copy from what came with it, by the report's `id`, never with `--follow`; the dialog |
| `src/yamlboard/forge.py`, `propose.py`, `propose_dialog.py` | *Propose a change* (`run --propose`, `docs/design/propose.md`): GitHub's and GitLab's calls, which write to branches of the board's own only; what may be proposed and the request's words (pure); who may, and what the report editor and the Dashboards page call. On a board with access rules no draft's SQL runs. `tests/fake_forge.py` stands for both services: never call the real ones in a test |
| `src/yamlboard/changes.py`, `comment.py` | `yamlboard changes`: what a branch changes in the reports, in Markdown, read from Git's objects only (a link of a pull request is never followed); `--post` puts it in one comment of the request. Whatever comes from the branch goes through `code` or `block` |
| `src/yamlboard/json_edit.py` | A JSON text changed in place, what is equal kept as written: a proposed dashboard changes only its own lines (`yaml_edit` is the same for YAML) |
| `src/yamlboard/unsaved.py` | What the report and dashboard editors have not saved, over a reload: in this process's memory, found by a key the browser's tab keeps and by who signed in. No rows; `board._sign_out` deletes it |
| `src/yamlboard/connections.py`, `datasource_form.py` | *Datasources* of `run --edit` and *Fill in the fields* of the dev app: each database's fields and the URL they make (pure), the screen. No password is asked for or written; `engine.check_connection` is the test, which only an author may run. A new database takes its `Kind` there |
| `src/yamlboard/init_cmd.py` | `yamlboard init`: the files of a new project, as texts in the module |
| `src/yamlboard/assistant.py`, `skills/yamlboard/` | `yamlboard assistant`: the instructions for users' AI assistants, one text for every tool, and the folder each reads. A change to a command, a key or an error message they name changes them too: `tests/test_assistant.py` runs their commands and examples. `references/migrate*.md` are also pages of the docs: `packaging/migration_pages.py` writes these, never by hand |
| `src/yamlboard/import_cmd.py` | `yamlboard import`: Metabase's and Redash's saved SQL to report drafts |
| `src/yamlboard/compare.py`, `compare_cmd.py` | `yamlboard compare`: the old tool's file read as it was written and its rows paired with the report's (pure); the command. What can be read two ways is asked, what was not compared is said, and no value goes to a log |
| `src/yamlboard/dbt.py` | `yamlboard dbt`: draft reports from a dbt `manifest.json` |
| `src/yamlboard/dev.py`, `dev_pages/`, `dev_state.py` | The dev app |
| `src/yamlboard/lite/` | yamlboard lite: `build.py` writes the site, `duck.py` bridges Python to DuckDB-WASM |
| `src/yamlboard/fetch.py`, `pull_script.py`, `cases.py` | `yamlboard fetch`: production logs over SSH, kept 24 h |
| `tests/` | One `test_<module>.py` per module; `conftest.py` builds a temporary DuckDB warehouse |
| `examples/reports/` | Example reports, datasources and dashboards; CI validates them (and `examples/rls/`, row-level security; `examples/sources/`, several datasources joined; `examples/api/`, REST and GraphQL, placeholders that are only validated) |
| `examples/project-activity/` | The report pack of a project leader (four reports, a dashboard, alerts) on made-up data in `snippets/`; `tests/test_project_activity.py` checks its figures and runs `docs/how-to/project-activity.md`'s joined report |
| `examples/work/` | The project and support pack: 13 reports and two apart, two dashboards that read a standard model (`snippets/`, `sources: shared`) whatever the tool; `tests/test_work_pack.py` checks its figures and what each report does without the optional columns |
| `examples/work-adapters/` | One folder per tool, copied over the pack: its data turned into the model. `tests/test_work_adapters.py` holds each to the sample's columns and types, on made-up data |
| `examples/dbt-runs/` | The report pack on dbt runs, on made-up data in `snippets/`; `from_dbt/` reads dbt's own files. `tests/test_dbt_runs.py` runs it on `tests/fixtures/dbt`, the files of a real dbt 1.12, cut down |
| `examples/warehouse-costs/` | The report pack on warehouse costs, on made-up data; `snippets/sources-*.yml.example` read Snowflake, BigQuery and Databricks. `tests/test_warehouse_costs.py` runs these on stand-in tables, translated by sqlglot |
| `examples/dba/` | The DBA report pack, a folder per database with its `setup.sql` (the account and its grants); `tests/test_dba_pack.py` runs each report with that account on made-up situations. A report must not wait for a table's lock, nor read a user table |
| `examples/usage/` | The usage pack: which reports are read, from the run log, read as text by DuckDB. `tests/test_usage_pack.py` runs it on logs the board, an export and a sending write, against `logs.read`: a change to the log's lines (`logs.py`, `engine.py`) may need one there |
| `examples/explore/` | A made-up log with `explore`, whose SQL makes only the lines of the period; CI runs `check` on it, which runs the page's queries |
| `examples/gallery/` | The example packs of yamlboard lite's start page (data file, `report.yml`, `README.md` with source and licence each); `index.json` lists them, `lite/gallery.py` reads them, `tests/test_lite.py` runs each on its data |
| `examples/streamlit-cloud/` | The entry file, requirements and options that put a demo on Streamlit Community Cloud, with copies of four example reports as they were in the version it pins; `tests/test_streamlit_cloud.py` runs it |
| `docs/blog/`, `packaging/blog_feed.py` | The blog (Material's plugin) and the MkDocs hook that writes its RSS feed. An article says on what version it was run, and is not brought up to date |
| `src/yamlboard/first_screen.py` | A dashboard's charts drawn a screen at a time, those the reader sees first, and the window's height, which the browser says (`docs/design/first-paint.md`) |
| `src/yamlboard/listening.py` | The server of `run` and `dev`, set up before Streamlit runs it: small answers sent at once (`TCP_NODELAY`), and Streamlit's files compressed (`compressed.py`). `cli` starts Streamlit through `python -m yamlboard streamlit`, which calls it |
| `docs/design/` | One page per design decided before it was built (`row-level-security.md`); `adr/`: one page per decision on yamlboard as a whole |
| `examples/ci/` | Templates for users' CI (GitHub Actions, GitLab) running `yamlboard validate` and `yamlboard check` on a staging database |
| `action.yml`, `.github/workflows/action.yml` | The yamlboard GitHub Action (composite: validate, check, `--format github` annotations) and the workflow that runs it on `examples/` |
| `packaging/`, `.github/workflows/release.yml` | Standalone executables (PyInstaller), the release and the PyPI upload |
| `packaging/make_packages.py`, `packaging/schemastore/`, `packaging/README.md`, `packaging/awesome-lists.md` | The conda-forge recipe and the winget manifests of a release, filled in, SchemaStore's entry, the entries for the "awesome" lists, and what a maintainer does with them; nothing is submitted |
| `docs/`, `mkdocs.yml` | The documentation site (MkDocs Material), published by lite.yml under `docs/` of the lite site |
| `src/yamlboard/reference.py` | Writes `docs/reference/report-yaml.md` from the schema's field descriptions; `tests/test_reference.py` fails on drift |
| `Dockerfile`, `.dockerignore` | The board's container image; release.yml's `docker` job pushes it to ghcr.io (off until `DOCKER_PUBLISH`). `tests/test_docker.py` keeps its extras in step |

## Rules

- **The YAML is the contract.** The board offers only what a field allows, and `query.py` refuses anything else
  even when called directly. A new reader feature goes through the schema and the query builder, never around them.
- **Never put a value into SQL text.** Values are bound (`:name`); identifiers go through the dialect's `quote`/`ref`.
  `files.literal` is only for paths and patterns the developer typed in the dev app, never for a reader's input.
- **Everything runs in the database.** Only an aggregated result or one page of rows comes back: no `SELECT *`
  loaded into pandas to filter there.
- **`run` and `dev` wait light.** The command stays in memory as long as its app: `cli.py`, `store_cmd.py` and `times.py` import
  nothing heavy at module level, and a command imports what it alone needs (`tests/test_light_run.py`).
- **What a person picks is what they get.** Never draw, filter or save something else in silence, even when the choice makes
  little sense: do it and warn above it, or refuse and say why in its place. A control that changes nothing is a bug.
  `tests/test_every_choice_shows.py` picks each chart type with each kind of measure.
- **UTC inside** (`times.py`): ISO-8601 in and out, naive datetimes are UTC.
- **Pure modules stay pure.** `schema`, `query`, `dialects`, `discover`, `files`, `dbt`, `dashboards`, `settings`, `charts`
  import no Streamlit at module level and are tested without it. Streamlit code lives in the pages and `report_view`.
- **Lite has no Python DuckDB and no real pyarrow.** Code that lite imports (everything outside `build.SERVER_ONLY`)
  must not import `duckdb`, nor need `st.data_editor` or Arrow. Results travel as JS arrays (`lite/duck.py`).
- **The dev app listens on localhost** unless told otherwise: whoever reaches it runs SQL. Keep that default.
- **Numbers in comments are measured.** A limit or a threshold cites the measurement behind it (what, where, when),
  as `report_view.EAGER_XLSX_CELLS` and `files.csv_options` do. Measure before and after a performance change.
- **Docs follow the code.** A user-visible change updates the page of `docs/` that describes it in the same commit
  (README.md only for what it still holds: install, the quickstart, the pointers). A new key of the report schema or
  of `access.yml` takes a `Field(description=...)`; then `uv run python -m yamlboard.reference
  docs/reference/report-yaml.md`.
- **Dependencies** go in `pyproject.toml`, then `uv lock`. A new runtime dependency also needs a place in lite's
  `build.REQUIREMENTS` or a reason it stays server-side.

## Tests

- Streamlit pages are tested with `streamlit.testing.v1.AppTest` (see `tests/test_app.py`, `tests/test_dev.py`).
  AppTest cannot click a Vega chart, run a custom component's JS, or read the browser's local storage: say so when a
  change depends on them, and check it in a real browser (Playwright on `yamlboard run` / `yamlboard dev`).
- A bug fix comes with the test that failed before it.
- A Streamlit server keeps the modules it imported: restart it to see an edit.

## Gotchas found the hard way

- A fragment reruns without the page, so without `board.gate`: one that shows rows calls `source.recheck` first. AppTest
  always reruns the page: the `rerun_fragment` fixture reruns a fragment alone.
- A `download_button` data callable runs with no script context: `st.session_state` is empty there.
- Streamlit keeps the function given to a `download_button` after its reader left, and all it closes over: give it
  `ui.on_click`'s. `tests/test_sessions.py` opens each page and counts the sessions left; a new page goes in its `PAGES`.
- A URL-bound selectbox puts its label in the address, not its value. AppTest clears a selectbox only with
  `select_index(0)` on a None option.
- DuckDB reads `'\0'` as two characters; a NUL delimiter is `chr(0)`. `read_csv_auto` sniffs the file on every
  statement: the dev app and lite pin the dialect once (`files.dialect`, which also picks the encoding and the
  decimal comma). Lite's `duck.query` hands back a list of structs as text: sniff results are counted in SQL.
- duckdb-engine pools an in-memory DuckDB per thread, five at most, and closes the oldest while in use:
  `engine_for` gives it a `QueuePool` (dashboard cells run in threads).
- DuckDB 2 (installed by CI on Python 3.12+) has no `fetchone()` on a relation: use `fetchall()`.
- Streamlit's Vega-Lite draws no time-axis label at epoch-millisecond tick values: send ISO strings.
- `pkill -f` with a pattern that matches your own shell kills it: stop a server by its pid.

## Releases

Before a release, somebody uses the demo of yamlboard lite as a reader does, without reading the code: every chart type, split,
measure and filter of a report and a dashboard, looking at what changes on the screen.

Set `version` in `pyproject.toml` and `__version__` in `src/yamlboard/__init__.py`, `uv lock`, date its section in
`CHANGELOG.md` and bring the pins of README, `action.yml`, `docs/` and `examples/` to it (`tests/test_docs.py` names those left behind), merge to `main`, push a
tag `v<version>`. `release.yml` checks the tag, builds the wheel, the sdist and the executables, makes the GitHub
release and uploads to PyPI (trusted publishing); once the repository variable `DOCKER_PUBLISH` is `true`, it also
pushes the image to ghcr.io. Agents prepare the commit; a maintainer pushes and tags.
