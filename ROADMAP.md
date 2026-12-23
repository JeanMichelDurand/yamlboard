# Roadmap

What comes next, in order. There are no dates: a version ships when its work is done and tested. Plans change
with what users ask for, so open an issue or a discussion if something here matters to you, or if something
is missing.

Priority: P1 next version, P2 the one after, P3 on demand. Size: XS (an hour) to XXXL (a month or more).

## 1.6: faster start, cheaper queries

| Feature | Why | Priority | Size |
|---|---|---|---|
| JSON Schema for report files, published to SchemaStore | Autocompletion and inline errors in VS Code and JetBrains, no plugin | P1 | S |
| Data tests in reports (row count, not null, unique, range), run by `yamlboard check` and the Action | CI catches broken data before readers do | P1 | M |
| Query result cache with a per-report time limit | Lower cost and wait on Snowflake and Databricks | P1 | M |
| Filters in the URL | Share a link to a filtered report | P1 | S |
| Dashboard parity: charts and maps in cells, shared date picker | Dashboards catch up with reports | P1 | L |
| All standard aggregation functions by default, optional allow-list | A reader gets every common aggregate without the developer listing them; an allow-list still narrows it | P1 | S |

## 1.7: more warehouses, more ways to share

| Feature | Why | Priority | Size |
|---|---|---|---|
| Databricks SQL, BigQuery and SQL Server / Azure SQL datasources | The most common warehouses still missing | P1 | L |
| Static HTML and PDF export of a report | A snapshot for people without access to the app | P2 | L |
| dbt integration: read dbt models and their descriptions | dbt users write SQL as code already | P2 | M |
| SQL snippets shared across reports | One definition of a metric, reused | P2 | M |
| Share a report from the lite app through a link | The demo becomes a lightweight product | P2 | M |
| conda-forge, Homebrew and winget packages | Easier installs | P2 | M |

## Later, on demand

| Feature | Why | Priority | Size |
|---|---|---|---|
| Scheduled delivery by email or Slack | Needs a scheduler | P3 | XL |
| Draft a report from a question with an AI model and your own key, in the dev app | Optional helper | P3 | L |
| Theming: logo and colours | Company branding | P3 | S |
| UI translations, French first | When there are users asking | P3 | M |
| Custom chart types (plugins) | Only if the core charts prove too limited | P3 | XL |
| User-defined aggregation functions (UDF) in the explorer | Readers aggregate with a function the database defines | P3 | M |

## Not planned

- A drag-and-drop report editor: reports are files someone writes, reviews and versions. The dev app drafts them.
- Alerting on thresholds: other tools do it well.

Released versions and their notes: [Releases](https://github.com/JeanMichelDurand/yamlboard/releases).
