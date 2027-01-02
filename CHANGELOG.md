# Changelog

## 1.19.0 (2027-01-02)

### Added
- **A page to look for rows in a large table: a log, the steps of an order.** With `explore` in a report, a reader chooses a period to the minute, types a text, and sees how many rows there are in time, then
  the rows, the newest first, 100 at a time. Nobody writes SQL, and each query is stopped after 10 seconds, unless the report says another time. To keep a value, to open a row in full and to share the
  search in the address are not there yet. `validate` and `check` test such a report: `check` runs its queries, and refuses one whose `sql` does not limit its rows to the period. See `docs/how-to/explore.md`.
- An `explore` that an older report holds for its own use is still ignored, and `validate` warns, unless it has a `time`, a `key` or a `longest`: it is then read as the new one, and refused if it does not fit.
- **An example with a hierarchy table**, where each row holds the id of the row above it: a company's units, drawn as a tree by the Graph view, each with the
  people of its whole branch. It runs anywhere: `examples/reports/organization.yml`.

### Fixed
- **The chart you pick is the chart you get.** Since 1.12, a stacked, 100% or area chart, a pie or a donut of an average, a distinct
  count, a minimum, a maximum or a median was drawn as plain columns, bars or lines, with a small line under it. It is now drawn as picked, on the Reports page,
  in dashboards, files and emails, with a warning above it where the sum of its parts is not a real total. See `docs/how-to/aggregations.md`.
- A stacked or 100% chart picked with no split looked as if nothing had happened: the page says to pick a field in *Split by*. It
  also says when the split has only one value.
- A log scale on stacked columns or bars, or on an area, gave an empty chart. They are drawn on a linear scale, and the page says so.
- Two measures with long names left a column, line or area chart no height: a flat line, and nothing else. The title of their axis is now cut to half the chart's height.
- A pie or a 100% chart of numbers below zero has a warning: a share of them means nothing.
- In a stack of more than eight values, those drawn in grey are together at its end. They were scattered between the coloured ones.

## 1.18.0 (2027-01-02)

### Added
- **The cache follows the data.** `version` in `datasources.yml`, or in a report, is a small query whose answer changes when the data does. The board asks it every
  few seconds, and reads a report again when the answer changes, not when a time is over. The page says how old the data is. Lists that are searched follow it too. If the query fails, the
  reports are kept by time, as before. Reports without a `version` do not change. In a report that joins several datasources, each source can have its own. Tried on
  DuckDB, PostgreSQL and MariaDB. **Update every board before you write it in `datasources.yml`**: older versions refuse the file. On a page whose
  report has a version, a period that ends now (*last hour*) ends at the same minute for 10 minutes, and the page shows which. See `docs/how-to/cache.md`.
- **The job that loads the data can tell the board to look now.** `yamlboard run --hints 9465` opens a port of its own, off by default and on this machine only,
  where a call with a token makes the board ask for the version at once. It carries no data. See `docs/how-to/cache.md`.
- **Chosen pages ready before anybody opens them.** `prepare` in `board.yml` lists dashboards and reports that the board reads when it starts and as soon as
  new data is there. They then open with no query. The readers' queries go first, those of reports that join several datasources too. Not yet for reports that use a reader's values, nor for a report that joins several
  datasources when one of its sources has no version. In the run log, `prepared=yes` marks these queries, and the usage pack does not count them as readings.
  `YAMLBOARD_RESULTS_MB` sets the memory of the results kept under a version, 64 by default. See `docs/how-to/cache.md`.
- **A report that runs on request.** `run: on_request` in its YAML: it opens without a query, with its parameters and filters, and a *Run* button, for a query
  that is slow or billed. *Cancel* stops it on PostgreSQL, DuckDB and SQLite. A change of a parameter, the period or a filter brings the button back. On a dashboard, its chart has its
  own *Run*, and the others do not wait for it. A `run` of an older report that holds something else is still ignored, and `validate` warns. See `docs/how-to/run-on-request.md`.
- **A query that nobody waits for any more is stopped** on PostgreSQL, DuckDB and SQLite: about 2 seconds after its reader asks for something else, or closes the tab.
  Until now it went on to its end. One that another reader waits for goes on. Such a query is `cancelled` in `yamlboard log`, in the metrics' `outcome`, and as a reason of the audit trail's `read` `failed`: **an alert
  on `outcome!="ok"` should leave it out**.
- **A filter on a long list is searched as the reader types.** `choices` on a field: a few letters find its values among millions, by a name or
  by the start of an id, with other columns beside. The search runs in the database, with the reader's row rights. It starts on Enter on Streamlit
  before 1.64 and in yamlboard lite. Someone who types fast costs the database up to
  3.6 searches a word. The metrics count these searches apart, in `yamlboard_searches_total`. `validate`, `check`, `test` and `yamlboard mcp` check the list, and `yamlboard changes` tells it as something people
  can read. See `docs/how-to/search-a-long-list.md`, which has the indexes to create on PostgreSQL.
- **A parameter's value is searched in the same way**, for a query that needs it, with `choices` and a `sql` of its own. `multiple: true` takes several:
  the SQL writes `IN (:name)`, each value is bound apart, and the parameter is `required`. What is ticked applies with *Run*. In an address and with
  `-p`, several are a JSON list.
- A `choices` of an older report that holds something else is still ignored, and so is a `multiple` without `choices`; `validate` warns. An empty one, `choices: {}`, on a field that is `filterable`, a
  text or a whole number, is the new key: its filter now has the search box.

### Changed
- **On a dashboard, the charts on screen are drawn first.** With the results in the cache, the page sends the charts of one screen, leaves the browser
  80 ms to draw them, and goes on with those below. From the click that changes dashboard to the last chart **on screen**: 194 ms in place of 383 with
  10 charts of 5 series (95 openings in 100 within 214 ms, 434 before; the aim was 200), 355 in place of 823 with 10 charts of 100 series; the last one below comes at the same time with 10 charts, 34 ms later with
  20 (709 ms, 675 before). Only an opening goes so: on a dashboard that is open, a click or a change draws all the charts together, wherever its reader is on
  the page, and takes no longer than before. As soon as a result has to be waited for, all the charts are started at once, as before. The page asks the
  browser for the size of its window, and keeps it for the session. Medians of 7 to 100 openings, Chromium and the board on one machine (4 CPUs, Intel Xeon), one reader, Vega-Lite. How many
  readers one server holds on dashboards is now measured: `docs/reference/load.md`.
- **A dashboard's charts cost the server less**: 110 ms of its CPU in place of 180 to open one of 10 charts, with the results in the cache. The rows of a chart with its
  empty cells filled are kept as finished charts are, in the same 32 MB of memory, and found by the same: their content, the report and the
  settings; a period that ends now is filled again every quarter of an hour, or every minute in a chart by minute. What is not kept yet is filled in half the time. The figures are the same.
  Same machine, medians of 15 openings.
- **A chart split into more than eight values names the eight largest, and draws the others in grey.** With a hundred, the legend took nearly all the height, and each colour
  served a dozen values. Largest is by the sum of the absolute values shown. Every value given a colour, by the report or by a reader, keeps it and is named, past eight too; those
  that a reader sees named stay, each in its colour, while they are still shown. The figures do not change, and every name is in the tooltip and in the *Table*. With both
  chart engines, and in the HTML pages, which name the same as the screen, and the PDFs printed from them. To name another value, give it a colour.
- **Plotly's charts are kept too**, as Vega-Lite's are since 1.17.0, in the same 32 MB. To open a dashboard of 10 charts the server takes 110 ms of its CPU in
  place of 280, and 150 in place of 1,630 with 100 series a chart. That is the server's time: a reader sees these charts no sooner, as the browser still has Plotly
  to run. With 100 series, the last chart on screen comes after 2.9 s, where Vega-Lite takes 0.4. Medians of 8 openings, 4 before.
- **A first visit in a new browser is faster**, on a local connection: 724 ms in place of 1,416 to the first chart of a dashboard of
  one, and 1,068 in place of 1,765 with ten. Streamlit's server held back the end of each small file, for 44 ms: `yamlboard run` and
  `yamlboard dev` now send it at once (`TCP_NODELAY`). They also turn off Streamlit's magic, which rewrote our pages for a use they do not
  make of it; `--runner.magicEnabled=true`, its variable or Streamlit's `config.toml` turns it on again. Medians of 9 visits, 7 and 5 before, Chromium and
  the board on one machine (4 CPUs, Intel Xeon, Linux), Streamlit 1.64. Not measured over a real network, on Windows or on macOS. A board started with
  `streamlit run` keeps Streamlit's ways. See `docs/reference/load.md`.
- **Streamlit's scripts and styles are sent compressed**: a first visit loads 1.8 MiB in place of 5.25. On a network simulated at 20 Mbit/s with 40 ms of delay, it
  takes 1.8 s in place of 2.9. `yamlboard run` and `yamlboard dev` compress each file once and keep it in memory; a proxy that compresses leaves them as they
  are (tried with nginx).
- **The first reader after a start no longer waits for the board to load its libraries.** `yamlboard run` and `yamlboard dev` load them before they
  answer: that first visit, which also finds no file compressed yet, takes 0.9 s in place of 2.2, and the board answers, its health check too, after 1.2 s in place of 0.5. A board nobody
  has opened yet takes about 240 to 260 MiB in place of 70: see to a memory limit set close to that. Same machine, medians of 3 starts.

### Fixed
- A number of hundreds of digits in an address or a filter is refused like any wrong value. It gave an error page.
- `validate` says when the `cache` of a report that joins several datasources has no effect.
- A value or a name of the data is shown as it is written where it was replaced: `:material/delete:`, `:smile:`,
  `->` or `--` made a picture or another sign. A copied `->`, `--` or `>=` that stands between spaces holds a character that does not show, as a web address did already.
