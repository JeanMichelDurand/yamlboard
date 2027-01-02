# Roadmap

What comes next, in order. There are no dates: a version ships when its work is done and tested. Plans change
with what users ask for, so open an issue or a discussion if something here matters to you, or if something
is missing.

## The target

**yamlboard is the open source tool a company adds, without hesitating, to give its people self-service access to SQL
reports kept in Git.** Any company: it runs on the database they have, installs in minutes, passes their security
review, and costs nothing to leave, since the reports are SQL and YAML files.

We will have reached it when all of these are true:

- 25 companies are listed, by their own choice, in an `ADOPTERS.md` file.
- 10 people from outside the project have had a change merged, and at least two maintainers can release.
- Someone new gets from `pip install` to a report on their own data in 10 minutes.

It comes in three modes, from one code base ([design](docs/design/modes.md)):

- **Lite**, in the browser, nothing to install.
- **Light**, the default: files, one process, no storage.
- **Full**, for a company portal: a database keeps each person's state and dashboards, and several replicas share the
  load. Always optional.

What does not change on the way: the MIT licence with no paid edition, reports as reviewed files, queries that run in
the database, and readers who can do only what a reviewed file allows: a report, or from 1.19 a source opened for exploring.

## Milestones

Each milestone removes one reason for a company to say no. It is reached when its proof is there, not when its features
are merged.

| Milestone | Versions | The company can say | Proof |
|---|---|---|---|
| 1. Safe to try | 1.7, 1.8 | "We tried it on our data, and the project looks serious" | Every database in the README has run on a real server; 5 newcomers timed from install to first report |
| 2. Useful every day | 1.8, 1.9 | "It tells us when a number is wrong, with the charts we know" | 3 companies use it every week, one of them in place of an earlier Dash or Plotly app |
| 3. Replaces the reporting portal | 1.10, 1.11 | "Everyone finds their reports and dashboards as they left them" | 1 company turns off its earlier reporting tool |
| 4. Ready for production | 1.11 | "It stays up under load" | 1 company runs several replicas in production |
| 5. Approved by security | 1.12 | "It passed our review" | 1 company's security review passed; OpenSSF Best Practices badge; a second maintainer |
| 6. Easy to adopt | 1.13 | "We moved our reports over in a day" | 10 companies in `ADOPTERS.md`; 1 migration from another tool written up |

Then the target. 1.14 puts your brand on every page and file, writes numbers, dates and
times your country's way, and opens yamlboard to sources beyond SQL. 1.15 is for work with an AI
assistant, and 1.16 brings changes made in the browser into the Git review, and
deploys what is approved. 1.17 and 1.18 are about speed and fresh data, 1.19 about exploring
logs and events, 1.20 about comparing values over time; what follows is planned from what those companies ask for.

## How to read the versions

Priority: P1 the version waits for it, P2 it goes in if it is ready, P3 on demand. Size: XS (an hour) to XXXL (a
month or more); sizes are estimates.

## 1.7: more warehouses, reports checked in CI

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| Databricks SQL, BigQuery and SQL Server / Azure SQL datasources | The most common warehouses still missing | P1 | L | Merged; not yet run on a real account |
| Data tests in reports, run by `yamlboard test` and the Action | CI catches broken data before readers do | P1 | M | Merged |
| JSON Schema for report files | Autocompletion and inline errors in VS Code and JetBrains, no plugin | P1 | S | Merged |
| Dashboard parity: maps in cells, shared date picker | Dashboards catch up with reports | P1 | L | Merged |
| SQL snippets shared across reports | One definition of a metric, reused | P1 | M | Merged |
| Streamlit's usage statistics off by default | The Docker image turns them off, a pip install does not | P1 | XS | Merged |

## 1.8: alerts, Plotly, dbt

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| Alerts declared in a report's YAML, checked by a `yamlboard alert` command ([design](docs/design/alerts.md)) | Know that a number crossed a limit without opening the board | P1 | L | Merged |
| Alerts by email, Slack and Microsoft Teams (Workflows webhook) | They arrive where people already look | P1 | M | Merged; not yet sent for real |
| All standard aggregation functions by default, optional allow-list | A reader gets every common aggregate without the developer listing them; an allow-list still narrows it | P1 | S | Merged |
| Plotly as a chart engine, chosen for the whole board | Teams that built on Plotly or Dash keep their charts. Charts use Vega-Lite today, which stays the default | P1 | L | Merged |
| dbt integration: draft reports from a dbt project's models, with their descriptions | dbt users write SQL as code already | P1 | M | Merged |
| TimescaleDB, tested and documented | Needed by a team that had no connector for it. It is a PostgreSQL extension, so the PostgreSQL datasource should reach it: to prove, then add its time buckets | P1 | S | Merged |
| Contributing guide, security policy, code of conduct, issue forms | The first files a company looks for | P1 | S | Merged |
| Share a report from the lite app through a link | The demo becomes a lightweight product | P2 | M | Merged |