- PostgreSQL: a `prepare_threshold` in a datasource's address made every query fail. It is read now.
- **Changing page at once after the board opened could show an error in place of the page** (`st.session_state has no key "yb:local"`), when the browser's
  answer about the settings it keeps came after the change. Reloading the page was the way out.

## 1.17.0 (2027-01-02)

### Changed
- **A dashboard with many charts is drawn sooner.** A finished chart is kept in the server's memory and used again for up to an hour, 32 MB at most for
  all of them, and sent again while its rows, its report, its settings, the reader's language and the theme's colours are the same. Its rows
  are part of what it is found by: a reader with other rights, and so other rows, never gets it. Vega-Lite charts only, not yet Plotly's
  nor the Gantt charts. What is behind *This chart's settings* and *Table* is made once it is opened. Measured on one machine, one reader,
  in Chromium, from the click that changes dashboard to the last chart: 10 charts of 60 rows in 320 ms instead of 390, one chart in 94 ms instead of 107.

## 1.16.0 (2027-01-01)

### Added
- **What a pull request changes, in a comment.** `yamlboard changes DIR --from origin/main` says who may read each report now, what it reads,
  its fields and its SQL, and the reports and dashboards that change through a snippet or a view. The Action's `comment: true` puts it on the
  pull request, in a job that needs no database. No figure is shown. Tried on a server of our own, not on GitHub or GitLab. See
  `docs/how-to/changes.md`.
- **Propose a change from the board.** With `yamlboard run DIR --propose https://github.com/acme/bi`, an editor changes a report or a dashboard on
  its page, or makes a new dashboard, and the board opens a pull request on GitHub, or a merge request on GitLab. The main branch is never written to: the review stays. On a
  board with `access.yml`, no query is run from a draft, and people propose only on reports they may open; a dashboard
  keeps the charts they may not see, and says only how many. **With `--propose`,
  the `editor` and `admin` profiles of `access.yml`, until now for dashboards only, also read the whole file of the reports they may open and propose
  changes to it**: check who has them. The audit trail has a new event,
  `propose`, and a new key, `proposal`. Tried on a server of our own that imitates both services, not on the real ones. See
  `docs/how-to/propose.md`.
- **History of a report.** *History*, beside a report's title, says who changed it, when and why, from the Git history of its
  folder. Always there with `--edit`; for readers, start the board with `--history`: they then read the names and the messages of
  the report's commits. Email addresses are left out. See `docs/how-to/report-history.md`.
- **Reports deployed from Git.** `yamlboard deploy REPORTS ADDRESS`, and `deploy-to` in the GitHub Action, check the reports folder of
  the last commit and copy it whole, `access.yml` included, to S3, Azure, Google Cloud, PostgreSQL, MySQL, MariaDB, Oracle or SQL
  Server. `yamlboard run ADDRESS` reads that copy and takes a new version without a restart, reports and rights together.
  One report that does not pass `validate`, a password in the folder, a commit older than the one deployed: nothing changes.
  Tested on PostgreSQL 16, MariaDB and emulators of the three object storages; not on the real ones, on SQL Server or on Oracle 19c.
  *History* works there too, without Git. See `docs/how-to/deploy.md`.
- **The opening chart is chosen where you see it.** With `run --edit`, *Open on this chart* on a report's page makes the chart
  shown the one it opens on, after showing both. The *Chart* tab of the report editor has the pickers too, also for a new
  report. See `docs/how-to/edit-reports.md`.
- **A reload no longer loses your edits.** The report editor and the dashboard editor open again on what was not saved. The
  board keeps it in its memory for 12 hours; signing out deletes it. A change to a report or a dashboard that you propose
  (`run --propose`) is not kept.
- **Add a datasource on screen, and test it.** *Datasources*, in the sidebar of `run --edit`, asks for the fields of each
  database instead of one long URL, names the driver that is missing, tests the connection and adds the line to
  `datasources.yml`. The password stays in an environment variable or a file: the screen never asks for it, and never shows
  it. `yamlboard dev` has the same form, under *Fill in the fields*. See `docs/how-to/add-a-datasource.md`.
- **A link to a dashboard as you see it.** Its address holds the period, the grain and the filters picked, as a report's does. What the
  dashboard or the reader's rights do not allow is left out, with a notice. See `docs/how-to/share-a-link.md`.

### Changed
- **Limits on snippets.** One query takes at most 10,000 snippet calls, 50 of them one inside another, and 10,000,000 characters of snippets. A
  few lines of snippets that call each other could take all the memory. `yamlboard validate` names a report over a limit.
- **`yamlboard run --edit` runs one query only.** *Test the SQL* and *Save* refuse, without running it, SQL that holds several statements or closes
  a parenthesis that it did not open, as `yamlboard check` does.
- **An address where a command expects a folder or a file** is an error, exit code 2. `run` warned, and started an empty board.
- **`yamlboard validate` no longer prints an "ok" line for a report that uses a value of the reader that `access.yml` does not define**, or in a folder without `access.yml`. It
  printed the error and "ok" for the same report. With `--format json`, the report is no longer in `passed`. The error and the exit code are the same.
- A measure added to a chart that is split keeps the split: *Split the first measure* turns itself on. The reports' files
  and the saved views mean what they meant. When you change to a chart that takes no split (a pie, a donut, KPI cards), the page says why.
- **One word for one thing**, on reports, on dashboards and in their editors: *Measures* (it was also *Values*, *Calculations*), *Group by*,
  *Split by*, *Date step* (it was also *Grain*), *View*, *Title*, *Close* (it was also *Cancel*, *Discard changes*). Only the screens change: the
  files, the links and the saved views stay as they are.
- The report editor has the title and the description at its top. An empty title gives one message, beside its box.
- The *Fields* tab of the report editor says when the SQL changed and its columns were not read, or differ, and has the buttons
  that read them and match them.
- On a phone, a report's controls are two a line, and the chart starts higher.
- The address of the Reports page always names its report. The first of the list was left out, so the link opened another one once one came
  before it. An address that names a report that is not here says so, and opens the first.

### Fixed
- A link or a saved view whose filter has an infinite number (`1e999`) no longer stops the page: the filter is left out, with the notice. So is one with more than 1,000
  values, or with a whole number of more than 38 digits: the charts showed the database's error.
- On SQLite, a filter on a whole number of more than 64 bits says that the database could not run the report. It stopped the page.
- With Vega-Lite, a chart's legend wraps to a phone's width: the names past the edge were cut.

## 1.15.0 (2026-12-31)

### Added
- **Compare a migrated report with the one it replaces.** `yamlboard compare REPORT OLD` puts a report beside the old tool's CSV or
  Excel export, a SQL query or another report: the same rows and totals, or the list of differences. It says what it did not compare, and gives
  *not proved*, never *same*, when a side looks cut by a row limit. Exit code 0 (same), 1 (different), 2 (not compared) or 3 (not proved) for CI, and `--audit` as in
  `export`. The days and weeks are those of `board.yml`. See `docs/how-to/compare-reports.md`.
- **Guides to move from Power BI, Tableau, Superset, and an in-house Dash or Streamlit app**: what to collect, one question to one report, the filters,
  the charts and the rights, what does not carry over, the comparison, and turning the old tool off. The assistants' instructions
  (`yamlboard assistant`) have the same text. No tool translates DAX or Tableau's calculations: they are rewritten in SQL. See `docs/how-to/migrate.md`.
- **The way to the rows.** When *Detail* is under a chart, a link beside the views, *See the rows*, goes to it.
- **The missing driver, named.** A connection to a database whose driver is not installed says which extra to install, such as
  `pip install "yamlboard[postgres]"`. The quickstart lists the extra of each database.
- **Yesterday, This month, This year.** Three more periods, in reports, filters and dashboards, by the board's time zone:
  `yesterday`, `this_month` and `this_year`. They are whole: *This month* runs to its last day, and a KPI card compares it with the same
  part of the month before. What a report opens on does not change. See `docs/concepts/board.md`.
- **A filter changed in its place.** *Edit*, beside *Remove* in *Filters*, opens a filter on its values; *Apply* keeps them, and a bound you do
  not touch stays as it was, its time of day too. It had to be
  removed and added again.
- `--max-rows N`, or `YAMLBOARD_MAX_ROWS`, on `run`, `dev` and `export`: the most rows in a file of a report's rows. 100,000 by
  default, 1,000,000 at most. See `docs/how-to/export.md`.
- **Answers in JSON.** `validate`, `check` and `test` take `--format json`: one document with, for each problem, the file, the line, the
  key and what that key takes, so that a program or an AI assistant can correct the file. It holds no value of the data and no secret. Without it,
  they answer in sentences, as before. See `docs/reference/answer-json.md`.
- **An MCP server for whoever writes the reports.** `yamlboard mcp DIR` gives an AI assistant tools to list the reports, read the keys of a report
  file and check a draft. It returns no rows, stays in the folder and opens no port. It uses no database, unless you start it with `--database`:
  it can then run a saved report. Needs `pip install "yamlboard[mcp]"`. Claude Code connects to it; no other assistant was tried. See
  `docs/how-to/mcp.md`.
- The instructions for AI assistants (`yamlboard assistant`) use both. Run the command again to update yours.

### Changed
- Three periods have a name that says what they have always been, beside the new ones: `last_year` is *Last 12 months*, `last_month` is
  *One month to today* and `last_day` is *Since yesterday*. Their keys and their results are the same.
- A period says which dates it covers: beside its name in the filters and under a dashboard's charts, and in the box where a filter's
  period is picked.
- `yamlboard run FOLDER` says at start who can open the board, when it has no `access.yml` and is not limited to this machine. The
  address it listens on is the same as before.
- After a connection that fails, the dev app's sidebar shows one message: the reason, and what the pages still use.
- A report's error no longer starts with "Value error,". `yamlboard check` prints a database's error once, and `check` and `test` leave out
  SQLAlchemy's link.
- On a chart, Streamlit's own table and its CSV, whose columns were named `__measure` and `__value`, are gone: ours is behind the *Table* icon.
  On the Reports page, so is its second *Full screen*. The PNG stays.
- The detail and the *Table* of a chart show a time to the second, without `+00:00`. Files keep the exact value.
- In the dev app, *Draft the YAML* is beside *Run*, and runs the query when it has to. Streamlit's viewer toolbar takes the place of
  its developer one: *Deploy*, *Rerun* and *Clear cache* are gone. `STREAMLIT_CLIENT_TOOLBAR_MODE=developer` brings them back.
- A board without a `theme.yml`, started with `STREAMLIT_THEME_BASE=dark` or `--theme.base=dark`, looks different: it is dark, charts included. It
  stayed light, with the links of a dark page. A board that also sets its background keeps its colours.
- An empty filter of a dashboard that no chart's report allows any more is not shown to readers. The editor says why.
- **A report must be one query.** `yamlboard check` and `yamlboard test` exit 1 for a report whose SQL holds several statements or closes a
  parenthesis that it did not open, and do not run it. A `;` at the end is still accepted. Where the settings of the database decide how the
  SQL is read, as with a quote after a backslash, they warn. The board does not change. See `docs/how-to/ci.md`.

### Fixed
- A filter's value is shown as it is written, on the reports and the dashboards: one that holds `*`, `[` or `$` was read as formatting. A
  message that quotes a value makes no link of it.
- `yamlboard import redash` drafts a report that opens on the dates saved with a date range. It opened on the last 7 days, and `check` and
  `export` read these too. To keep the choice of periods, add `ranges` to the draft: the import prints the line.
- *Save* in the dev app makes the folder of the file when it is not there, inside the directory the app was started in. It
  failed with "No such file or directory".
- `yamlboard --help` no longer shows raw backquotes.
- A dashboard's address always has its name: `/dashboard` alone opened another one, once one came first in the list.
- A dashboard's chart that cannot take one of its filters says so under its title, *Dashboard filter not applied: Region*, and so does one that cannot
  take the period. Emails and HTML files say it too.
- A dashboard's period is no longer refused by, or put on, a date field with `exclude: true`.
- On a board that does not write files, the editor of a dashboard says on the page that there is no *Save*, and what to do.
- Where a required key is missing, the board and `validate` name the misspelt one: *unknown key titel: did you mean title?* It took `--strict`.
- **A download of the *Detail* had the page alone, 50 rows by default, without saying so.** It has every row that the parameters and
  the filters keep, with the columns shown and the page's sort, up to 100,000. Each choice says how many before the click: *CSV, 12,340 rows*;
  a cut file is *CSV, first 100,000 rows*, and its name ends in `-first-100000`. *This page* is still there, as a second choice. The rows are read on the click, with the reader's rights of that moment.
- `yamlboard export --view detail` stops at 100,000 rows, not 10,000. A larger result is still cut, with exit code 3.
- `yamlboard export --view detail` failed on a report with a column that the database cannot sort, such as PostgreSQL's `json`. It is left out
  of the sort, and a file that is cut says so.
- An Excel file takes far less memory to build: 13 MB for 100,000 rows of 15 columns, not 655, and 74 MB of the temporary folder meanwhile. A control character in a text, which an Excel
  file cannot hold, is left out: it made the download fail.
- *Filters* opened with the keyboard takes the focus: it was 26 times *Tab* away.

## 1.14.0 (2026-12-31)

### Added
- **HTML files.** `yamlboard export REPORT --format html`, and *HTML page* in a chart's *Download*, write one page with the
  chart, its tooltips and its numbers, that opens without the board or a network and prints to PDF. `--dashboard NAME`, and a
  button on a dashboard, write all its charts in one page. It has the board's theme, fonts included, its numbers, dates, currencies
  and time zone. A report that lists its `formats` offers it once `HTML` is in the list; one that lists none offers it now. See `docs/how-to/export.md`.
- **Neo4j as a datasource.** A source's `request` takes a `cypher` query and its `params`: the values travel apart from the
  query, with their type, and Neo4j is always asked for read access. Nodes, relationships, paths, dates and points have
  columns, and the Graph view draws the result. No driver to install. Tested on Neo4j Community 5.26 and 2026.11; not on Aura,
  Enterprise or a cluster. See `docs/how-to/neo4j.md`.
- **ArangoDB as a datasource.** The same with an `aql` query, which runs in a transaction that can only read: ArangoDB refuses
  what writes. Tested on ArangoDB 3.11 and 3.12; not on a cluster. See `docs/how-to/arangodb.md`.
- **More of your look.** `theme.yml` also takes your fonts, from files beside it (texts, headings, code, and the charts), how
  round the corners are, the colour of the borders, the maps' colour scale, the colours of good, warning and bad, and a text
  and a help link at the foot of the sidebar. Without these keys nothing changes. See `docs/how-to/theme.md`.
- **A page to check a theme.** `yamlboard theme FOLDER` shows every control, message, table and chart in the folder's theme, on
  made-up data, with the list of its contrasts. See `docs/how-to/theme.md`.
- **Numbers and dates written your way.** `numbers` and `dates` in `board.yml`, or its `region` (`fr-FR`, `de-DE`, `en-US`…), or in one
  report: charts, tables, cards, filters and dashboards sent by email. Downloads and addresses keep plain numbers and ISO dates. See
  `docs/how-to/region.md`.
- **The currency of an amount.** `currency: EUR` on a field puts its sign on its amounts, their sums and averages: `€1,234.50`, or
  `1 234,50 €` where the board writes it so (`region`, or `money` in `board.yml`). Nothing is converted. See `docs/how-to/region.md`.
- **The first day of the week.** A `board.yml` in the reports folder starts the weeks on Sunday or Saturday, by `region` (`en-US`) or
  by `first_day`: charts, exports, alerts and emails count them the same way. **It changes totals by week, `region` alone too.** Not
  yet on Snowflake, Databricks, BigQuery, SQL Server, Redshift, ClickHouse and Trino, which refuse it. Without the file nothing changes. See `docs/how-to/region.md`.
- **The time zone of a board.** `time_zone: America/New_York` in `board.yml` counts days, weeks, months and "today" there, in
  charts, filters, periods and alerts, also on the days the clocks change, and shows every time there, in Excel files too. Dashboards sent by email leave at
  an hour of the zone; those asked for before keep theirs in UTC. The storage's tables move to version 4, which an older version can still use. **It changes totals**, and a column that already holds
  local time must say so, `local_time: true`: read `docs/how-to/time-zone.md` first. `validate` and `check` name what to look at.
  Not yet on Snowflake, Databricks, BigQuery, SQL Server, Redshift, ClickHouse and Trino, which refuse it. Without the key nothing changes.
- **One report in several languages.** A report's `translations` hold its title, its description and its labels in English or in
  French: each reader sees those of the board's language, on the board, in emails and in HTML files. Links, saved views, rights
  and the columns of CSV, JSON and Excel files stay the same. `validate --strict` names the texts left out, and two
  reports with one title. See `docs/how-to/language.md`.
- **Emails with your brand.** Dashboards sent by email have the theme's colours, its footer and its logo, inside the message. A
  logo in SVG, which mail programs do not show, is replaced by the board's title. See `docs/how-to/send-dashboards.md`.
- Guide: a board for each client, each with its theme, its sign-in and its storage. See `docs/how-to/theme.md`.

### Changed
- A board in French writes its figures `1 234,56` and its days `31/12/2026`, where `board.yml` says nothing.
- Two reports with the same title are told apart by their `id` in the list, *Same (a)* and *Same (b)*. An old address that holds only
  that title opens the first of them; it opened the last.
- The *Separators* list has two more looks, `1.234,56` and `1'234.56`.

### Fixed
- The error of a YAML file that is not valid gives the reason, and the line when it is known, in one sentence.
- The link of an alert's message (`yamlboard alert`) opened the first report of the list when the report's title is not its `id`: it
  opens its report, by its `id`, whatever the titles of the others.
- The audit trail noted a refusal when a reader opened a report whose title is also a hidden report's.
- A dashboard's chart, on the board and in an email, left partial periods out (`hide_partial`) without saying so: it now says
  how many groups are hidden. The Dashboards page also says when a chart's empty cells are too many to be drawn.
- Two KPI cards whose measures have the same label had the same title, on the board and in an emailed dashboard: each now has
  its field's name after the label.
- With Vega-Lite, the tooltip of a line by hour or by minute has the time, and so has a timestamp without a grain, whose
  labels under columns are no longer cut before the seconds.
- With Vega-Lite, a chart whose field label has a backslash before a quote or at its end, or a line break, was not drawn.
- A click on the week, the month, the quarter or the year of 9999-12-31, a usual *no end*, was an error.
- On Oracle, a click on an hour or a minute left out the rows of its last second when they had fractions of a second: the table had
  fewer rows than the bar.
- On Oracle, a chart by week of a column with a 0001-01-01, a usual *no start*, was an error.
- A folder's reports and access rules are read together, by the board, by `yamlboard send` and by the alerts readers set. On a
  board with `access.yml`, so are the files of its dashboards: a changed one shows within a minute.
- A dashboard file that is not UTF-8 text is named among the files that do not load; it stopped the page before.
- On a board in French, the notice of a `deprecated` report began in English.