- Alerts need no storage and no server of their own: cron, Kubernetes or CI runs the command.
- A channel hears of a change (firing, resolved), not of every check.
- dbt is read from the `manifest.json` it writes, so yamlboard does not need dbt installed. The report selects from the
  model's table; its SQL stays in the dbt project.

## 1.9: project tracking, sources joined together

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| REST API datasource | Needed by a team that had no connector for it: call an API, chart its answer like any report | P1 | L | Merged; not yet tried on a real API |
| Join several datasources in one report | Needed by a project team whose time log is in MySQL, its business data in Oracle 19c and its tickets in ServiceNow: compare them without an Excel file in between | P1 | L | Merged |
| ServiceNow, through the REST API datasource: sign-in, paging and a documented example | The backlog and the tickets of that team | P1 | M | Merged; not yet tried on a real instance |
| GraphQL API datasource | Many tools publish their data only this way. The same route as the REST API: a query instead of an address | P2 | S | Merged; not yet tried on a real API |
| Gantt chart: a bar per row from its start to its end, coloured by a field, on both chart engines | Show a schedule, and what was planned against what was done | P1 | M | Merged |
| Alerts sent to the person a row is about, by email ([design](docs/design/alerts-to-people.md)) | Remind each person who has not filled in their timesheet, instead of sending their manager a list | P1 | M | Merged; not yet sent for real |
| Report pack: project activity (missing timesheets, time logged against estimate, progress of the backlog, schedule) | A project leader starts from working reports instead of a spreadsheet. By team and project; per person only where the author adds it | P2 | M | Merged; not yet tried on real data |

- A source without SQL is called with the author's own request; its answer, limited in size, is loaded into DuckDB, as
  an Excel workbook is today. Readers then filter and group in SQL, with the same rights. The author writes the
  address and the request; a reader only fills the parameters the report declares.
- A join across datasources runs each one's own SQL or request first, in its own database, with a limit on its size.
  Only those results are loaded into DuckDB, which joins them: aggregate or filter in each query, not after.
- The Gantt chart displays a schedule, read-only: planning stays in the tool that owns it.
- An alert sent to a person takes the address from a column the author names, only in the mail domains `channels.yml`
  allows. Each person's message holds their own rows and nobody else's.
- None of this needs storage. The Gantt chart and the alerts to a person do not wait for the datasources.

## 1.10: reports and dashboards edited in the browser

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| Dashboard editor with drag and drop, and the list of reports beside it | Arrange a dashboard without editing a file | P1 | XL | Merged |
| Edit a report from its own page, in a popup of `yamlboard run --edit`, with forms for its fields and chart | Change a report where it is read, without going to its YAML | P1 | L | Merged |
| "Send to dashboard" on a report | Collect charts while exploring, arrange them later | P1 | M | Merged |
| `yamlboard init`: a ready project with a report, sign-in, CI and Docker files | From nothing to a deployable board in one command | P1 | M | Merged |
| Run log to standard output only | Replicas cannot share one rotating log file | P1 | S | Merged |
| No text from the database runs as a formula in what the board and `yamlboard export` write, Excel or CSV | A value typed by anyone in the source system could run on the reader's machine | P1 | S | Merged |

- Creating and setting up reports and dashboards by hand was the weakest part of yamlboard, so this version is about it.
- Reports stay files in Git: the editor writes the same files, and only where the board is started with `--edit`.

## Proof before more features

Milestone 1 asks for proof that is still missing: 5 newcomers timed from install to first report, and every database
of the README run on a real server. It comes before any other feature that is not started; the DBA
report pack is built first, because it is part of the proof:

- Databricks, BigQuery, SQL Server and Snowflake on a real account; ServiceNow and a GraphQL API on a real instance;
  an alert sent for real by email, Slack and Teams.