## 1.13.0 (2026-12-30)

### Security
- **An `access.yml` that is not a file opened the board to everyone.** When `access.yml` was a folder (Docker makes one when the
  file to mount is missing) or a link to nothing, the board took it for no file at all: every report showed, without sign-in and
  without a warning. The board now shows nothing and says why, and every command that reads the rules reports it as an error.
  Check that yours asks readers to sign in.
- **A board whose reports folder went away while it ran could show every report to everyone, for up to a minute**: a volume no
  longer mounted, a folder it may no longer read, or a deployment that removes `access.yml` before writing it again. It now
  shows nothing until the rules are back. To open to everyone a board that had an `access.yml`, remove the file and restart it.
- A password in the address of a proxy, given as an option of a datasource's URL (`https_proxy=http://user:PASSWORD@proxy`), was
  written in the run log with that URL, and shown by `yamlboard dev`. The option is now `***`. A password that comes from a
  `${VAR}` was not concerned. If yours was typed there, change it, and clear the old logs.

### Added
- **The board in French, or in each reader's language.** `yamlboard run --language fr`, or `auto` for the language of the reader's
  browser (`YAMLBOARD_LANGUAGE`; default `en`, as before): the pages, the sign-in, the editors, and the emails of `yamlboard send`
  and of readers' alerts. Titles, labels and data stay as they are written, and downloads keep their column names. A link
  made in one language opens in the other. See `docs/how-to/language.md`.
- **A report or a dashboard inside your own web application.** Its readers do not sign in again: the application's
  server says who they are with a signed token of 5 minutes at most, and `access.yml` decides what they see, row-level
  security included. A link to another report stays in the frame. Off unless `access.yml` has `embed`. Tested in
  Chromium only, behind an HTTPS proxy and on two replicas too. See `docs/how-to/embed.md`.
- **ClickHouse datasource.** `pip install "yamlboard[clickhouse]"` and a `clickhousedb://` URL: filters, periods in UTC,
  exact medians, row-level security, `timeout` and joined sources, as on the other databases. ClickHouse has no
  transactions, so give it a read-only account. Tested on ClickHouse 26.8 and 25.8, not on ClickHouse Cloud nor on a cluster.
  See `docs/how-to/clickhouse.md`.
- **Trino datasource.** `pip install "yamlboard[trino]"` and a `trino://` URL, with the same filters, UTC periods, exact
  medians, row-level security, `timeout` and joined sources. Trino commits each statement, so give it a read-only account.
  Tested on Trino 484 and 443 with the `memory` catalog, not on Hive, Iceberg nor a cluster. See `docs/how-to/trino.md`.
  The Docker image has the ClickHouse and Trino drivers.
- **Amazon Redshift datasource.** `pip install "yamlboard[redshift]"` and a `redshift+redshift_connector://` URL. **Never run on
  Redshift**: written from what its documentation says, checked as text, and its driver tried on PostgreSQL. Tell us what
  fails. See `docs/how-to/redshift.md`.
- **Reports on your dbt runs**, `examples/dbt-runs`: what failed and since when, how long the runs take, the slowest models, those
  slower than usual, and a graph of what depends on what, with a dashboard. They read the files dbt writes, whatever the
  warehouse. Tested on the files of dbt 1.8 and 1.12. See `docs/how-to/dbt-runs.md`.
- **Reports on what a data warehouse costs**, `examples/warehouse-costs`, for Snowflake, BigQuery and Databricks: cost per day and
  per warehouse, idle time, what grew in a week, the costliest queries and people, with a dashboard. **Never run on a real
  account**: the queries ran on small tables with the documented columns. See `docs/how-to/warehouse-costs.md`.
- **Which reports are read, and which can go.** `examples/usage`, reports and a dashboard on your board's run log: readings and
  readers per report and per week, reports nobody opened in 90 days, the slowest ones, failures. They show numbers of readers,
  never who, nor a chosen value or the SQL. The log cannot count visits: a reading is one person on one day. See
  `docs/how-to/usage.md`.
- **Guides to run the board in Databricks and Snowflake**, as a Databricks App and in Snowpark Container Services. Written from the
  vendors' documentation, **never run there**. See `docs/how-to/databricks-apps.md` and `docs/how-to/snowflake-services.md`.
- **`yamlboard import metabase|redash`** drafts a report per saved SQL question, from the tool's JSON files. Variables
  become bound parameters; what cannot be converted (query-builder questions, `[[ ]]` clauses, field filters, SQL or
  names in a variable) is listed with its reason. See `docs/how-to/import.md`.
- **Instructions for AI assistants.** `yamlboard assistant --for claude` (or `codex`, `copilot`, `kiro`, `coco`, `coco-workspace`,
  `genie`) writes into your project how to install yamlboard, connect a database, write reports and dashboards, check them, and move from
  another BI tool. One text, in the open Agent Skills format; a file you changed is kept. `yamlboard init --for` does it with a new project.
  Tried with Claude only. See `docs/how-to/ai-assistants.md`.
- **`yamlboard validate --strict`** also refuses what loads without an error: a key of a report that yamlboard does not know (it
  names the nearest one), and a dashboard that does not load or whose charts would leave something out. The project of `yamlboard init` uses
  it in its CI. Without `--strict` nothing changes. See `docs/how-to/ci.md`.

### Changed
- A few English messages count properly: *1 filter* in place of *1 filters*, *1 report not loaded* in place of *1 report(s) not
  loaded*.
- `yamlboard run` and `dev` start the app 0.9 s sooner, and the command that waits for it takes about 15 MB in place of 215:
  30 with a `theme.yml` or an `access.yml`, 50 with `--edit`, 130 with a storage (Linux, Python 3.13).
- `yamlboard init` writes nothing when a folder it needs is a link that leads out of the project; it used to write there.
- `docs/reference/load.md` is measured again on 1.12.0: one replica on one CPU holds 100 readers who each change the chart
  every 10 seconds, with results in the cache, and 60 when each change runs its query.

### Fixed
- **A chart of several measures, two of them with the same name** (two fields with one `label`), drew the values of both under each.
  They are now apart, each with its own colour, and the field's name follows: *Average of Orders (web)*. Saved colours do not change.
  The lists of measures tell them apart too: only the first could be picked. A link made before still opens its measure.
- `yamlboard dbt` on a Redshift project drafts Redshift's SQL, not PostgreSQL's.
- A report file that cannot be read (not in UTF-8, no permission, a folder named `x.yml`) stopped every page of
  the board and `validate`, `check`, `test` and `export`. It is now that file's error, and the other reports load. `yamlboard sql` and
  `yamlboard dev --yaml` on such a file, or one that is not there, say so in one line, as `sql` does of a `-p` or `-r` without `=`.
  An `access.yml` or a `datasources.yml` that is not in UTF-8 is an error that names the file, not a traceback, and so is
  invalid YAML in `datasources.yml` for `validate`, `check` and `test`.
- With `--charts plotly`, the tooltip of a pie or a donut said `-` in place of the group and its value.

## 1.12.0 (2026-12-30)

### Security
- **When a query failed, a reader's row-level security value could still stay in the run log**, in the error's text. 1.11.0 removed
  the values quoted whole. A part of one could stay when the database or the API quotes only that part: PostgreSQL, for a
  value compared with a `jsonb` or an array column; DuckDB, for a long one compared with a JSON column; Oracle, one character
  of one compared with a number; an API that cuts or changes it. And a whole one, in a report that joins several datasources,
  when its own SQL failed on the rows chosen for the reader. That was in the run log and in what `yamlboard test` prints,
  only when the query failed; standard error is the next point. Not every database was tried. With reader values in the
  query, both now keep the database's name and the error's class and code, or the API's status, not the text; the reader's
  page still shows it. Reports without reader values are logged as before. Logs already written keep what they hold: delete them, or
  restrict who reads them.
- **A cell of a result could be written to the board's standard error**, for any report, also when the query succeeded: Streamlit logs
  the error when a column mixes types or a page fails, and that error quotes a cell. Its lines stay, with the error's class
  and the lines of code, without its text. Not in yamlboard's log files; a container's log collects standard error, so
  the same goes for the container logs you keep.
- **A password written in a mistyped datasource URL could be shown** on the page and in the log: with the host forgotten
  (`postgresql+psycopg://user:password/db`), or, with an SQLAlchemy older than 2.0.41, any URL it cannot read. The message now says
  only how to write one, in the dev app too. A password given as `${VAR}` was never shown. If
  a password of yours was shown, change it.

### Added
- **Accessibility.** Each chart, map, graph and Gantt chart has a *Table* icon: its numbers as a table, on a report and in a
  dashboard. The detail's table sorts and filters from the keyboard. The icon buttons have names for a screen reader, a
  browser tab names its report or dashboard, and the texts of messages and axes have more contrast: every board looks a
  little different, one without a `theme.yml` too. Links in the detail are underlined. An audit says what was checked, and
  what is left: see `docs/concepts/accessibility.md`.
- **Your logo and colours.** A `theme.yml` in the reports folder (or `yamlboard run --theme FILE`) sets the title, the logo, the
  page's colours and the charts', with either chart engine, for a light side, a dark side or both. `run` and `validate`
  warn when a contrast is too low to read. Without the file the board keeps yamlboard's colours. See `docs/how-to/theme.md`.
- **Reports for projects and support on more tools.** `examples/work-adapters` gains the SQL of Oracle and MySQL,
  ServiceNow, and Jira Cloud and Data Center, these last two **never run on a real instance**.
  `docs/how-to/work-pack-adapter.md` says, for any other schema, which questions to ask and how to check each step.
- A request to an API can keep to the last days: `dates: {since: today-180d}`, then `:since` where it goes. See
  `docs/how-to/rest-api.md`.