- The DBA report pack used by a DBA on a company's own Oracle 19c, which the automatic tests do not cover, and
  PostgreSQL: every report opens with a read-only account, and its figures match what the DBA already trusts.
- 5 people who have never seen yamlboard, timed, and what stopped them fixed.
- [Datasources](docs/concepts/datasources.md) says for each one what it has been tested on.

## 1.11: full mode, several replicas

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| Optional storage in PostgreSQL | What saved states, personal dashboards and profiles need. Without it, the board works as today | P1 | L | Merged; not tried on a managed PostgreSQL |
| Each report reopens as its reader left it, on any machine | Today the state stays in one browser | P1 | M | Merged |
| Personal and shared dashboards | People build their own, and share the good ones | P1 | L | Merged |
| Profiles: admin, editor, reader | Who may share, and who may only read | P1 | M | Merged |
| Several board replicas behind a load balancer: supported, tested in CI, with a Kubernetes example | Many readers at once, and no outage when one replica stops | P1 | L | Merged; tested on two replicas, not on a company's cluster |
| Load test, published: readers and queries per replica | A company sizes its cluster from a measure | P1 | M | Merged |
| Compatibility promise: what a 1.x upgrade never breaks, with a test that loads the reports of older versions | A company upgrades without rereading its reports | P1 | M | Merged |
| Time limit on a query, for each datasource | One slow report cannot hold a database | P1 | M | Merged; not tried on Snowflake, Databricks, BigQuery and SQL Server |
| KPI cards: one number, and its change since the period before | What a manager reads first | P1 | M | Merged |
| "Data as of": when the result shown was read from the database | A reader knows how old a cached number is | P1 | S | Merged |
| Links from a value to another report, filtered on it | From a total to what it is made of | P1 | M | Merged |
| InfluxDB 3 datasource | Needed by a team that had no connector for it: time series next to business data, queried in SQL | P1 | M | Merged; run on InfluxDB 3 Core, not on the Cloud |
| InfluxDB 2 datasource | Needed by the same team, which runs both versions. It has no SQL, so it uses the same route as the REST API | P1 | M | Merged; run on InfluxDB OSS 2, not on the Cloud |
| Report pack for DBAs, Oracle and PostgreSQL: sessions, a graph of who blocks whom, indexes, foreign keys without an index, CPU, space to reclaim, heaviest queries, and a dashboard for each | A DBA has something useful on the first day, and it tests yamlboard on real servers. Starts from the activity examples. On Oracle, the reports that need the Diagnostics Pack licence are kept apart, so the others run without it | P1 | M | Merged; run on PostgreSQL 14, 17, 18 and Oracle 18c, 21c, 23, not yet on 19c |
| Report pack for project management and support that does not depend on the tool, with a template for a SQL database and an adapter for GitHub issues | Each company's tracker stores its data differently | P1 | L | Merged; the template was run on PostgreSQL and DuckDB |
| Signed releases and image, with a list of their components (SBOM) | Companies check what they install | P1 | M | Merged; this release is the first to carry them |
| Security guide: threat model, hardening, answers to the usual review questions | A security team finds its answers without asking us | P1 | S | Merged |
| Row-level security tested in CI: `yamlboard test` run as a given reader | A mistake in who sees which rows is caught before it is published | P1 | M | Merged |
| Owner, tags and "deprecated" on a report | Readers know whom to ask, and what to stop using | P2 | S | Merged |
| Secrets from mounted files | Many companies forbid passwords in environment variables | P2 | S | Merged |

- The storage holds people's states and dashboards, never a report's SQL or its results.
- A shared dashboard shows each reader only the reports and rows they may see.
- Storage and datasources are separate work: neither waits for the other.
- A Streamlit session lives in one process, so the load balancer must keep a reader on the same replica. With storage
  on, a reader whose replica stops finds their saved state on another.