- `yamlboard check` and `test` say what a shared source warns about once, under `snippets/sources.yml`, not for each report.
- **Your database's own aggregates.** A report declares an aggregate function of PostgreSQL, Oracle or DuckDB under
  `aggregations` (its name, a label, the fields or types it applies to), and readers pick it next to sum, avg and count: in
  the board on both chart engines, dashboards, saved views, links, exports and alerts. The function takes one argument
  and returns a number. A chart that would add its results up (pie, donut, percent, stacked or area with a split, several
  bars in one stack) says so in place of a wrong figure, unless the report declares the function `additive`.
  `yamlboard check` runs each one. See `docs/how-to/aggregations.md`.
- **Audit trail.** `yamlboard run --audit FILE` (`-` for standard output, or `YAMLBOARD_AUDIT`) records sign-ins, refusals,
  reports read, files exported, and dashboards of the storage saved, shared, changed or deleted, as JSON lines, with who,
  which report and the run id, for a security team's own tools;
  `yamlboard export` too, and what `yamlboard send` and the alerts that readers set send to whom. Never SQL, values or rows. Off by default; once on, nothing is shown or exported that cannot
  be recorded. See `docs/how-to/audit-trail.md`.
- **90th and 95th percentiles.** `p90` and `p95` in a field's `measures`, exact, on the databases that have a median. A field
  offers them only when it lists them, and a chart that would add them up (pie, donut, percent, stacked or area with a
  split, several bars in one stack) says so instead. See `docs/concepts/fields.md`.
- **Several measures with a split.** `view.split_first` splits the first measure and draws the others over it, each a line
  of the row group's own value, on either axis; also on the page and in a dashboard chart's settings. Off by default:
  existing reports are drawn as before, unsplit. See `docs/concepts/views.md`.
- **`view.parts_add_up: true`** keeps a pie, a stack or a share line of a measure that does not add up in general, where the
  author knows that the parts do (distinct tables by schema). It holds for the view's own measures and split, a date's at the
  grain of `view.grains` or a coarser one, and never for `median`, `p90` or `p95`. See `docs/how-to/aggregations.md`.
- **Prometheus metrics**, which Datadog's Agent also reads: `yamlboard run DIR --metrics 9464` serves the queries, their
  durations, errors and cache hits per report and datasource, and the active sessions. Off by default, on a port of their
  own, this machine only unless you name an address; no label names a reader. See `docs/how-to/metrics.md`.
- **Dashboards by email.** With the storage and `people` in `channels.yml`, *Send this dashboard* sends it once, or
  every day, week or month. `yamlboard send`, which your cron starts, computes each message with the rights and the
  row-level security of who receives it, or does not send it. The storage's tables move to version 3; an older version of
  the board can still use them. **If another database user than the board's runs `yamlboard store upgrade`, run the `grant` lines
  of `docs/how-to/storage.md` again after it**, or *Delete my data* fails and the storage pauses. See `docs/how-to/send-dashboards.md`.
- **Alerts that readers set.** *Alert me* on a report asks for an email when one of its numbers crosses a limit, on the rows
  filtered on the page. `yamlboard alert`, given the storage, checks it with the rights and the row-level security of whoever set
  it. An alert that can no longer be checked says so on the board, and to its person by email once. Off without `people` in
  `channels.yml`. See `docs/how-to/reader-alerts.md`.
- **Shared dashboards in Slack and Teams.** The channels that `dashboards` lists in `channels.yml` can be picked in the same form,
  once or on a schedule. A channel gets the dashboard's name and link, without figures: whoever opens it sees their own. See
  `docs/how-to/send-dashboards.md`.

### Changed
- **The board answers more readers at once.** After each click, Streamlit collected the garbage of the whole process, and every other
  reader waited. `yamlboard run` and `yamlboard dev` turn that off: with 60 readers who each click every 4 seconds, on one CPU, half the clicks showed
  within 0.08 s in place of 2.5 s. The board takes more memory: 16 to 24 MiB in an hour of visits.
  `--runner.postScriptGC=true`, its variable or Streamlit's `config.toml` turns it on again.
- **No false totals: some existing charts look different.** A pie, donut, percent chart, stack or split area of `avg`, `min`,
  `max`, `median` or `count_distinct` showed a total and shares that mean nothing. It is now drawn as columns, bars side by
  side or lines, with a line under it saying so, on the board and in the emails. A stack where no bar has two parts stays. Every report still loads;
  `yamlboard validate` warns. To keep the old chart where the parts do add up: `view.parts_add_up: true` (not for
  `median`). See `docs/reference/compatibility.md`.
- The DBA packs' reports on foreign keys without an index, long transactions and replication slots open on bars from the
  highest to the lowest, not on a stack of maximums. Their SQL and fields are unchanged.

### Fixed
- **Memory grew with each visit, until the board was restarted.** The page of a report kept the session of a reader who had left, with
  its results: about 0.5 MiB a visit on a small report, 2 MiB with a result of 9,855 rows. In the code since 1.0.0, and measured on
  this one with Streamlit 1.64. The Docker image is not concerned, as it turns Streamlit's file watcher off; until you
  upgrade, `--server.fileWatcherType=none` does the same elsewhere.
- An alert sent to people: a message that the mail server refuses, as too large, no longer counts as a server that is down, which
  stopped the messages to the others.
- Dashboard editor: *Colours* opened on another colour than the one a value was drawn in.
- Vega-Lite, for a reader outside UTC: the tooltip on a time axis could show the day before (*Jun 15* for 16 June in New
  York), and a click on a column of a date without a `grain` filtered another day than its own. Both are in UTC now, as the
  axis is. Plotly was right.
- Vega-Lite: columns or bars by a date without a `grain` have the date under them, not a number such as *1772409600000*.
- Vega-Lite: with the columns of a report's chart on the second axis alone, a click on one did not filter.
- Plotly: with *Sort by value*, a line of a chart of several measures joined its points in the field's own order, and
  crossed back over itself.
- A text in a column declared `number` or `integer` (SQLite holds one in any column, `max` of a text column returns one)
  stopped the whole report page or dashboard. The chart, pivot, KPI card, map or graph that needs the numbers now names
  the field and what to change in the YAML, never the value, and the rest is drawn. So do an export and an alert, and
  `yamlboard check` fails for such a measure of the default view: before, it said `ok`. See `docs/concepts/fields.md`.
- `yamlboard validate`, `check` and `test` on a folder that is not there passed and said nothing. They now say so and return 1.
  `yamlboard run` warns, and starts as before.
- In the project and support pack with the GitHub adapter, an issue opened more than 180 days ago was *without an answer* even if
  somebody had answered it, as older comments are not read, and a later comment could pass for its first answer. These issues are
  left out of the first answers, and a new report, *Open, answer not known*, lists the open ones that may be waiting. Copy `examples/work` and the
  adapter again to have it. An adapter of your own needs no change.

## 1.11.0 (2026-12-30)

### Added
- **InfluxDB 3** as a datasource, over HTTP and with no new dependency: a source's `request` has the query in
  `influx_sql`, its `database`, and its `params`, which InfluxDB receives apart from the text. A value of `params` the
  query does not use is refused. Times are kept to the microsecond. Tried on InfluxDB 3 Core 3.12, not on the Cloud or
  Enterprise editions. See `docs/how-to/influxdb.md`.
- **InfluxDB 2** as a datasource, in Flux: a source's `request` has the query in `flux`, its `org`, and its `params`, which
  are sent apart from the text. The tables of an answer are put one after the other; an error in the middle of an answer
  is an error, not a shorter table. Tried on InfluxDB OSS 2.10, not on InfluxDB Cloud. See `docs/how-to/influxdb.md`.
- **KPI cards.** `chart: kpi` shows each measure as one number over the whole period, and its change since the period
  before, on a report and in a dashboard cell. A measure's `good: up` or `good: down` colours its change. See
  `docs/concepts/views.md`.
- **Links from a value to another report, filtered on it.** A field's `link` names the report, and which of its filters
  or parameters take the row's values; its values are links in the detail table and in the pivot. The target applies its
  own rights and row-level security, and a reader who may not open it sees no link. A field that already had a `link` key
  for another tool no longer loads unless it has this form. See `docs/how-to/link-reports.md`.
- **When a result was read.** Each result on a report's page, and each chart of a dashboard, says when the database was
  asked for it (*as of 14:32 UTC*), a cached one too. See `docs/how-to/cache.md`.
- **Bars by value.** `view.sort_by_value` orders a bar or column chart on a category from the highest first measure to the
  lowest; also on the page, in a saved view and in a dashboard chart's settings. Off by default. See
  `docs/concepts/views.md`.
- **Graphs in dashboards.** A cell draws a report's graph when its view is saved on the Graph, or with *Show: Graph* in the
  editor, kept large enough to read. Existing dashboards do not change. See `docs/concepts/dashboards.md`.
- **Reports for projects and support, whatever the tool**, `examples/work`: progress, late tickets, created against
  resolved, cycle time, workload, time against estimate, schedule; open tickets by age, times to answer and to resolve,
  share within the target, reopened, oldest without an answer, volume; a dashboard for each. They read four standard
  tables, and only the folder `snippets/` describes your tool: `examples/work-adapters` has one for a SQL database and one
  for GitHub issues. See `docs/how-to/work-pack.md`.
- **Sources shared by the reports of a folder.** `sources: shared` in a report reads the sources written once in
  `snippets/sources.yml`, databases and APIs alike: the reports of a dashboard then share one load. See
  `docs/how-to/join-datasources.md`.