## 1.12: security, governance and sharing

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| ServiceNow and Jira adapters of the project and support pack | The reports exist; Jira's database cannot be relied on, its API can | P1 | M | Merged; tested on made-up answers, never on a real instance |
| Audit trail: sign-ins, refusals, reports read and exported, as JSON lines | A security team feeds it to its own tools | P1 | M | Merged |
| Accessibility: an audit against WCAG 2.2 AA, then its fixes | Often required, in the public sector above all | P2 | L | Merged; the audit says what is left, no screen reader was used |
| Theming: logo and colours | Company branding | P2 | S | Merged |
| A split and a second measure on one chart: the first measure split by a field, as stacked columns, the others as lines of the total, on a second scale if wanted | Today a second measure drops the split | P1 | M | Merged; not tried on Oracle and Snowflake |
| User-defined aggregation functions (UDF) in the explorer | Readers aggregate with a function the database defines | P3 | M | Merged; PostgreSQL, Oracle and DuckDB |
| Share a dashboard by email, once or on a schedule | Readers get it without opening the board | P2 | L | Merged; not tried with a real mail provider |
| Alerts a reader sets on the board, for themselves | Each person watches their own numbers and rows | P2 | L | Merged; not tried with a real mail provider |
| Shared dashboards in Slack and Microsoft Teams | Where many teams already look | P2 | S | Merged; never posted to a real Slack or Teams |
| Prometheus metrics, which Datadog's Agent also reads | Watch yamlboard with the tools that watch everything else | P2 | M | Merged |

- A shared dashboard, or an alert a reader sets, is computed with the rights of the person who receives it. If that cannot be done, it is not
  sent.

## 1.13: easy to adopt

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| Instructions for AI assistants: install yamlboard, write a report, build a dashboard, move from another tool. For Claude, Kiro, GitHub Copilot, Codex, Genie Code (Databricks) and CoCo (Snowflake) | Many people now ask their assistant first. Without instructions it invents keys and commands | P1 | M | Merged; tried with Claude only, and where Kiro, CoCo and Genie Code look for them is not confirmed |
| `yamlboard init` puts these instructions in the new project, and a command adds them to an existing one | Most assistants find them in the project. For the others, such as Genie Code, the guide says where to put them | P1 | S | Merged |
| Import from Metabase and Redash: each saved SQL question becomes a draft report | Nobody rewrites a hundred reports by hand | P1 | L | Merged; not tried on real exports |
| conda-forge and winget packages | Installs the way each company already does | P1 | M | The recipes are ready; the two listings are to be requested |
| Report packs to copy: warehouse costs, dbt runs | Useful on the first day, before anyone writes SQL | P2 | M | Merged; the queries on warehouse costs never ran on a real account |
| The board in other languages (i18n), French first: the company chooses one, or the browser's; one text file per language, so that anyone can add theirs | Readers are not all English speakers | P1 | M | Merged; the French texts await a second reader |
| ClickHouse and Trino datasources, the most requested first | Fewer companies stopped by their database | P2 | L | Merged; not tried on ClickHouse Cloud, Hive, Iceberg nor a cluster |
| Amazon Redshift datasource | A common warehouse still missing | P2 | M | Merged; never run on a real Redshift |
| JSON Schema listed on SchemaStore | Editors find it with no setting | P2 | XS | The listing is to be requested |
| Embed a report or a dashboard in a web application, with an Angular example | Readers stay in the application they already use | P2 | L | Merged; tested in Chromium only, the example component on Angular 22 |
| Reader identity from the host application, through a signed token | Rights and row-level security apply when embedded, with no second sign-in | P2 | M | Merged |
| Run in Databricks Apps and in Snowpark Container Services | The board runs next to the data, under the platform's own security | P2 | L | Guides only, written from the vendors' documentation; never run there. On both, the board does not know who the reader is, so `rights` hide nothing |
| Usage report, read from the run log | See which reports are read, and which can go | P2 | S | Merged |

- The instructions for assistants are one text, in the open `SKILL.md` format, which yamlboard copies to where each tool looks
  for it: nobody maintains six versions. The guides for people stay the reference, and the instructions link to them.
- They are for people who use yamlboard. `AGENTS.md`, at the root of this repository, is for those who change its code.
- CI runs every command and loads every report the instructions show. An assistant that cannot run commands
  writes the files, and the project's CI checks them if it runs `yamlboard validate`, as a project made by `init` does.
- They tell the assistant never to write a password in a file, never to widen who sees which rows, and to leave the change
  to a person's review.