- **Each person's reports reopen as they left them, on any machine.** `yamlboard run DIR --store URL` keeps it in
  PostgreSQL, for a board with sign-in: chart, grouping, filters, colours, period, the last report and the mode.
  `yamlboard store upgrade|status|downgrade|purge|forget` manages the tables. Without `--store`, nothing changes. Tried on PostgreSQL 16 and 17 on one machine only. See
  `docs/how-to/storage.md`.
- **Personal and shared dashboards**, with the same storage: *Save* keeps a dashboard for its author, and *Share with everyone*
  lists it for the others, each seeing only the charts of the reports they may open. `profiles` in `access.yml` names the
  editors, who share theirs, and the admins, who also change or remove those of others. Anyone can delete what the board keeps of
  them. See `docs/how-to/storage.md`.
- **Reports for a DBA on PostgreSQL and Oracle**, `examples/dba`: sessions, who blocks whom (as a graph), indexes to look at,
  foreign keys without an index, dead rows, estimated bloat, heaviest statements, stale statistics, long transactions,
  wraparound, replication slots and space, with a dashboard per database; CPU, tablespaces and redo log switches on Oracle.
  `setup.sql` creates the account they need, which reads no table. The Oracle reports that need the Diagnostics Pack are in
  a folder apart. Tested on PostgreSQL 14, 17 and 18, and on Oracle 18c, 21c and 23; written for 19c, **not run on a 19c
  server yet**. See `docs/how-to/dba.md`.
- **Row-level security can be tested.** A data test takes a `reader`, an account that `access.yml` resolves or the values
  themselves, and the new kind `sees` says exactly which values a column shows them. `yamlboard test` and the GitHub Action
  fail when the SQL or `access.yml` shows a reader too much or too little. See `docs/how-to/data-tests.md`.
- **A time limit on queries, per datasource.** `timeout: 30s` on a database's entry of `datasources.yml` stops a query
  past it, by the database itself where it can, and says so to the reader: on the board, and in `export`, `alert`,
  `check` and `test`. Without it nothing changes. Tried on DuckDB, SQLite, PostgreSQL, MariaDB, MySQL and Oracle; not
  on Snowflake, Databricks, BigQuery and SQL Server. See `docs/how-to/query-timeout.md`.
- **A security guide**, `docs/concepts/security.md`: what the board protects and what it leaves to you, the steps to harden a
  deployment, and answers to a security review's usual questions.
- **Secrets from files.** `${file:/run/secrets/name}` reads a mounted file wherever `${VAR}` reads a variable: databases,
  APIs and alert channels. A changed file applies from the next query. See `docs/concepts/datasources.md`.
- **`owner`, `tags` and `deprecated` on a report.** The page shows the first two under the title, the sidebar filters the
  reports by tag, and a deprecated report shows a warning, with what to use instead, and goes last in the list. See
  `docs/concepts/reports.md`. A file that already had one of these keys for another tool now shows it, and does not load
  when it is of another type (`tags: finance` in place of `tags: [finance]`).
- A page says what an upgrade within 1.x never breaks, what it may change, and what past versions did break: see
  `docs/reference/compatibility.md`. Tests hold each version to it, on the example reports of the released ones.
- An example runs several replicas on Kubernetes, `examples/kubernetes`: sticky sessions, health checks, read-only file
  system, secrets. See `docs/how-to/kubernetes.md`, which says what a reader sees when a replica stops. CI proves on two
  replicas behind a proxy that a reader who reconnects keeps their session.
- A page says how many readers one replica holds, as measured: response times, CPU and memory from 1 to 60 readers. See
  `docs/reference/load.md`; `tests/load/load.py` measures it on your machine.
- **Each release can be verified.** The wheel, the source archive, the executables and the container image carry a signed
  proof of the workflow that built them, and a list of their components (CycloneDX, SPDX) for vulnerability scanners. See
  `docs/how-to/verify-release.md`. The wheel and the source archive are attached to the GitHub release again.

### Fixed
- A link with a filter, a period or a parameter opened the report mixed with the other filters and periods that the browser
  had kept from an earlier visit. It now opens as the person who copied it saw it.
- `yamlboard validate`, `check` and `test` say that nothing was checked when they are given a report's file in place of its
  folder. They ended with no error and no word.
- On a board with rights, a dashboard's filters and colours on a field that only charts hidden from the reader have are
  hidden too: they named the field and its values.
- A report's chart with columns on both axes was blank when a click on it filters. It is drawn, and a click on a column of
  either axis filters.
- A short chart of bars that run across, as in a dashboard, left out every other label. It shows each bar's label, and is
  made taller when they do not fit, scrolling in its place. Past 200 bars it keeps its height and leaves labels out.
- After the database server closed idle connections (a restart, a timeout, a firewall), the next queries failed with
  "terminating connection" or "Can't reconnect". A connection is now checked before it is used again, on PostgreSQL, MySQL,
  MariaDB, Oracle and SQL Server: one more round trip a query. A query cut while it runs still fails, and is not run twice.

### Security
- **When a query failed, the run log held the reader's row-level security values**, such as their region or an email
  bound in the SQL, in the text of the error; they are written `<reader value>` there too, and in what `yamlboard test` prints. What the reader sees was not affected. Logs written by
  older versions still hold them: who reads those logs, or a copy made with `yamlboard fetch`, can see them.
- The Map view loads MapLibre from unpkg.com with its hash: the browser refuses a file that is not the one published.

## 1.10.0 (2026-12-30)

### Added
- **`yamlboard run REPORTS --edit`: the board, with editing.** Whoever opens it writes the folder's files and runs SQL,
  so it does not start on another address than this machine's, nor on a folder with access rules. Without `--edit`,
  nothing changes.
- **Edit a report from its own page.** With `--edit`, *Edit* opens the report's file in a dialog: its fields, the chart
  it opens on (what the page shows, in one click), its title, parameters and periods, its SQL with a test run, and the
  whole YAML. Only the lines that change are written, comments and unknown keys stay, and a report that does not load or
  whose query does not run is not saved. *New report*, in the sidebar, drafts one from a table or a query. See
  `docs/how-to/edit-reports.md`.
- The dev app's fields table edits labels, and names its columns in plain words.
- **Build a dashboard by dragging reports onto it.** *New dashboard* and *Edit*, on the Dashboards page, open an editor:
  drag a report from the list, move and resize the charts with the mouse, a finger or the keyboard, and set what the
  selected one shows (title, chart, values, grouping, period), with the real charts below. With `--edit`, *Save* writes
  the file, and never over someone else's change; without it, the dashboard is downloaded. It replaces *Edit layout*.
- **Send to dashboard.** A button on a report's page puts the chart as shown on a new dashboard, or on one that exists,
  and opens the editor to place it.
- Two dashboards with the same name are both listed, with their files' names; one hid the other.
- What yamlboard does not know in a dashboard's file is kept when it is saved.
- **`yamlboard init [FOLDER]`** writes a ready project: a report on sample data, `datasources.yml`, sign-in examples
  (off until filled in), a CI workflow that validates, checks and tests, a Dockerfile and a compose file. It overwrites
  nothing, and keeps a repository's README.md, .gitignore, LICENSE and .git. See `docs/how-to/new-project.md`.
- `yamlboard --version`.
- `yamlboard check` and `yamlboard test` on a report whose required parameters have no value say which `-p NAME=VALUE`
  to add, ready to copy.
- `--log-dir -` (or `YAMLBOARD_LOG_DIR=-`) for `run`, `dev` and `export`: the run log on standard output only, no file,
  for containers and replicas. `yamlboard log --log-dir -` reads such a log from standard input. A folder named `-` is
  now written `./-`. The log file stays the default.

### Security
- A reader shut out by a change to `access.yml` or to a report's `rights`, or given other rows by it, could go on paging
  and sorting the *Detail* they had open, with their former access, until something else reran the page. Each click there
  now checks their access again, as the page does.
- **A text from the database could run as a formula in a downloaded file.** A value such as `=HYPERLINK(…)` was a live
  formula in an Excel download or export; it is now a text, unchanged. In a CSV file, a text that starts with `=`, `+`,
  `-`, `@`, a tab or a line break gets an apostrophe in front, column names and `yamlboard log --format csv` included;
  numbers and phone numbers do not. The same goes for a formula after a `;`, a tab or a line break inside a text,
  where some spreadsheets start another cell. JSON is unchanged. The table of the *Pivot* view no longer has a CSV
  button of its own, which wrote the file without this: use *Download*. If a program reads your CSV files, check that it
  accepts the apostrophe.

### Fixed
- On Python 3.10, a text holding a carriage return alone cut its row in two in a CSV file; it is written as a line
  break.
- With `--charts plotly`, a dashboard with the same chart twice stopped with an error.
- `yamlboard log` could list a run that never happened, under any reader's name, when a database error quoted a value
  holding a carriage return. Logs already written are read safely too.
- A database password with an `@` that is not percent-encoded in its URL put a part of itself in the connection error,
  in the run log and in the dev app's caption, as the host's name; so did a login with a `/`. The error now says to
  encode it, and shows no part of it; *Save* in the dev app refuses to write such a URL.
- A password or a token typed in a URL's options (`?password=`, `?motherduck_token=`) is hidden in the run log and in the
  dev app's caption, as the login's password is.
- A report drafted by `yamlboard dev` from SQLite types a text column as `date` or `timestamp` when every value of the
  preview but NULL is written `YYYY-MM-DD` or `YYYY-MM-DD HH:MM:SS`: it gets date steps and periods.
- *Save* in the dev app took a DuckDB file or a workbook reached through a symbolic link and `..` for another file than
  the one it opens, and could add a second entry for it to `datasources.yml` or name an entry that is another file.

## 1.9.0 (2026-12-29)

### Added
- **Project activity report pack**, `examples/project-activity`: missing timesheets (with its alerts), time logged
  against estimate, progress of the backlog, schedule, and a dashboard of the four. It runs with no setup on made-up
  data; the files of `snippets/` are what to replace with your tables. Hours off (whole or part days), and each person's
  first and last day, are not counted as missing. Only the timesheets name people. Its queries were tried on DuckDB,
  SQLite, Oracle 23 and MySQL; its joined example only on stand-ins. See `docs/how-to/project-activity.md`.
- **Gantt charts.** A `gantt` section names the fields that start, end and name a bar, and offers the Gantt view: each
  row on its line, coloured by a field, over what was planned, with a line for now. In reports and in dashboard cells,
  with Vega-Lite and with Plotly. See `docs/concepts/views.md`.
- **Reports that join several datasources.** `sources:` gives a query per datasource, each run in its own database;
  their rows are loaded into an in-memory DuckDB, where the report's `sql` joins them. Parameters and reader values
  (row-level security) bind in each source, and rows loaded for one reader never serve another. A source past 200,000
  rows (`max_rows`) or 100 MB fails, and so do a report's sources past 300 MB together: rows are never cut. Works in the
  board, dashboards, `check`, `test`, `alert`, `export`, `sql` and `dev`; yamlboard lite refuses it. Tested on real
  MariaDB, PostgreSQL and Oracle servers, never on a real Snowflake, Databricks, BigQuery or SQL Server. See
  `docs/how-to/join-datasources.md`.
- **Reports on a REST API.** An entry of `datasources.yml` with `api` holds the address and the sign-in (bearer, API
  key, basic, OAuth2 client credentials), and a source's `request` the call: parameters sent as encoded values, five
  kinds of paging, typed columns. It works alone or joined with databases, wherever a report opens except yamlboard
  lite. The whole answer or an error: limits of rows, bytes, pages and time, a next page on another host refused, a
  total that does not match reported. A reader without a value for a `:reader_<name>` sends no request. **Tested on a
  stand-in server, never on a real API.** See `docs/how-to/rest-api.md`.
- **ServiceNow tickets**, through the same datasource: sign-in, paging, dates and an example joined with a time log,
  written from ServiceNow's documentation. **Never tried on a real ServiceNow instance.** See
  `docs/how-to/servicenow.md` and `examples/api`.
- **GraphQL APIs**, through the same datasource: `graphql` and its `variables`, cursor paging, errors in a 200 answer.
  **Never tried on a real GraphQL API.** See `docs/how-to/graphql.md`.
- `yamlboard check` and `yamlboard test` show what an API's answer leaves in doubt as warnings.
- `yamlboard dev --datasources FILE`: where a report with `sources` finds its connections (default: the nearest
  `datasources.yml` above `--yaml`).
- **Alerts to the person a row is about.** `send_to` names the field that holds an address: each person gets an email
  about their own rows, with a limited number of reminders, only in the mail domains the channel's `domains` lists.
  An address written in two ways (`Ann@`, `ann@`) is not written to, and `operations` is told.
  `yamlboard alert --send-people-to ADDRESS` sends them all to one address, as a test. See `docs/how-to/alerts.md` and
  `examples/timesheets`.
- `reply_to` in an email channel.
- **Relative dates in filters.** A filter on a date or timestamp field offers *Last 7 days*, *Last month*… before the
  custom dates, in the board, `dev` and lite. In YAML: `{field: order_date, op: period, values: [last_7_days]}`. It is
  kept by name in views and links, and ends now on every run. See `docs/concepts/fields.md`.
- **A share line over columns.** `view.share` names values of the split field, and the chart draws their percentage of
  each column as a line, on a second axis from 0 to 100%. Readers pick the values in the chart's format. In reports and
  dashboard cells, with Vega-Lite and with Plotly. See `docs/concepts/views.md`.
- *Put … on a second axis*, under the measures: one click gives the last measure its own scale,
  as a line over the columns.
- **`yamlboard dev`: *Save* writes the connection too.** It creates `datasources.yml`, or adds a line to it when the
  connection is not there. Existing lines are never changed, and a password typed in is written as `${VAR}`. A database
  file is written with its whole path. See
  `docs/concepts/dev-app.md`.

### Fixed
- The board and the dashboards failed on every report with an alert that has a `remind` (`remind: not a duration`), since
  1.8.0.
- **MySQL with its default settings: every chart grouped by a date failed** (error 1055, `only_full_group_by`). The tests
  ran on MariaDB alone, which allows it; they now run on MySQL 8.4 too.
- MySQL and MariaDB: `yamlboard test` failed on a column named by a word they reserve, such as `rank` or `key`.
- **Oracle: a `TIMESTAMP WITH TIME ZONE` field was hours off**, in every view, export and alert, with no error: the driver
  drops its zone. It is now converted to UTC by the database, so **such a field shows other hours, and some rows move to
  another day**. A report whose SQL already converts it does not change.
- **A dashboard's period was ignored without a word by reports that have no `ranges`.** It now filters the date the
  chart is grouped by, else the report's only filterable date, and a chart it cannot filter says why. **A dashboard
  saved with a period shows fewer rows in such charts**. Reports with `ranges` do not change.
- Oracle: dates on a `date` field lost the rows of the last day after midnight, as Oracle's `DATE` has a time of day.
- A map in a dashboard cell follows its report's own `cache`, not the board's.
- The refresh button could show what another reader's refresh had found earlier in the same cache period, not the
  database's rows of now. In every report. After the cache period the reader shares everybody's results again, and
  viewers on the same auto-refresh interval share one run.
- A reminder was skipped when a run started a minute earlier than the one before: a run early by up to 5 minutes, or
  by a tenth of `remind` when that is less, now sends it.
- Two `yamlboard alert` at once on the same state file sent messages twice, or crashed. The second one now stops with exit
  code 1 and sends nothing. On a disk without file locks the command warns and goes on, but writes to nobody for an
  alert with `send_to`. The lock was tried on Linux; **its Windows version has only run on a stand-in**.
- An email the server had accepted counted as failed, and was sent again at every check, when the connection ended badly.
- `yamlboard alert` refuses an option left empty (`--state ""`), which it took as left out.
- A check that starts failing for another kind of reason is told to `operations` again, instead of being hidden by the
  first one.

## 1.8.0 (2026-12-29)

### Added
- **Alerts.** A report declares `alerts:`: a measure, optionally per value of `by`, over a complete `period`, on when
  it is above, below, outside a range, changed against the period before, or without data. `yamlboard alert DIR`
  checks them and tells each channel what started, is still on (`remind`) or ended; `--dry-run` sends nothing. A
  failed delivery is sent again at the next check, a failed check is told to the `operations` channel, and both show
  in the exit code. `validate` refuses an alert the report does not allow. See `docs/how-to/alerts.md`.
- **Alert channels**: the senders for email (SMTP), Slack (incoming webhook) and Microsoft Teams (Workflows webhook;
  the connector webhooks were retired in May 2026), defined in `channels.yml` with secrets from the environment. **Email, Slack and Teams alerts
  have never been tried for real**: no real mailbox or webhook has received one; the tests use fake servers only. See `docs/how-to/alert-channels.md`.
- **Reports drafted from a dbt project.** `yamlboard dbt target/manifest.json reports/` writes a report file per model
  that has a table and documented columns, typed by their `data_type`, with the model's and columns' descriptions.
  dbt is not needed, and a file already there is kept. See `docs/how-to/dbt.md`.
- **Charts drawn with Plotly**, for the whole board: `--charts plotly` (or `YAMLBOARD_CHARTS=plotly`) on `run` and
  `dev`, `--charts plotly` on `lite`, with the `plotly` extra. Vega-Lite stays the default. The Docker image and the
  executables have Plotly; **it has never been tried in the Windows executable or the arm64 image**. With Plotly, a click on a
  pie's slice or on a legend entry does not filter. See `docs/how-to/plotly.md`.
- **TimescaleDB** through the PostgreSQL datasource, tested on a hypertable and a continuous aggregate. A
  `timestamp` field grouped by a period uses `time_bucket` (by month, quarter or year from 2.8): same results, less
  time. The dev app's table list leaves out TimescaleDB's own schemas. Tested on 2.7.2, 2.8.0 and 2.32.3;
  **TimescaleDB below 2.7.2 has never been tried**. See `docs/how-to/postgresql.md`.
- **A Share button in yamlboard lite**: a link that holds the report's YAML, filters, periods and parameters, never
  the data. See `docs/how-to/share-link.md`.
- **Project files**: a contributing guide, a security policy, a code of conduct, issue forms and a pull request
  template.
- **Python 3.14** is tested in CI and listed in the package's classifiers.

### Changed
- **Every aggregation by default.** A field that lists no `measures` now offers all its type allows: `count` and
  `count_distinct`, and on `integer` and `number` fields `sum`, `avg`, `min`, `max` and `median`. **On upgrade, such
  fields of a 1.7 report gain these for its readers** (and its alerts may use them). To keep the old behaviour, write
  `measures: []` on each of them. A field with a list keeps exactly that list. A `visible: false` field gains nothing.
  A database without a median offers none by default. The dev app now drafts no `measures` list, except
  `count_distinct` on identifiers. See `docs/concepts/fields.md`.
- **`yamlboard run` shows readers Streamlit's viewer toolbar**, without the Deploy button and the developer options.
  `STREAMLIT_CLIENT_TOOLBAR_MODE` or `--client.toolbarMode` overrides it; `yamlboard dev` keeps the default toolbar.

### Fixed
- `yamlboard dev` connects to Oracle before 23ai: its connection check ran `SELECT 1` without `FROM dual`, which
  those versions refuse (ORA-00923).