## 1.14: your brand, your country, files to send, and beyond SQL

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| Design system: fonts, corners, a palette for scales and one for states, on top of the logo and colours of 1.12 | A board that does not look like the company's own tools is not used | P1 | M | Merged |
| Regional settings for a board: decimal and thousands separators, currency, order of day and month, first day of the week | *1,234* is not the same number in Paris and in New York, nor *03/04* the same day | P1 | M | Merged; the first day of the week is refused on Snowflake, Databricks, BigQuery, SQL Server, Redshift, ClickHouse and Trino |
| Time zone of a board: "today", days, weeks and hours are counted in it, in filters, charts, alerts and emails sent on a schedule. UTC stays the default | Today everything is in UTC: in New York, an evening's sales count for the next day | P1 | L | Merged; refused on the same seven databases |
| A report's own texts in several languages: title, description, field names | One report for every country, instead of a copy per language | P2 | M | Merged; English and French |
| The same brand in emails, exported files and embedded pages | One look wherever a figure is read | P1 | M | Merged; not read in Outlook or Gmail. The messages of alerts keep yamlboard's look |
| HTML export of a report or a dashboard: one file that opens offline, with its charts and tables | A snapshot for people without access to the app | P1 | L | Merged; the detail view, maps, graphs and Gantt charts have no HTML file yet |
| A page to check a theme: every component and chart, light and dark, with its contrasts | A designer approves it without reading YAML | P2 | S | Merged |
| Neo4j datasource (Cypher) | Explore a graph with the graph view that reports already have | P1 | L | Merged; not tried on Aura, Enterprise nor a cluster |
| ArangoDB datasource (AQL) | The same, for ArangoDB users | P2 | M | Merged; not tried on a cluster |
| Prometheus and Datadog as datasources | Chart their metrics next to SQL data | P3 | M | Not in 1.14.0 |

- One board per client: a board has one brand, and each client has their own, with their own reports and rights.
- Language, regional settings and time zone are three separate choices: a board can be in English, with French numbers, on New York
  time. They are set per board, like the brand. A board may follow each browser's language, but its numbers and dates are the
  same for everyone, so that everyone reads the same figures. The first day of the week changes totals by week.
- A time zone changes totals, not only labels, so it is tested on the days the clocks change, on every database the
  automatic tests run. A date without a time never moves. A total a database cannot count in that zone is refused, not guessed.
- Files for programs (CSV, JSON) keep plain numbers and ISO dates, whatever the board's settings.
- An exported file holds only what the person who makes it may see, and its rows are capped: once sent, nothing can take it back.
- The graph databases reuse the route the REST API opens in 1.9. One graph database first, to prove it on graphs.
- A source is added only if a reader can still do no more than the report allows, with every value bound.

## 1.15: work with an AI assistant

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| `validate`, `check` and `test` can answer in JSON: file, line, what is wrong, what is allowed there | An assistant corrects its own draft instead of guessing from a sentence | P1 | S | Merged |
| Compare a migrated report with the one it replaces: same totals, same rows, or the list of differences | Nobody turns off the old tool on trust, whoever wrote the new report | P1 | M | Merged; not tried on a real export of an old tool |
| MCP server for authors, `yamlboard mcp`: list the reports, read the schema of a file, check a draft | Assistants use yamlboard as a tool, with no command line | P1 | L | Merged; no assistant has done a real task with it yet |
| Migration instructions for Power BI, Tableau, Superset and in-house Dash or Streamlit apps | The importer of 1.13 covers Metabase and Redash only | P2 | M | Merged; not followed on a real migration |
| Download every row of the *Detail*, not only the page on the screen | The file held only the page on the screen | P1 | M | Merged; 100,000 rows by default, 1,000,000 at most |
| What a newcomer stumbles on, from the installation to a dashboard: the missing driver named, *Yesterday*, *This month* and *This year*, a filter changed in its place, a filter a chart cannot take said under it | A walk through 1.14.0 as a new user found 25 points | P1 | M | Merged for the most part; the rest is in 1.16 |

- yamlboard works without AI, and calls no model unless you set one up with your own key.
- The MCP server for authors returns no rows. Reading data through it is a separate feature, which is built only if it keeps each
  person's rights and row-level security.
- An assistant drafts, a person reviews: its reports go through the same Git review and the same checks.

## 1.16: from the browser to Git, from Git to the board

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| Propose a change from the board: the editor opens a pull request on GitHub or GitLab | People who do not use Git can contribute, and the review stays | P1 | L | Merged; tried on an imitation of both services, not on the real ones |
| Deploy reports and dashboards with the GitHub Action: once a change is merged, they are checked, then copied to object storage (S3, Azure, Google Cloud) or to a database you already have | Reports as code, deployed like code, with nothing to do by hand | P1 | L | Merged; not run on GitHub, nor on a real cloud storage |
| The board reads its reports from that object storage or database, and takes a new version without a restart | Many servers can reach neither Git nor a shared folder | P1 | L | Merged; tested on PostgreSQL, MariaDB and emulators of the three storages |
| Add a datasource on screen and test its connection; the password stays in a variable | The dev app saves the connection its page uses; from the board, the file is still written by hand | P1 | M | Merged |
| A dashboard's filters in its address, and its pages used with the keyboard alone | A link opens what its sender saw | P2 | M | Merged |
| First-use fixes: choose the opening chart from the chart itself, one word for one thing on reports and dashboards, no edit lost when the page reloads | What can stop a newcomer | P1 | M | Merged |
| On a pull request, a comment with what changes: who may read, what is read, fields and SQL ([design](docs/design/changes-comment.md)) | The reviewer sees the effect, not only the text | P2 | M | Merged; not run on GitHub or GitLab |
| History of a report on its page: who changed it, when and why | "Why did this number change?" is answered without opening Git | P2 | S | Merged |

- Reports are code: Git is their source, and a folder of files still works as today. A change proposed as a pull request never goes to the main branch
  directly: the repository's own review rules apply. `yamlboard run --edit` keeps writing to its folder, as today.
- Object storage and the database hold a deployed copy, never the source. The board only reads it, nobody edits it there, and to
  go back is to deploy an earlier commit.
- The copy is the whole reports folder, `access.yml` included, so reports and rights always change together. It carries each
  report's history, for a board that cannot reach Git.
- A deployment is whole or does not happen: if one report does not pass `yamlboard validate`, the board keeps the version it has.
- Whoever can write to that place can change what the board runs: only the job that runs after the merge has that account, never
  the one that checks a pull request. Passwords stay in variables, as in the files today.
- The Action runs a yamlboard command, so GitLab CI or any other tool can do the same.
- A pull request's comment has no figures before and after: the job that can write on the request must not hold the database's
  password, and everyone who can read the repository would read them.

## 1.17: faster dashboards

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| A finished chart is kept while its rows, settings, language and colours are the same | Most of the server's time on a dashboard went into building the same charts again | P1 | S | Merged |
| A chart's settings and its table made once they are opened | Every reader's page carried those of every chart | P1 | S | Merged |

## 1.18: fresh data, at once