- The JSON Schema of report files and `validate` agree on every key's value: the schema now accepts what yamlboard
  reads and flags what it refuses. See `docs/how-to/editor.md`.
- A rule whose `param` is empty fails its own report file, not the whole folder.

## 1.7.0 (2026-12-24)

### Added
- **SQL snippets.** `{{ snippet('name') }}` in a report's `sql` inserts a named piece of SQL when the report loads:
  from the report's own `snippets:`, or from `snippets/<name>.sql` in the reports folder, shared by every report. A
  snippet takes arguments (`{{ snippet('euros', amount='o.price_cents', digits=2) }}`). The dev app and yamlboard
  lite expand a report's own `snippets:` only. See `docs/how-to/snippets.md`.
- **Map points.** `map.mode` says what a circle is: `points` (each row, at its own place), `aggregate` (the rows
  gathered by place, then by zoom) or `auto`, the default: points when nearly every row has a place of its own, else
  aggregate. Past 50,000 rows the map always aggregates. See `docs/concepts/views.md`.
- **Databricks SQL, BigQuery and SQL Server/Azure SQL datasources**, each a dialect class in `dialects.py` and an
  extra: `databricks` (databricks-sqlalchemy), `bigquery` (sqlalchemy-bigquery), `mssql` (pyodbc, with Microsoft's
  ODBC Driver 18). BigQuery and SQL Server have no exact median aggregate: a report offering `median` is refused
  there, as on MariaDB. SQL Server needs 2022 or later (`DATETRUNC`) and sums integers and counts as `BIGINT`. None has run on a real account yet: their SQL
  is parsed by sqlglot and sent through a mocked connection in the tests. See the three new how-to pages.
- **Data tests.** A report declares `tests:`: `not_null`, `unique`, `accepted_values`, `row_count` and `expression`
  (a SQL condition true for every row). `yamlboard test DIR` runs each as one query on the datasource that counts
  the rows breaking it, prints PASS or FAIL per test and exits 1 on a failure (`--select REPORT`, `-p`,
  `--format github`). The GitHub Action runs it after `check` (input `tests`) and annotates each failure. The JSON
  Schema knows `tests`. See `docs/how-to/data-tests.md`.
- **A JSON Schema for report files**, published at `docs/schema/report.json` and printed by `yamlboard schema`
  (`-o FILE` writes it). An editor with the YAML Language Server completes keys, shows each description and flags a
  wrong value as you type. Built from the model `validate` reads; a test keeps the published copy in step and runs
  every example report through it. See `docs/how-to/editor.md`.
- **Maps on dashboards.** A cell of a report that has a `map` section draws its map when its view was saved on the
  Map (without the Chart), or was never given rows, as the Reports page opens it. See `docs/concepts/dashboards.md`.
- **A cell says its filters.** Under a chart's title: every filter it runs with, its view's and the dashboard's
  variables (`Region: North, South`, `Amount: 10 to 50`), not only the variables.

- **One date picker for the cells.** A dashboard filter (`variables`) can be on a date field: a from-to picker above
  the grid filters every chart whose report has that field, in place of its own filter on it. In the file:
  `{"field": "order_date", "values": ["2026-01-01", "2026-03-31"]}`.

### Changed
- **Streamlit's usage statistics are off by default** with `yamlboard run` and `yamlboard dev`, from a pip install
  and from the executables, as in the Docker image. `STREAMLIT_BROWSER_GATHER_USAGE_STATS=true` or
  `--browser.gatherUsageStats=true` turns them on.
- **No macOS executable** in this release: install the PyPI package on macOS.
- The values a filter picks from are read with `GROUP BY`, not `SELECT DISTINCT` (same rows): SQL Server orders a
  `DISTINCT` only by what it selects.

### Fixed
- **Legends fit.** A legend of many values wraps into rows to the chart's width, where it ran in one row past the
  edge of the chart and was cut. A long label is shortened (the tooltip has it whole). Reports page and dashboards.

## 1.6.0 (2026-12-23)

### Added
- **`cache:` per report and per datasource** (`10m`, `90s`, `2h`, `off`): how long the board reuses a result. A
  report's own wins, then its datasource's (`name: {url: ..., cache: 5m}` in `datasources.yml`), then
  `--cache-ttl`; `--cache-ttl 0` still turns every cache off. Each duration has its own cache, so reports with different ones do not clear each other. Results
  stay keyed by the reader's values. See `docs/how-to/cache.md`.
- **A link reopens the filtered view.** The page address now holds each report's filters, period and parameters
  (`<id>:filters`, `<id>:period:<start>`, `<id>:param:<name>`), written as they change. A value the report no longer
  allows is left out, with a notice. Row-level security values never come from the address. See
  `docs/how-to/share-a-link.md`.

### Fixed
- The release workflow runs on `v*.*.*` tags only, so moving the floating `v1` tag no longer starts a release.
- **A filter removed from the Filters list no longer comes back.** The chart kept its last click and reported it again
  when a removed filter redrew it; a click is now taken once.
- **The map draws one world**, not three side by side when zoomed out on a wide window.
- The map's subtitle says "rows at N locations" at the finest grid, not "places that add up".
- The earthquake example offers more: average, median, min and max of magnitude and depth, a region to group by, and
  the distinct count of regions and events.

## 1.5.0 (2026-12-23)

### Added
- **A GitHub Action** (`action.yml` at the root, composite): `uses: JeanMichelDurand/yamlboard@v1.5.0` runs
  `yamlboard validate` and `yamlboard check` on a reports directory and annotates each error on its file in the pull
  request. Inputs: the reports path, the Python version, a datasources file, extras, parameters. See
  `docs/how-to/github-action.md` and `examples/ci/github-action.yml`.
- **`--format github`** for `validate` and `check`: each warning and error also as a GitHub workflow command on
  stdout, pointing at the report's file.
- **Excel workbooks.** yamlboard lite opens an `.xlsx` (up to 100 MB): each sheet is a table, queried like a CSV.
  On the board, a datasource `excel:///path/book.xlsx` does the same, one table per sheet. Both read with DuckDB's
  `read_xlsx` (about ten times faster than openpyxl, measured). A column that mixes numbers and text reads the sheet
  as text, and says so. See `docs/how-to/excel.md`.
- **An examples gallery** on the start page of yamlboard lite: three report packs on small public datasets
  (earthquakes, World Bank indicators, Wikipedia pageviews), each opened in one click or with `?example=<pack>`.
  See `docs/how-to/gallery.md`.
- **A demo GIF** in the README and the docs home page, and **pages comparing yamlboard** with Metabase, Evidence,
  Redash and plain Streamlit (`docs/compare/`), each claim linked to the other tool's own documentation.

## 1.4.0 (2026-12-23)

### Added
- **Row-level security.** `access.yml` gets `reader`: named lists of values for the signed-in reader, matched like
  `rights` (emails, domains, groups, roles). A report binds them as `IN (:reader_<name>)` or
  `NOT IN (:reader_<name>)`. A reader with no values sees no rows, never all of them. The cache never shares a
  result between readers, and the run log masks reader values. `yamlboard sql -r name=v1,v2` shows the SQL.
  See `docs/design/row-level-security.md` and `examples/rls`.
- **`yamlboard export`** runs a report's view without the board and writes a CSV or Excel file, for a scheduler.
  Exit codes 0 to 5 say whether it was written, cut, refused by the access rules or failed. A report that binds
  reader values is always refused. It logs to `yamlboard-export.log`.
- **`yamlboard check DIR`** runs each report on its database: the SQL wrapped in `WHERE 1 = 0`, then the default
  view. The GitHub Actions and GitLab CI templates in `examples/ci` call it. A report with row-level security runs as
  a reader with no values.
- **A documentation site** (MkDocs Material, built beside yamlboard lite): quickstart, concepts, a how-to per
  datasource, Docker, CI, the run log and a reference generated from the schema. The README is a landing page.

### Changed
- CI runs on PostgreSQL 17, MariaDB 11.4 and Oracle Free 23 service containers, on Python 3.10 and 3.13 with
  DuckDB 1.x and on 3.13 with DuckDB 2.x, and on the lowest versions the package claims. Snowflake runs nightly
  when the repository secret is set.
- Minimum versions raised to what the tests pass on: DuckDB 1.5 (1.1 to 1.4.4 fail 8 to 15 tests), pandas 2.2.2,
  pytest 9.1 for development.
- `yamlboard log --since` accepts an hour without minutes (`2026-12-01T14`) and fractions of a second past six
  digits (cut to microseconds).

### Fixed
- A datasource URL with `${VAR}` is cached on its expanded form: a variable changed after the first call no longer
  keeps reaching the old database. A `${VAR}` secret in the URL is kept out of log lines and error messages.

## 1.3.0

### Added
- **Sign-in** with Microsoft Entra ID or Google (Streamlit's `st.login`). `access.yml` names the providers, who may
  open the board and who holds each right. A report's `rights` are enforced: the board lists, opens and draws on
  dashboards only the reports a reader may see. `yamlboard validate` checks `access.yml`.
- **Run log**: each line names the reader, the report and the view; `yamlboard log` lists who ran what, when, and
  how it ended. Times are ISO 8601 in UTC; old logs are still read.
- Snowflake, Oracle, MariaDB/MySQL and SQLite datasources. A SQLite `.db` file opens read-only.
- A Docker image of the board (`Dockerfile`; the release pushes it to ghcr.io when the repository variable
  `DOCKER_PUBLISH` is `true`) and winget manifests (`WINGET_SUBMIT`). Neither ran for 1.3.0.

### Known gaps
- The 1.3.0 release has no macOS executable: its build never got a runner.
- No Docker image was published for 1.3.0: the release's `docker` job was skipped.