The target, from the click to the last chart on screen: under 200 ms for 95 openings in 100 when the data is ready, and never
more than a second. Measured with ten charts: 214 ms on a server with CPU to spare, 270 ms for the slowest of 100; on one CPU, 0.27 to
0.32 s. [The figures](docs/reference/load.md#dashboards).

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| The cache follows the data: a small query per datasource says which version of the data is there, or the job that publishes it tells the board | A result is kept for a duration today. Data loaded every ten minutes is shown late, or asked again for nothing | P1 | M | Merged |
| Chosen reports and dashboards prepared as soon as new data is there | The first reader no longer waits for the others | P1 | M | Merged |
| The charts on screen drawn first | Past ten charts, most of the time left is the browser's | P1 | M | Merged |
| How many readers one server holds within the target, measured and published | A promise of speed needs its conditions | P1 | S | Merged: on one CPU, none within 200 ms, 60 within 0.44 s |
| A first visit in a new browser within a second | It took 1.4 s with a single chart, and 2.2 s after a start: the page itself has to load | P1 | M | Merged: 0.7 s and 0.9 s on a local connection |
| A parameter and a filter whose values are searched as the reader types | A list of a million customers or devices cannot be loaded whole | P1 | M | Merged |
| A report that runs on request: not when the page opens, with a visible wait | A slow query on old data should not hold up a dashboard, nor count as a slow page | P1 | S | Merged |
| A legend of many series leaves room for the chart | With a hundred series it took nearly all the height | P2 | S | Merged |

## 1.19: explore, for logs, support and debugging

Someone who looks for the cause of a problem does not know the question in advance. An author opens a table or a view for
exploring, in a file reviewed like a report, with its columns and who sees which rows. Inside it the reader goes where they want.

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| A page to look for rows in a large table: a period to the minute, the newest rows first | Support and debugging start without knowing what to look for | P1 | L | In 1.19 |
| On that page, any column to filter, group, measure and plot, with no report written for that question | The question changes at each step | P1 | L | Planned, after 1.19 |
| Search for a text in the rows, over a chart of how many there are in time | The first two things anyone does with logs | P1 | M | In 1.19 |
| A period picked on that chart with the mouse | From a peak to its rows | P1 | S | Planned, after 1.19 |
| On any value: keep only it, leave it out, or open it in another report | From an error to its customer, its server, its request | P1 | M | Planned, after 1.19 |
| The rows just before and after one | What happened around the error | P1 | S | Planned, after 1.19 |
| New rows shown as they arrive | Watching a problem while it happens | P2 | M | Planned, after 1.19 |
| What was found kept as a link, or as a draft of a report for the folder | The next person starts from the answer, and a good question becomes a reviewed report | P2 | M | Planned, after 1.19 |

The same rules hold: the values a reader gives are bound, never written into the SQL, and the rows are those of their own
rights. Each query of this page will also have a time limit and a limit of rows. A box where readers type SQL is not part of it.

## 1.20: compare values over time

The explore page of 1.19 counts rows and finds them. Someone who knows the subject asks something else: how did this value move,
beside that one, and what was it exactly at that moment?

| Feature | Why | Priority | Size | Status |
|---|---|---|---|---|
| The values themselves as lines, several measures on one time axis | A cause often shows in another measure, a little earlier | P1 | M | Planned, after a real case from someone who does this work |
| Over a long period, the minimum, average, maximum or sum of each interval | A count of rows says nothing about a value, and an average alone hides a peak. The author says which of them fits each measure: a temperature is never summed | P1 | M | Planned |
| A period picked on the chart, down to the raw points | From the month to the minute, on the same page | P1 | M | Planned |
| A gap shown as a gap, and a mark on a value that is estimated or doubtful | A line drawn over missing data shows a value that nobody measured | P1 | S | Planned |
| The same values in an earlier period, aligned on the day of the week | The first comparison people make: last week, last year | P1 | M | Planned |
| One measure against another, as points | Whether two values move together | P2 | M | Planned |
| Measures of several sources on one time axis | Did the errors start with the load, or with the release? | P2 | M | Planned |

## Later, on demand

| Feature | Why | Priority | Size |
|---|---|---|---|
| The board follows a Git branch: a merged change appears with no deployment at all | The simplest route, where the server can reach Git | P2 | M |
| Run as a service on Linux and Windows, documented | A small team has a server, not a cluster | P2 | S |
| The same tasks given to several assistants before a release: install, report, dashboard, migration | Shows whether the instructions work, not only whether they are correct | P2 | M |
| Draft a report from a question with an AI model and your own key, in the dev app | For people without an assistant in their editor | P2 | L |
| Questions about the data through MCP, with the rights of the person who asks | An assistant answers from reviewed reports instead of writing its own SQL | P3 | L |
| Streamlit in Snowflake | Not possible today, for the reasons its [guide](docs/how-to/snowflake-services.md) gives | P3 | L |
| Snowflake Native App | One install from Snowflake, after Streamlit in Snowflake. Custom components are not supported there, so with fewer features | P3 | L |
| macOS executable and Homebrew package | On hold: the build times out. The PyPI package is the way to install on macOS | P3 | M |
| Custom chart types (plugins) | Only if the core charts prove too limited | P3 | XL |
| PDF export made by yamlboard | The HTML export prints to PDF from the browser; a browser on the server is heavy | P3 | L |
| Result cache shared between replicas | Each replica has its own cache today; the load test says whether it is worth it | P3 | L |
| Datadog events for alerts | An alert shows on the timeline of who watches everything else there. Its email, Slack or Teams message already reaches them | P3 | S |
| Plugins for datasources and alert channels | Once outside contributors need it: a plugin interface has to be kept stable for years | P3 | L |
| Sign-in from the headers of a reverse proxy | Only if a company cannot use OpenID Connect: a small mistake in the setup lets anyone pass for someone else | P3 | M |
| Secrets from the main cloud vaults, without a mounted file | Mounted files already cover most of them | P3 | M |

## Not planned

- A drag-and-drop report editor: reports are files someone writes, reviews and versions. The dev app drafts them. The
  dashboard editor of 1.10 only arranges reports that exist; its report editor is forms and SQL, on the same files.
- Storage as a requirement: lite and light keep working with none.
- On-call schedules, escalation and silences: yamlboard sends the alert, Alertmanager, Datadog and others manage it.

How we make the project known, and where it stands today: [Adoption plan](docs/design/adoption.md).

Released versions and their notes: [Releases](https://github.com/JeanMichelDurand/yamlboard/releases).
