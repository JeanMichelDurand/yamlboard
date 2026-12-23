# yamlboard

[![tests](https://github.com/JeanMichelDurand/yamlboard/actions/workflows/ci.yml/badge.svg)](https://github.com/JeanMichelDurand/yamlboard/actions/workflows/ci.yml)
[![release](https://img.shields.io/github/v/release/JeanMichelDurand/yamlboard)](https://github.com/JeanMichelDurand/yamlboard/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/yamlboard)](https://pypi.org/project/yamlboard/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://github.com/JeanMichelDurand/yamlboard/blob/main/pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/JeanMichelDurand/yamlboard/blob/main/LICENSE)

**SQL reports declared in YAML, served as a self-service Streamlit dashboard.** Write a query and say, per column,
what readers may do with it; yamlboard gives them a chart, a pivot and a table they can filter and aggregate, on the
fields the report allows, and nothing else. Open-source (MIT), Python, on DuckDB, PostgreSQL, Snowflake, Oracle, MariaDB/MySQL and SQLite: CSV,
Parquet, JSON and log files included.

![A yamlboard report: a weekly line chart of sales split by region, with its filters, grouping and measures](https://raw.githubusercontent.com/JeanMichelDurand/yamlboard/main/docs/images/report.png)

**[Try yamlboard lite in your browser](https://jeanmicheldurand.github.io/yamlboard/)** (nothing to install, your
file stays on your machine) · **[Releases](https://github.com/JeanMichelDurand/yamlboard/releases)** (wheel,
source and standalone executables, notes per version)

```bash
uv sync                                  # from a clone; or see Install
uv run yamlboard run examples/reports    # opens the Streamlit app
uv run yamlboard dev --url data/w.duckdb # browse a database, test a query, draft a report (see Dev app)
```

- **The YAML is the contract.** Each field says whether it can be filtered, grouped on rows or columns,
  bucketed by time (minute, hour, day, …), or aggregated (sum, avg, median, …). The app offers only those,
  and the query builder rejects anything else, even when called directly.
- **Everything runs in the database.** The report's SQL becomes a subquery; filters become a `WHERE` clause,
  groups a `GROUP BY` clause. Values are always bound parameters. Nothing is loaded into memory beyond the
  aggregated result or one page of rows.
- **DuckDB, PostgreSQL, Snowflake, Oracle, MariaDB/MySQL and SQLite** (DuckDB also reads Parquet and CSV files; see [Datasources](#datasources)).
  A new database means one small class in `dialects.py`.
- **Sign-in with Microsoft Entra ID or Google**, and each reader sees only the reports their account's roles,
  groups or domain allow (see [Access](#access)).

## Install

Python 3.10 or later, from [PyPI](https://pypi.org/project/yamlboard/):

```bash
pip install yamlboard                    # or: uv tool install yamlboard
pip install "yamlboard[postgres,auth]"   # with extras: postgres, snowflake, oracle, mariadb, auth (sign-in), ssh
pip install "yamlboard @ git+https://github.com/JeanMichelDurand/yamlboard@main"   # the code not yet released
```

Extras: `postgres` (psycopg), `snowflake` (snowflake-sqlalchemy), `oracle` (oracledb, no Oracle client needed),
`mariadb` (PyMySQL, for MariaDB and MySQL), one per database driver; `auth` (Authlib, for [sign-in](#access));
`ssh` (paramiko, for `yamlboard fetch`). DuckDB,
SQLite and Streamlit (1.61 or later) come with the base package.

**No Python?** From 1.2.0, each release also carries one standalone executable per system, with
the extras built in but `snowflake` (about 160 MB: Python, Streamlit, DuckDB and pandas are inside):

| System | File |
|---|---|
| Linux x86-64 (glibc 2.35 or later) | `yamlboard-linux-x86_64` |
| Windows x86-64 | `yamlboard-windows-x86_64.exe` |
| macOS Apple silicon | `yamlboard-macos-arm64` |

It takes the same commands (`yamlboard-linux-x86_64 run examples/reports`). On Linux and macOS, `chmod +x` it first.
The files are not signed: Windows SmartScreen asks to confirm (More info → Run anyway), Smart App Control (Windows
11) or an IT policy blocks the executable outright (install the wheel instead), and macOS blocks a
downloaded one until `xattr -d com.apple.quarantine yamlboard-macos-arm64`. The first start unpacks it into a
temporary folder and takes a few seconds.

### Docker

An image of the board, for amd64 and arm64: `yamlboard run /reports` on port 8501, on every interface, as a user
that is not root (uid 10001), with every extra (the drivers, `auth` and `ssh`). Releases push it to
`ghcr.io/jeanmicheldurand/yamlboard` (tags: the version, and `latest`); until a release has, build it from a
checkout with `docker build -t yamlboard .`. The arm64 image is built in CI only (release.yml, under QEMU): it has not
run on an arm64 machine yet.

```bash
docker run -d --name yamlboard -p 8501:8501 \
  -v "$PWD/reports:/reports:ro" \
  -v "$PWD/.streamlit/secrets.toml:/app/.streamlit/secrets.toml:ro" \
  -v yamlboard-logs:/app/logs \
  -e PGPASSWORD \
  ghcr.io/jeanmicheldurand/yamlboard:1.3.0
```

| In the container | What goes there |
|---|---|
| `/reports` | The reports folder, with its `datasources.yml` (read-only is enough); `${VAR}` in it reads the container's environment (`-e`) |
| `/app/.streamlit/secrets.toml` | The sign-in providers, with `access.yml` in the reports (see [Access](#access)); leave it out without sign-in |
| `/app/logs` | The [run log](#run-log), which must be writable or the board does not start: a volume, or a folder uid 10001 can write to |

The same with Compose:

```yaml
services:
  yamlboard:
    image: ghcr.io/jeanmicheldurand/yamlboard:1.3.0
    ports: ["8501:8501"]
    environment:
      PGPASSWORD: ${PGPASSWORD}
    volumes:
      - ./reports:/reports:ro
      - ./.streamlit/secrets.toml:/app/.streamlit/secrets.toml:ro
      - logs:/app/logs
    restart: unless-stopped
volumes:
  logs:
```

The image reports its health (`docker ps` shows `healthy`) from Streamlit's `/_stcore/health`. Arguments after the
image replace `run /reports --server.address=0.0.0.0`: `docker run … ghcr.io/jeanmicheldurand/yamlboard validate
/reports`. A datasources file kept apart from the reports: mount it elsewhere, say `-v
"$PWD/datasources.yml:/config/datasources.yml:ro"`, and end the command with `run /reports --datasources
/config/datasources.yml --server.address=0.0.0.0` (a file mounted inside a read-only `/reports` fails to start when the
folder has none). `dev`, or `run` without a folder, listens inside the container only, as outside it: whoever reaches
them runs SQL. Other extras:
`docker build --build-arg EXTRAS="postgres auth" -t yamlboard .`. A database on the host is `host.docker.internal`
from the container (on Linux, add `--add-host=host.docker.internal:host-gateway`).

## A report

```yaml
id: sales
title: Sales
datasource: default              # a name from datasources.yml
parameters:                      # bound into the SQL as :name
  - {name: start, type: date, required: true, label: From}
  - {name: end,   type: date, required: true, label: To}
ranges:                          # shown as one period: Last month, Last year, … or two dates
  - {start: start, end: end}
rules:
  - {param: start, other: end, rule: max_days, value: 366}
sql: |
  select order_id, order_date, region, amount
  from orders
  where order_date between :start and :end
result_columns:                  # the columns of the SQL result, and what users may do with each
  - name: order_date
    type: date
    filterable: true
    groupable_rows: true
    grains: [month, week, day]   # the time buckets users can pick
  - name: region
    filterable: true
    groupable: true              # rows and columns
    colors: {North: "#2a78d6", South: "#eb6834"}  # a value's colour in a chart; users can change it
  - name: amount
    type: number
    filterable: true
    measures: [sum, avg, median]
  - name: order_id
    measures: [count_distinct]
view:                            # what the report opens on
  rows: [order_date]
  grains: {order_date: month}
  columns: [region]
  measures: [{field: amount, aggregation: sum}]
  chart: line
```

Full examples, in [examples/reports/](examples/reports/). Each fakes its data in DuckDB so it runs anywhere,
and its header comment gives the SQL for the real source:

| File | What it shows |
|---|---|
| [`sales.yml`](examples/reports/sales.yml) | The canonical keys: a date range, a span rule, measures on numbers |
| [`ash_activity.yml`](examples/reports/ash_activity.yml) | Oracle's active session history by wait class, in the legacy French keys, with colours per value |
| [`postgresql/pg_activity.yml`](examples/reports/postgresql/pg_activity.yml) | Its PostgreSQL counterpart: `pg_active_session_history` from the pgsentinel extension, by wait event type |
| [`files/app_log.yml`](examples/reports/files/app_log.yml) | A log file cut into columns by a regular expression (the dev app's *Python logging* pattern plus a duration) |
| [`duckdb/catalog.yml`](examples/reports/duckdb/catalog.yml) | DuckDB's `information_schema`: tables, views and columns of a database file. Reads the `catalog` datasource: set `YAMLBOARD_DUCKDB` to the file's path |

### Reference

| Key | Meaning |
|---|---|
| `id`, `title`, `description` | Identity. The sidebar lists reports by folder, then title: a report in a sub-directory of the reports directory shows as `audit - Cost` (`audit/deep - Cost` two levels down). Hidden directories are skipped |
| `active` | `false` hides the report (default `true`) |
| `datasource` | Name of a connection in `datasources.yml` (default `default`) |
| `sql` | The query. Its columns are the result columns; `:name` binds a parameter (write `cast(:name as date)`, not `:name::date`) |
| `parameters[]` | `name`, `type`, `label`, `required`, `default` |
| `ranges[]` | `start`, `end`: two date parameters entered as one range. `field`: apply the range to that date or timestamp field instead of writing the parameters in the SQL (see [Filters](#filters)) |
| `rules[]` | `param`, `other`, `rule`, `value`. Rules: `min`, `max`, `min_length`, `max_length`, `pattern`, `max_days` / `max_hours`: the longest span from `param` to `other`, a guard that keeps a query from scanning too much data (checked in the UI and again before any SQL runs) |
| `result_columns[]` | The columns of the SQL result, and what users may do with each (`fields` before 0.2, still read): `name`, `type`, `label`, `visible`, `filterable`, `groupable_rows`, `groupable_columns`, `groupable` (both), `grains`, `measures`, `exclude`, `colors` |
| `view` | `rows`, `columns`, `measures`, `grains`, `chart`, `color`, `filters`, `hide_partial`, `empty`, `trim_empty`, `axes`. The board groups rows by one field and splits columns by one: it opens on the first of each, and on every measure (several: not split, see [Charts](#charts)); a measure takes `chart` and `axis` in a combo. `empty`, `trim_empty` and `axes`: see [Charts](#charts). `filters[]`: `field`, `op` (default `in`, the operators of [Filters](#filters)), `values`; the board opens with them and users can remove them. `hide_partial: true` opens with *Hide partial periods* checked |
| `rights` | The rights a reader needs to see the report (any one of them), defined in `access.yml`: see [Access](#access) |
| `formats` | Downloads offered: `CSV`, `JSON`, `XLSX` (or `Excel`); default all three |
| `readme` | HTML shown under *About this report* |

Types: `string`, `integer`, `number`, `boolean`, `date`, `timestamp` (dates and timestamps: ISO-8601, UTC).
Grains: `minute`, `hour`, `day`, `week`, `month`, `quarter`, `year`, or `all`: minute to year on a `timestamp`,
day to year on a `date`. Which one a chart opens on: see [Time grains](#time-grains).
Measures: `count` and `count_distinct` on any field; `sum`, `avg`, `min`, `max`, `median` on `integer` and
`number` fields only. A row count (`*`) is always available.
Charts: `column`, `column-stacked`, `column-percent`, `bar`, `bar-stacked`, `bar-percent`, `line`, `area`, `pie`,
`donut`. A percent chart stacks each column or bar to 100%: the split's share per row group, such as the share of
each cost type per month. A pie or a donut has one dimension, its slices: the board hides *Split columns by* and
drops the split. The tooltip of a slice, or of a split value in a stacked, percent or area chart, shows the measure with
its share of the whole pie, or of its column, bar or period: *Row count 13502 (95.9%)*.
Colours: `colors` on a result column gives a value its colour wherever it splits a chart or is a pie slice, keyed
by the value as text (`CPU: "#00cc00"`, `"(empty)"` for NULL, a period such as `2026-03` on a date);
`view.color` colours a chart with one series. `#rrggbb` or `#rgb`. A value without one takes the palette's
colour of its place in the legend. Users override either on the board.

### Charts

**Several measures** are drawn over the row group, one series each in one legend, never split (the board drops the
split and says so; a pie or a donut shows the first). Each one can have its own chart, `column`, `line` or
`area`, on a `column`, stacked or percent column, `line` or `area` chart (a combo; bars keep their bars), and the
`primary` or `secondary` axis: the secondary one has its own scale, on the right (on top for bars). A click on a
column filters on its row group.

**Empty cells**, `view.empty` (Excel's *Hidden and empty cells*): a period with no rows (a day without orders), or a
split value missing at a row group. The chart shows every period from the start of the period shown (else the first
one in the result) to its end or now (else the last one); a column chart keeps an empty period's band.
`gaps` (default): nothing drawn, a line breaks. `zero`: a count or a sum reads 0 there (no rows, nothing counted);
an average, a min, a max or a median of no rows has no value, so it stays a gap. `connect`: a line runs from one
point to the next. `trim_empty: true` (*Trim empty periods* in the chart's format): the time axis runs from the
first period with data to the last instead, so a year asked for on 90 days of data shows the 90 days; the empty
periods between them keep their format. A chart that would pass 10,000 groups with its empty cells is drawn without
them, and says so.
The pivot and the downloads hold the result's rows only.

**Axes**, `view.axes.primary` and `view.axes.secondary` (Excel's *Format axis*): `min` and `max` (raw values; none:
from the data; the marks beyond are clipped), `log: true` (zero and negative values are left out), `units`
(`none`, `thousands` `12.5 k`, `millions` `M`, `billions` `bn`, `percent` `0.125` → `12.5%`), `decimals` (0 to 6;
none: as the axis picks), `prefix` and `suffix` (`$`, ` €`, 8 characters at most). A percent chart's primary axis
runs from 0 to 100%. A min not below the max, or a log scale's bound at or below zero, is refused at load (on the
board: not applied, and said so).

```yaml
view:
  rows: [order_date]
  chart: column
  measures:
    - {field: amount, aggregation: sum}
    - {field: "*", chart: line, axis: secondary}   # the row count, a line on the right
  empty: zero
  axes:
    primary: {units: thousands, prefix: "$"}
```

`yamlboard validate DIR` checks every file: unknown or unused `:parameters`, duplicate names, a view that uses a
field in a way the field does not allow, grains on a non-date field, a sum or a max on a non-numeric field.

### Maps

A `map` section names the fields that place a row, in WGS84 degrees, and offers the **Map** view (the board opens
on it when the view has no row group):

```yaml
map:
  lat: lat          # number fields
  lon: lon
  label: site_id    # optional: what a single point shows on hover
  # tiles: "https://tile.openstreetmap.org/{z}/{x}/{y}.png"   # raster tiles, the default
  # attribution: "© OpenStreetMap contributors"
```

The database groups the rows into the cells of a grid, the finest of 1e-6° (every distinct place) to 5° that holds
at most 50,000 cells; the browser gathers the cells into clusters by zoom (MapLibre GL JS, from unpkg). A count or a
sum sizes the circles; an average, a min or a max colours them (light: low, dark: high), sized by their rows. A
cluster adds its cells' parts up (rows, sums, counts, mins, maxes), so its average is the one of its rows. A
distinct count or a median cannot be combined that way: the map refuses it. Filters apply; the map keeps its zoom
over reruns with the same query. The browser needs the internet (the library and the tiles), the server does not.
OpenStreetMap's own tiles are for light use (its tile usage policy): a board many people read sets its own `tiles`.
`examples/reports/places.yml` fakes 20,000 sites around eight cities.

### Graphs

A `graph` section names the fields that link two nodes and offers the **Graph** view (the board opens on it when
the view has no row group), laid out by Graphviz in the browser (Streamlit's own, nothing to install):

```yaml
graph:
  source: input        # the node a row starts from
  target: formula      # the node it goes to
  source_kind: input_kind   # optional: a value colours the node (the field's colors, else the palette)
  target_kind: formula_kind
  label: expression    # optional: what an edge of a single row reads
  direction: LR        # LR (default) or TB
  wrap: auto           # optional: a new line every N steps (7), or auto, for a long chain
```

The database groups the rows by pair of nodes: one edge each, weighed by the measure picked (its width grows with it,
on a log scale, and it reads it), the heaviest 1,000 at most. With `wrap`, a node's step is its place on the longest
path from a source; a line holds `wrap` steps, the next one starts under it (beside it, top to bottom), and the link
that crosses lines curves back. `auto` picks the line length that draws the graph largest in the card, one line when
it fits; the reader changes it in the card's *Steps per line*. A lineage or a dependency graph is a SQL that returns one row per link, often a
`union all` of one select per kind of link. Filters apply.

### Legacy keys

Files written with the older French key names load unchanged:

| Legacy | Canonical |
|---|---|
| `mapping` | `name` |
| `actif` | `active` |
| `right` | `rights` |
| `customParameters` | `parameters` |
| `customParametersFormType` (`DATE_RANGE`, `paramsId`, `optionalParamsId`) | `ranges` (`start`, `end`) |
| `customParametersValidators` (`DAY_BETWEEN`, `HOUR_BETWEEN`, …) | `rules` (`max_days`, `max_hours`, …) |
| `filtrage` | `filterable` |
| `agregationLigne`, `agregationColone` | `groupable_rows`, `groupable_columns` |
| `affichageDefaut` | `visible` |
| `availableGroupingDateType` (`MINUTES`, `HEURES`, `JOUR`, `SEMAINE`, `MOIS`, `TRIMESTRE`, `ANNEE`) | `grains` |
| `slice` (`rows`, `columns`, `measures` with `uniqueName`) and `options.chart.type` | `view` |
| Types `Mnemo`, `UUID` | `string` |

Keys yamlboard doesn't use (`dashboard`, `async`, `dateTimePattern`, …) are ignored.

## Filters

Four kinds, each with its negation:

| Filter | Fields | SQL |
|---|---|---|
| `in` / `not_in` | any; the app offers it on text, integer and boolean fields | `col IN (…)` / `col NOT IN (…)` |
| `between` / `not_between` | the app offers it on date, timestamp and number fields; either bound may be left open | `col BETWEEN … AND …` / `NOT (…)` |
| `is_null` / `not_null` | any (*Empty* in the app) | `col IS NULL` / `col IS NOT NULL` |
| `contains` / `not_contains` | text fields (*Contains* in the app): one text, any case; `%` and `_` are plain characters | `CAST(col AS VARCHAR) ILIKE '%…%'` (DuckDB, PostgreSQL, Snowflake), `lower(…) LIKE lower(…)` elsewhere |

How they combine:

- Filters on **different fields** must all match (`AND`).
- On **one field**, inclusions are alternatives: `region in (North)` plus `region in (South)` is
  `region IN (North, South)`, and an `in` next to a `between` on the same field is `(… IN … OR … BETWEEN …)`.
  Exclusions all apply: `in (a, b, c)` plus `not_in (b)` keeps `a` and `c`.
- **Empty values**: `is_null` is an inclusion like any other (*empty or in March* is
  `(ts IS NULL OR ts BETWEEN …)`), `not_null` an exclusion. *(empty)* in a list does the same. Without them, an
  exclusion keeps NULL rows (`NULL NOT IN (…)` alone would drop them silently).
- **Timestamps and days**: a date as the upper bound on a `timestamp` field keeps the whole of that day
  (`col < day + 1`): `col BETWEEN '2026-03-01' AND '2026-03-01'` would keep only the rows at midnight.
  A value with a time of day is taken as written (see [Dates, times and UTC](#dates-times-and-utc)).

The same trap sits in report SQL: `where ts between :start and :end` with two date parameters loses the end
day after midnight. Let yamlboard apply the range instead:

```yaml
parameters:
  - {name: start, type: date, required: true}
  - {name: end,   type: date, required: true}
ranges:
  - {start: start, end: end, field: sample_time}   # the SQL does not mention :start or :end
```

The range is then a `WHERE` around the report's SQL, which the database pushes into it. Keep the parameters in
the SQL when it aggregates or limits rows before the range should apply.

## Dates, times and UTC

The backend works in UTC only, and every date or time it accepts is ISO-8601. The UI labels its date pickers
*(UTC)*; the rules below hold for the library and the command line just the same.

- **In.** A day is `YYYY-MM-DD`. A timestamp is `YYYY-MM-DDTHH:MM[:SS[.ffffff]]` followed by `Z` or `±HH:MM`,
  and is converted to UTC: `2026-03-01T01:00:00+02:00` is `2026-02-28T23:00:00Z`. A time without a zone,
  `01/03/2026`, `2026-3-1` or a space instead of `T` are refused with an error naming the parameter. A day given
  to a timestamp is its midnight UTC. Python `datetime` objects are converted to UTC; naive ones are taken as UTC.
- **Inside.** Values are bound as UTC, and every database session runs in UTC (`SET TimeZone = 'UTC'`, Snowflake's
  and Oracle's `ALTER SESSION`, MariaDB's `SET time_zone = '+00:00'`): `current_date`, `now()`,
  `date_trunc('day', …)` and zoned timestamp columns all mean UTC, whatever the server's zone. Store `timestamp`
  (without zone) columns in UTC; yamlboard cannot tell otherwise. SQLite has no session zone: its date functions
  are UTC already.
- **Out.** Result timestamps are UTC. The CSV and JSON downloads write `YYYY-MM-DDTHH:MM:SSZ` and
  `YYYY-MM-DD`; the chart's time axis is UTC, not the browser's zone.

## Time grains

A date grouped on rows or columns is cut into periods by a grain, one of the field's `grains`. Its default
follows the period the result covers: the **finest grain with at most 60 periods**, else the coarsest allowed.
With `grains: all`:

| Period shown | Default grain |
|---|---|
| up to 1 hour | minute |
| up to 2½ days | hour |
| up to 2 months | day |
| up to about 14 months | week |
| up to 5 years | month |
| up to 15 years | quarter |
| longer | year |

Periods are counted on the calendar, not by length: 60 days from mid-January touch 3 months, and a week
counts once it is touched (ISO weeks, Monday to Sunday).

The period shown is the report's date range on that field (`ranges` with its `field`), else its range
written in the SQL (`ranges` without a `field`), narrowed by a *between* filter on the field when it is
that field's only inclusion. With no such range, or an open end, the default is the `view` grain, else the
field's first grain.

On the board, a new period (a new range, or a filter on that date) resets the grain to its default; a grain
you pick holds until then. The grain control's tooltip shows the period it was chosen from. `default_view`
and the dev and lite previews use the same default.

## Datasources

`datasources.yml`, next to the reports (or `--datasources FILE`): one SQLAlchemy URL per name. `${VAR}` is
read from the environment, so no password is written in the file. Quote the URLs.

```yaml
default: "duckdb:///data/warehouse.duckdb"
files: "duckdb:///:memory:"      # then: sql: select * from 'data/*.parquet'
pg: "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/warehouse"
sf: "snowflake://reporting:${SF_PASSWORD}@myorg-myaccount/SALES/PUBLIC?warehouse=REPORTING_WH&role=REPORTER"
ora: "oracle+oracledb://reporting:${ORA_PASSWORD}@db:1521/?service_name=ORCLPDB1"
maria: "mariadb+pymysql://reporting:${MARIADB_PASSWORD}@db:3306/warehouse"   # mysql+pymysql:// for MySQL
lite: "sqlite:///data/app.sqlite"
```

Each database but DuckDB and SQLite needs its driver, an extra of the package (see [Install](#install)). What
differs between them:

| Database | Notes |
|---|---|
| DuckDB, PostgreSQL | Everything, as described in this README. |
| Snowflake | Unquoted names fold to upper case: field names match columns ignoring case anyway (see below). Sign in with a password from `${VAR}`, a key pair (`?private_key_file=…`) or single sign-on (`?authenticator=externalbrowser`). **Not tested on a Snowflake account yet**: its SQL is only checked as text. |
| Oracle | 12c or later (`FETCH NEXT … ROWS`). Unquoted names fold to upper case. Grains are `TRUNC(…, 'IW')` and so on: weeks start on Monday, as elsewhere. |
| MariaDB, MySQL | **No `median`**: MariaDB's is a window function only, so a report offering `median` on a MariaDB datasource is refused when the board loads. |
| SQLite | Dates are text: store them `YYYY-MM-DD` or `YYYY-MM-DD HH:MM:SS` (UTC), the form values are bound in and grains return. `median` needs SQLite 3.47 or later built with its percentile functions (Python 3.14's is); the map needs its math functions (`floor`). |

A DuckDB file is opened for each statement and closed after it: an open connection locks the file against
every other process, so the board never keeps a writer (a loader, a notebook) out between queries.

Connect with a **read-only account**. yamlboard rolls back every transaction, but the report SQL comes from
the YAML file and runs as written.

## Names and case

A field `name` matches its SQL column **ignoring case**: `orderDate` in the YAML finds `ORDERDATE`, `orderdate`
or a quoted `"OrderDate"`, whatever the database does with unquoted names. Before querying, yamlboard reads
the real column names (a query that returns no rows) and reports a field with no column, or with two columns
that differ only by case.

Output keys (the table, the CSV and JSON downloads) are **case-sensitive**: always the `name` exactly as written
in the YAML. A measure is named `<aggregation>_<name>`, e.g. `sum_amount`.

## The board

`yamlboard run` shows the reports. The chart and the rows get the room:

- **Import a folder**: started without a folder (`yamlboard run`, or the executable double-clicked), the board
  opens empty and asks for one in the sidebar; with reports shown, *Import another folder*
  replaces them. The browser uploads the folder (its YAML files, `datasources.yml`, `dashboards/` and anything else
  in it) into a temporary folder of the machine running yamlboard, for this session only: it is deleted on the next
  import or when yamlboard stops, with any dashboard saved into it. An imported folder runs its SQL on this machine,
  so that board listens on `localhost` only (`--server.address` overrides it, with a warning), and a board started on
  a folder, the one you serve to others, never offers the import. `--datasources` applies to the folder `yamlboard
  run` names, not to an imported one, and a relative path in `datasources.yml` is still read from where yamlboard
  was started.

- **Title line**: the report's name, then its icons: *Filters* (with the number active; the active filters
  are listed under the title), *About this report*, *Save this view*, *Back to the report's defaults* and *Open a
  saved view* (below).
- **Controls**, on one line: **View**: *Chart*, *Map* (a report with a `map` section) and *Detail* (*Pivot* too in advanced mode). Pick several to stack them, in that order: a
  chart with its rows below.
- **Parameters** (sidebar): a range is a **period ending now** (*Last hour*, *Last day*, *Last 7 days*,
  *Last month*, *Last 3 months*, *Last year*) or *Custom dates*. A period is kept by its name and turned into
  two bounds on every run, so it always ends now: never two dates that go stale. On `date` parameters it runs
  from the start's day to today (UTC), and *Last hour* is not offered; on two `timestamp` parameters it runs to
  the current minute, which the queries of that minute share in the cache (*Run* moves it on). Only the periods
  the report's rules allow are offered; it opens on the longest one a `max_days` / `max_hours` rule allows,
  else on *Last 7 days*. The caption under it shows the bounds used.
- **Group rows by** one field, **Split columns by** another (not for a pie or a donut), **Measures** (several: no split), and a grain
  for each date, picked from the period shown (see [Time grains](#time-grains)).
- **Hide partial periods** (with a date grain, off by default) leaves out the periods the result holds only part
  of, which read lower than the others for want of time: on *Last month* by day, the first day when the range
  starts mid-day, and today. A period is partial when it starts before the period shown (see
  [Time grains](#time-grains)) or ends after it or after now. The data tells too, with no range or an open end:
  the first period is partial when its data starts later after its start than in every other period (from 14:00
  on the first day, from midnight on the others), the last when its data stops earlier before its end; it takes
  three periods to compare. The card's subtitle counts the periods hidden.
- **A click on the chart filters the whole report**, as the *Filters* icon would: a bar or a stacked segment
  adds its row group and its split value, a slice its value, a line or a legend entry its series. A period
  becomes its whole range (a month: its first to its last day), *(empty)* the empty values. A second click adds
  its value to the same filter (*North or South*); remove them under *Filters*. Only when every field the
  chart can pick is filterable. The dashboards' charts do not filter: their filters are saved per chart.
- **Detail** pages the rows. Under the table, on one line: *Rows per page* (1, 5, 10, 50 by default, 200), the
  arrows with *Page n of N* between them, and the number of rows found. Each column header has two arrows,
  ascending and descending: a click on one sorts every row in the database by that column alone, back to page 1
  (clicked again, it unsorts); a Shift+click adds the column to the sort, after the others (or reverses it, or
  takes it out). The lit arrows show the sort, with each column's place in it when there are several. A click on
  the title goes ascending, descending, unsorted. The search icon of a filterable column opens a box under its title; Enter adds a filter on every row,
  shown under *Filters*: a text column's values containing the text (any case), on a number or a date the value
  (a date: that whole day) or a range, `10..20`, `>=5`, `<=9`, bounds included (`1 234,5` reads as 1234.5).
  The *Sort* icon in the card's header lists the sort's columns, each with its direction, to reverse, move or
  remove, and adds one (*Then by*); it shows how many there are, and pulses when a header changes the sort. A
  view file from before several columns (`"sort": "amount", "descending": true`) still opens. The *Columns* icon picks
  the columns shown and their order (the arrows move one left or right); a download holds the page shown,
  with those columns in that order. The *Number format* icon sets the decimals (2 by default, none on an integer
  column) and the separators (`1 234.56` by default, `1,234.56`, `1 234,56`, `1234.56`); a download keeps the
  values as the database returns them.
- **Full screen**: the :material/fullscreen: icon of the Chart, Map or Detail card shows that view alone across the
  window: no sidebar, no page header, no line of controls, the other views left out. The title line stays, with
  *Filters*: a filter added there applies as usual. The same icon brings the page back as it was.
- **Advanced mode** (sidebar, off by default) adds the *Pivot* view and the *SQL* of each result, with its
  run id, and **Auto-refresh** (off, 30 s to 15 min) with a refresh button: both run the queries again, past the
  cache, for a log still being pulled (`fetch --follow`) or a table still being written.
- **Clock**: `--today 2026-08-17` on `run` and `dev` (or `YAMLBOARD_TODAY`) sets the board's today, for data that
  stops on a known day, such as an export: every period ends on that day (at 23:59 UTC on timestamps, the same all
  day), so *Last year* is that day's year, in reports and dashboards alike; the captions say the clock is set.
  `fetch` and `cases` keep the real clock.
- **Cache**: a query result is reused for 600 s (60 s on the dev app's *File* page); `--cache-ttl SECONDS` on
  `run` and `dev` changes it, `0` turns it off.
- **Results** sit in cards: a title built from the choices (*Sum of Amount by Order date (month), split by
  Region*), the number of groups or rows, a *Download* menu on the right. Bars and slices of a date take one
  band per period (`2026-03`, `2026-W10`, `2026-Q1`); lines and areas keep a time axis, one tick per period.
  Series colours avoid red, which the app keeps for errors, unless the report or you pick it: the *Colours*
  icon on a chart changes the colour of one series (a value of the split, a pie slice, or the single series),
  over the report's `colors`: one click on a quick colour (the palette, red, dark red, bright green, grey), or any
  colour in the picker (click its swatch again to apply it); *Reset colours* goes back to them. With several
  measures, it colours a measure.
- **Format** (the chart's :material/tune: icon, not on a pie or a donut): *Empty cells* (gaps, zero, connect), each
  measure's chart and axis when there are several, and each axis's minimum, maximum, log scale, display units,
  decimals and text before and after (see [Charts](#charts)). It opens on the view's; *Reset the format* goes back
  to it. A setting the axis cannot take (a minimum above the maximum) is not applied, and said so under it.
- **Theme**: `yamlboard run` and `dev` start Streamlit on a light theme, navy (`#174D98`) for the selected
  controls and blue-grey (`#EEF3F8`) for the sidebar, the colours of the icon. A `STREAMLIT_THEME_*` variable or
  a `--theme.*` option overrides them (a `.streamlit/config.toml` does not: Streamlit ranks the environment
  above the file).
- **Downloads**: CSV and JSON (dates as ISO-8601 UTC strings), Excel (real dates and numbers, in UTC).
- **The page address** holds the report, the chart type, the row and column groups and the measures
  (`?report=Sales&sales:chart=Donut&sales:row=Region`: the labels shown, and `?report=audit - Cost` for a report in a folder), so a bookmark or a shared link reopens them. The rest
  stays out of the URL, which browsers and proxies limit in length.
- **Saved views** (title line): *Save this view* writes the report's choices to a JSON file (views, chart,
  groups, measures, grains, partial periods hidden, colours, the chart's format, filters, period, detail columns and their order, sort, page size,
  the graph's steps per line and number format); *Open a
  saved view* applies one and opens its report, so you can come back to a view later or hand it to someone.
  A period is saved by name, so *Last 7 days* ends when the view is opened; custom dates and other parameters
  are not saved. An opened view is checked against the report as it is now: what it no longer allows is
  skipped, and listed. Each report keeps its choices for the session when you switch to another and back.
- **Kept in the browser**: the board also writes a saved view's choices of every report opened, and the report
  shown, to the browser's local storage, so the next visit opens each report as it was left (a notice says so).
  A report the page address sets a choice of (or a dashboard's chart opened) takes none of its stored choices, so a
  shared link opens as shared; a link that names only the report keeps them. *Back to the
  report's defaults* (title line) drops the report's choices: its view as its YAML sets it. Kept per browser and
  per folder of reports, on the reader's machine only; clearing the site's data forgets them. The board only:
  not the dev app, nor lite.

## Dashboards

The *Dashboards* page (top of the board, next to *Reports*) shows a grid of charts, each a report seen through
a saved view: its chart, groups, measures, grains, colours, the chart's format, filters and period. Only the charts: no detail, no
pivot. A dashboard is a JSON file in the reports directory's `dashboards/` (and its sub-directories, listed as
*folder - name*, as reports are):

![A yamlboard dashboard: stacked monthly sales by region, orders by product as a donut, database activity by wait class](https://raw.githubusercontent.com/JeanMichelDurand/yamlboard/main/docs/images/dashboard.png)

```json
{
  "yamlboard_dashboard": 1,
  "name": "Overview",
  "description": "Optional, under the name.",
  "grid": {"columns": 2, "height": 300},
  "cells": [
    {"view": "views/sales-by-region.json"},
    {"report": "sales", "title": "Orders by product", "view": {"chart": "donut", "row": "product", "measures": ["count"]}},
    {"report": "ash-activity", "title": "Database activity by wait class", "width": 2}
  ]
}
```

| Key | Meaning |
|---|---|
| `name`, `description` | The page's title and the line under it; no name: the file's |
| `grid.columns` | Charts per row, 1 to 6 (default 2) |
| `grid.height` | Each chart's height in pixels, 150 to 1200 (default 320) |
| `cells` | The charts, filling the grid row by row |
| `cells[].view` | A saved view file (*Save this view*), by its path from the dashboard's directory, or one report's part of such a file written in; none: the report's own view |
| `cells[].report` | The report's `id`; taken from the view file when the cell names one |
| `cells[].title` | The chart's title (default: the report's) |
| `cells[].width` | How many grid columns the chart takes (default 1); a cell that no longer fits its row starts the next one |
| `cells[].height` | The chart's height in pixels, 150 to 1200 (default `grid.height`) |
| `settings` | The dashboard's settings, for every chart: `period` (a period ending now, `last_7_days`…, or `custom` with `start` and `end`, `YYYY-MM-DD`), `grain` (`day`…`year`, on the chart's date fields that offer it), `chart`, `hide_partial`, `trim_empty`. None set: each chart's view decides |
| `cells[].settings` | The chart's own settings, same keys, over the dashboard's |
| `variables` | Filters on the whole dashboard, `[{"field": "region", "values": ["North"]}]`: each chart whose report filters on the field is filtered on it, in place of its own filter on that field; no values, no filter |
| `colors` | A value's colour on every chart of the dashboard, by field: `{"region": {"North": "#d00000"}}`. Without one, a value takes the first chart's colour for it (in grid order, from its view), else the first report's `colors` on the field, on every chart split by the field or with it as slices. A chart with one series keeps its own |

**On the page.** Above the grid, the dashboard's *Period* and *Grain* ("Each chart's own" leaves them to the
views) and one filter per variable; on each chart, its own settings (:material/tune:: period, grain, chart, hide
partial periods, trim empty periods), over the dashboard's, and *Back to the dashboard's*. What a chart cannot take
(a period its report's rules refuse, a grain its field does not offer, a variable on a field it has not) is left
out, and a *not applied* badge says what. *Edit layout* moves (arrows), sizes (width, height) and removes the
charts (*Put back* returns one), sets the charts per row and the default height, picks the variables'
fields, and gives a value its colour on every chart (:material/palette:: a field, one of its values, a quick
colour or any; *Reset colours* goes back to the charts' own). The page keeps all of it per dashboard while the session lasts, starts over when the file changes, and
:material/restart_alt: goes back to the file. :material/download: saves the dashboard as the page shows it: put
the file in `dashboards/`, in place of the old one, to make it everyone's.

A cell's view is checked as an opened view is: what the report no longer allows is skipped, and a badge on the
cell lists it. A cell that cannot be drawn (no such report, a missing view file) says why, and the others are
drawn. The grid is laid out whole first, each cell's title and an empty slot of the chart's height; the cells'
queries then run four at a time, and each chart fills its slot as its result comes. On a DuckDB file they run
one at a time, as every statement of the app does: the connections one process opens to a file share its
`memory_limit`, which four heavy statements at once can run out of where each alone spills to disk. When the page
reruns (a widget changed), the queries still waiting for their turn are dropped; one already running ends. A period ends when the dashboard is shown; custom dates are not saved, so a cell saved with them opens on
the report's default period. The *Open on the Reports page* icon (↗) of each cell opens its view on the *Reports* page.

Two icons on the title line. *Make a dashboard* (+) takes a name, the charts per row and saved view files, in
the order of the grid, and shows the dashboard at once, its views written in. *Open a dashboard file* (folder)
shows one from your disk; its views must be written in, since a file from your disk cannot point at others. A
dashboard shown that way is in no file of `dashboards/` yet: listed as *(not saved)*, it has a *Save* (download)
icon on its title line; put the file in `dashboards/` to list it for everyone. A view file is read only inside the
dashboards' directory. The example is
[`examples/reports/dashboards/overview.json`](examples/reports/dashboards/overview.json).

## Run log

Logging is compulsory. Each statement run on a database gets a UUID. The `yamlboard` logger writes it with the
connection as `datasources.yml` writes it (`${VAR}` kept, password hidden), the SQL and its binds, then the rows and
the time; a failed run is a `WARNING`. A `${VAR}` in the password or the query string (a token, a key) is a secret:
its value is never written to the log or shown in an error, and a driver message that quotes it shows `${VAR}` in
its place. A `${VAR}` elsewhere (a host, a port, a path) is not hidden.

- **Where:** `logs/` in the directory you start yamlboard from (git-ignored), or another directory with
  `--log-dir DIR` (`YAMLBOARD_LOG_DIR`). The board writes `yamlboard.log`, the dev app `yamlboard-dev.log`,
  rotated at 10 MB, five old files kept. The records go to stderr too.
- **No log, no app:** before starting, yamlboard creates the directory if it is missing, checks its write
  permission and opens the log file. If any step fails, it prints why and exits with code 2.
- `YAMLBOARD_LOG_LEVEL=WARNING` keeps only the failures.

A run that fails (a missing database, a lock, a SQL error) shows the database's message and its run id in place
of the result, not a traceback.

In advanced mode, the *SQL* expander under a result shows its run id. A result read from the cache (see
`--cache-ttl`) shows the id of the run that produced it.

```text
2026-10-02T11:14:06.780+00:00 INFO yamlboard [report=sales view=Detail] run 1293ca53-… on duckdb:///:memory:
SELECT … LIMIT 50
-- binds: {'start': datetime.date(2025, 10, 1), 'end': datetime.date(2026, 10, 2)}
2026-10-02T11:14:06.783+00:00 INFO yamlboard [report=sales view=Detail] run 1293ca53-…: 50 rows in 0.004 s
```

### Who ran what

Each run's lines carry, in brackets after `yamlboard`, the report and the view it was run for: `view` is `Chart`,
`Pivot`, `Chart+Pivot`, `Map`, `Graph` or `Detail`, or `Dashboard` with `dashboard=<its name>`. A run with no view
(the columns' probe, a filter's values) has only the report. On a board with [access control](#access) they also
carry the reader:

- `sub`: the ID token's subject, the reader's stable id with that provider;
- `tid`: the Microsoft Entra ID tenant, on a Microsoft sign-in;
- `email`: only an address the provider vouches for (the same rule as access: Google's `email_verified`, Entra ID's
  sign-in name), never one the reader can type in.

Without `access.yml` nobody signs in and no reader is logged. A result the cache serves (see `--cache-ttl`) runs
nothing, but is logged too, with the reader who saw it and the id of the run that produced it:

```text
2026-12-02T10:05:00.000+00:00 INFO yamlboard [sub=Ab3x… tid=0a1b… email=bob@example.com report=sales view=Chart] run 1293ca53-… served from the cache
```

Values are percent-encoded (a space is `%20`). Times are UTC, in ISO 8601 with their offset
(`2026-12-23T11:21:04.123+00:00`), since yamlboard 1.4. Logs written before it carry Python's local `asctime`
(`2026-10-02 11:14:06,780`): `yamlboard log`, `yamlboard fetch` and the dev app's *Python logging* format still read
them, as the local time of the machine reading them.

`yamlboard log` reads the log back, its rotated files included, and lists one line per run, oldest first: time,
reader (the email, else the subject), tenant, report, view, dashboard, outcome (`ok`, `failed`, `dropped`,
`cached`, `unfinished`), rows, seconds and run id.

```bash
yamlboard log                                   # every run in logs/yamlboard.log*
yamlboard log --since 7d --reader bob@example.com
yamlboard log --since "2026-12-01 14:00" --report sales --format csv > runs.csv
yamlboard log --log-dir /var/log/yamlboard --file yamlboard-dev.log
```

`--since` takes a duration back from now (`2h`, `7d`) or a time, UTC unless it carries an offset; `--reader` an email or a
subject, case ignored; `--report` a report id. A run whose start is in a file already rotated out is not listed,
unless it failed: a failure is listed from its `WARNING` line alone, so `YAMLBOARD_LOG_LEVEL=WARNING` still lists
who failed what. Inside a record, a line that starts with a date (a database error quoting a value) is indented, so
it is never read as a run of its own.

## Access

Readers sign in with their work account, Microsoft Entra ID (Azure AD) or Google, and each one sees only the reports
their account allows. Add `access.yml` (or `access.yaml`, not both) next to the reports and install the `auth` extra
(`pip install "yamlboard[auth]"`; the executables have it: without it the board stops and says so). Without
`access.yml`, nobody signs in and every report shows to whoever reaches the board, as in 1.2: a report naming
`rights` then shows to everyone too, and `yamlboard validate` and the board's sidebar warn about it.

```yaml
# reports/access.yml
providers:                 # each [auth.<name>] of secrets.toml, with its button's label
  microsoft: Microsoft
  google: Google
tenants: [00000000-0000-0000-0000-000000000000]   # Entra ID: only these tenants' accounts (required with Entra ID or roles)
allow:                     # who may open the board; left out, anyone the providers sign in
  domains: [example.com]
rights:                    # a report's `rights: [dba]` shows it only to the holders of dba
  dba:
    roles: [yamlboard.dba] # Entra ID app roles
    groups: [9a1c2f4e-0000-0000-0000-000000000000]  # Entra ID group object ids
    emails: [ana@example.com]
    domains: [ops.example.com]
```

A report without `rights` shows to every reader the board lets in; a report with `rights: [dba, finance]`, to the
holders of either. A dashboard drops the charts of reports the reader may not see, and a dashboard left with none
is not listed. `yamlboard validate` checks `access.yml` and refuses a report naming a right it does not define
(nobody could ever see it).

`tenants` is required with a Microsoft Entra ID provider (one whose `server_metadata_url` is on
`login.microsoftonline.com`) and with any `roles`: the board refuses to start without it. Any organisation can
register its own tenant and give its users an app role named `yamlboard.dba`, so app roles and the Entra sign-in
name count only from the tenants listed. `tenants` binds Entra ID only: Google and other providers send no tenant,
so with several providers, restrict who comes in with `allow` (`yamlboard validate` warns when it is missing).

The providers go in `.streamlit/secrets.toml`, in the folder you start `yamlboard run` from (Streamlit's
[authentication](https://docs.streamlit.io/develop/concepts/connections/authentication)):

```toml
[auth]
redirect_uri = "https://board.example.com/oauth2callback"   # the board's address + /oauth2callback
cookie_secret = "a long random string"                       # python -c "import secrets; print(secrets.token_hex(32))"

[auth.microsoft]
client_id = "..."
client_secret = "..."
server_metadata_url = "https://login.microsoftonline.com/<tenant id>/v2.0/.well-known/openid-configuration"

[auth.google]
client_id = "..."
client_secret = "..."
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
```

- **Microsoft Entra ID:** App registrations → New registration, single tenant, redirect URI (Web) =
  `redirect_uri`; Certificates & secrets → a client secret. For `roles`, App roles → create `yamlboard.dba`… and
  assign users or groups in Enterprise applications. For `groups`, Token configuration → Add groups claim (past 200
  groups Entra sends none: use app roles).
- **Google:** Google Cloud console → APIs & Services → Credentials → OAuth client ID (Web application), redirect
  URI = `redirect_uri`. Google's ID token carries no groups: give rights by `emails` or `domains` (the Workspace
  domain, `hd`).
- **Any OpenID Connect provider** (Okta, Auth0, Keycloak…) works the same way: its `server_metadata_url`, and the
  `groups` claim if it sends one. `roles` count only from the Entra ID tenants in `tenants`.

What the board trusts: an email only when the provider vouches for it (`email_verified` on Google; on Entra ID the
tenant's sign-in name, `preferred_username`, never the free `email` claim). A broken `access.yml` or a provider
missing from `secrets.toml` stops the board: it never falls back to showing every report. The dev app and
yamlboard lite have no sign-in: the dev app listens on this machine only.

A reader's ID token is read when they sign in and kept in Streamlit's sign-in cookie, valid 30 days (Streamlit
1.61 to 1.64). A change to `access.yml` applies within a minute to every reader; a change made in Entra ID (a
group or an app role taken away) applies only when the reader signs in again, at the latest when that cookie
expires. To shut someone out at once, remove them through `access.yml` (`allow`, `emails`), or change
`cookie_secret` in `secrets.toml` and restart the board: every reader signs in again.

### Row-level security

One report for every audience: each signed-in reader sees only their rows. `access.yml` maps what the reader's
account vouches for to named lists of values, and the report's SQL binds them as `:reader_<name>`:

```yaml
# reports/access.yml
reader:
  regions:                       # the report binds :reader_regions
    - values: [North]
      emails: [ana@example.com]
    - values: [South, East]
      groups: [9a1c2f4e-0000-0000-0000-000000000000]
    - values: [North, South, East, West]
      roles: [yamlboard.sales-global]  # Entra ID app roles: needs `tenants`, as in `rights`
```

```sql
select order_date, region, amount from sales
where region in (:reader_regions)
```

- A reader's list is the union of the `values` of every rule matching them; rules match as `rights` do, trusting
  only what the provider vouches for (see above). `:reader_email` is built in: the reader's trusted email, alone.
- A reader no rule matches gets **no rows**, never all of them: the list is empty and `IN (NULL)` matches nothing.
  The report says so: "Your account gives you no rows in this report."
- A reader value is only ever a list inside `IN (…)` or `NOT IN (…)`; the report does not load otherwise. Each value
  is its own bind (`IN (:yb_r_regions_0, :yb_r_regions_1)`), never SQL text, on every database. Keep it a plain
  `AND` condition of the `WHERE`: wrapped (`coalesce(… in (:reader_regions), true)`, `… is not true`, an `or`), it
  can give a reader with no values every row. The run log writes the values as `<reader value>`.
- A report binding a reader value needs sign-in: without `access.yml`, `yamlboard validate` fails and the board does
  not offer it. A reader value `access.yml` does not define fails `validate` too. The dev app and yamlboard lite
  have no sign-in, so they refuse such a report; `yamlboard sql REPORT -r regions=North,East` shows its SQL for
  given values.
- Results are cached per query and binds, so one reader's rows are never served to another. Dashboards and saved
  views run the report with the same reader's values; neither can set one (a `reader_…` setting is refused).

`examples/rls/` is a complete folder: `access.yml`, a report, its datasources. Design notes:
[docs/design/row-level-security.md](docs/design/row-level-security.md).

## Command line

```bash
yamlboard validate reports/                     # exit 1 if a file does not load
yamlboard check reports/ [-p [REPORT_ID:]NAME=VALUE] [--probe-only]   # run each report on its database (below)
yamlboard sql reports/sales.yml -p start=2026-01-01 -p end=2026-06-30 --dialect postgresql
yamlboard sql reports/regional.yml -r regions=North,East   # a report of each reader's rows, for these values
yamlboard run [reports/] [--datasources FILE] [--log-dir DIR] [--cache-ttl SECONDS] [--today DAY] [streamlit options]
                                                # no folder: start empty, import one from the sidebar
yamlboard dev [--url CONNECTION | --file PATH] [--yaml REPORT.yml] [--log-dir DIR] [--cache-ttl SECONDS] [--today DAY] [streamlit options]
yamlboard export sales --reports reports/ --format csv -o sales.csv   # a report to a file, no browser (see below)
yamlboard lite site/                            # write yamlboard lite, a static site (see below)
yamlboard fetch vm1 vm2 --path /var/log/app --pattern 'app.log*' --last 2h   # see "Production logs"
yamlboard cases [--delete NAME]                 # the cases fetch made; every command deletes the expired ones
yamlboard log [--since WHEN] [--reader WHO] [--report ID] [--format table|csv] [--log-dir DIR]   # who ran what, when
```

### Reports in CI

`yamlboard validate` reads the YAML only: a column renamed in the database, or SQL another database does not
accept, shows only when a reader opens the report. `yamlboard check` runs each report on its datasource, in two
steps. First a probe: the report's SQL wrapped in `WHERE 1 = 0`, so no row comes back. It fails when the SQL does
not compile there or a field names no column of the result. Then the default view, the aggregate a reader sees
first (skip it with `--probe-only`). Run it from CI on a staging database, with one of the templates of
[`examples/ci/`](examples/ci):

| File | Copy it to |
|---|---|
| [`github-actions.yml`](examples/ci/github-actions.yml) | `.github/workflows/reports.yml` |
| [`gitlab-ci.yml`](examples/ci/gitlab-ci.yml) | `.gitlab-ci.yml`, or include it |

```bash
yamlboard check reports/ -p start=2026-12-01 -p end=2026-12-07 -p ash-activity:datedeb=2026-12-06
```

`-p NAME=VALUE` goes to every report that declares `NAME`, and `-p REPORT_ID:NAME=VALUE` to one report only. A
parameter given neither keeps its `default`; a required one without a default fails its report, as does a
`REPORT_ID:NAME` the report does not declare. A report that binds a reader's values (row-level security) runs
as a reader with none: `IN (NULL)`, no rows, but its SQL and columns are checked. The exit code is 1 when any
report fails. Every statement is rolled
back, as on the board, but give CI a read-only login all the same. The password comes from a CI secret through
`${VAR}` in `datasources.yml`, and the job runs the pull request's own code with it: the GitHub template asks for
required reviewers on its `staging` environment, the GitLab one for a protected variable. The runner must reach
the staging database: in practice a runner inside its network.

## Scheduled exports: `yamlboard export`

```bash
yamlboard export REPORT --reports DIR --format csv|xlsx -o PATH [--view aggregate|detail] [-p NAME=VALUE ...] [--rights NAME[,NAME]] [--datasources FILE] [--log-dir DIR]
```

Runs a report headless and writes the file. It is the board's own code: the report's SQL, the query builder with
every value bound, the parameters coerced and checked by the report's `rules`, the `datasources.yml` of `--reports`.
`REPORT` is a report id of that folder, or a report file in it.

- `--view aggregate` (default): the view the report opens on (its `view:` block, with its filters and `hide_partial`),
  one row per group. `--view detail`: the visible fields' rows, 10,000 at most. Map and Graph are not exported.
- A range parameter you leave out takes the period the board opens on (for example the last 7 days, ending now).
- Excel files have one sheet named after the view, and timestamps as UTC without a zone. CSV timestamps are ISO 8601 in UTC.
- The file is written whole under a temporary name, then renamed: a reader never sees half of one. A failed run
  leaves the file of the last good run where it was: let the scheduler's exit code, not the file, say whether today's
  run worked. The extension must match `--format` (`.csv`, `.xlsx`).
- A detail export is sorted by every field, so a file cut at 10,000 rows holds the same rows each run.
- Nothing is printed on success. A failure prints one line on stderr (never the SQL), and the run is logged in
  `yamlboard-export.log` of the log directory, with `reader=export`, the report and the view.

**Access.** Nobody is signed in, so `access.yml` is read as follows. No `access.yml`: every report exports. A report
that names no `rights`: exports. A report that names `rights`: refused (exit 4) unless the command says which
right it acts under, `--rights dba`, a right defined in `access.yml`, held by the report. A report that binds the
reader's values (`:reader_<name>`, row-level security) is always refused: with no reader it would return every row
or none, and a schedule must not do either silently. A broken `access.yml` stops the export (exit 2).
Whoever runs the command can read the report files and the credentials of the datasources already: the right you
name in the schedule is a record of intent, not a barrier.

| Exit | Meaning |
|---|---|
| 0 | written |
| 1 | the database failed (connection, SQL), or an unexpected error (the log has the trace) |
| 2 | usage or configuration: unknown report or view, invalid parameter, broken report, datasources or `access.yml` |
| 3 | written, but cut: more than 10,000 groups or rows |
| 4 | refused by the access rules |
| 5 | the file could not be written |

A scheduler can retry on 1, alert on 2, 4 and 5, and decide for itself whether a cut file (3) is a failure.

Linux, every weekday at 06:30 (cron; `%` must be escaped in a crontab):

```cron
30 6 * * 1-5  cd /srv/reports && /opt/yamlboard/bin/yamlboard export sales --reports /srv/reports --format xlsx -o /srv/out/sales-$(date +\%F).xlsx --log-dir /var/log/yamlboard || echo "sales export failed: exit $?" | mail -s "yamlboard export" ops@example.com
```

Windows, every weekday at 06:30 (Task Scheduler; run it once by hand first, from the same account, to see the exit code):

```bat
schtasks /Create /TN "yamlboard sales export" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 06:30 ^
  /TR "cmd /c yamlboard export sales --reports C:\reports --format csv -o C:\out\sales.csv --log-dir C:\logs"
```

The task's *Last Run Result* shows the exit code (`0x0` on success, `0x4` refused).

## Dev app

`yamlboard dev` is the report writer's tool, a local web page in three tabs. Its source is a database or a
file (see [File sources](#file-sources)).

- **Schema**: the tables and views the connection can see; select one for its columns and types,
  then *Query this table*. With a file, the **File** tab replaces it.
- **Query**: run any SQL on its first rows (100 by default, up to 10,000). `:name` binds get a type and a
  value. Each column shows the field type it would get. *Draft the YAML* writes a report from the query:
  one field per column, every `:name` a required parameter.
- **Report**: edit a report YAML (drafted, or uploaded in the sidebar), see whether it loads and what each
  field allows, *Download* the file. *Test its SQL* sends the report's query back to the Query tab. Under the
  editor, the report **as `yamlboard run` shows it**, on the connection in the sidebar: parameters (opening on
  the values tested on the Query tab), filters, views (Chart, Map, Detail), chart type, grains, colours, the
  detail's sort, full screen, saved views, and the *Advanced mode* toggle in the sidebar. What you see there is
  what the report's readers will see. Full screen leaves the report's card alone on the page: the editor and the
  checks come back with it. The **Map** section picks the fields that place a row (latitude, longitude, the label
  a single place shows): the report below takes them at once, so the *Map* view can be tried before the YAML is.
  The YAML and the page follow each other. The fields table is editable: type, *Shown* (in the detail), *Filter*,
  *Rows*, *Columns*, grains and measures. The report's controls open on the YAML's `view`, and follow a hand edit
  of it. *Update the YAML* writes both back: the table into `result_columns` (only when it was edited; canonical
  keys, defaults left out, labels and colours kept) and the chart, groups, measures (each one's chart and axis),
  grains, filters, *Hide partial periods*, empty cells and axes into `view`, the map's fields into `map` (taken
  out with no latitude or longitude). Only those sections are rewritten (their comments go with them), the rest of
  the file stays as typed. Not written: the period, the views picked, the detail's options and a value's colour on
  a split (set it in the field's `colors`); the colour of a chart with one series is the view's `color`. A change
  the report refuses (a field unticked that the view still groups by) is explained and nothing is written.
  *Save* writes the YAML to the *File* path, on this machine (`--yaml`'s file by default; an existing file is
  replaced), *Download* sends it to the browser.

The draft's permissions follow the column types: text and booleans filter and group; dates and
timestamps group by grain; numbers sum, average and so on; a number named as an identifier (`id`, `customer_id`,
`customerId`, `Identifiant`, `identifier`, `uuid`, `guid`) only counts distinct values. Over time, the chart is
split by the first text column with at most 8 values in the preview, one per palette colour; with none, it is
not split. Number columns named as a latitude and a longitude (`lat`, `site_latitude`, `lng`, `lon`,
`longitude`…) make a `map`, labelled by the first text column; they are never the view's measure. Review them
before publishing the file.

The connection, in the sidebar or with `--url`:

| You type | Opens |
|---|---|
| `duckdb:///data/w.duckdb`, `postgresql+psycopg://user:${PGPASSWORD}@host/db` | that SQLAlchemy URL, as written |
| `jdbc:postgresql://host:5432/db?user=rep&password=${PGPASSWORD}` | `postgresql+psycopg://rep:…@host:5432/db` |
| `jdbc:duckdb:/data/w.duckdb`, `data/w.duckdb` | the file, **read-only** (`jdbc:duckdb:` alone: in memory) |

The dev app runs whatever SQL is typed in. Every statement is rolled back, but connect with a read-only
account all the same, and keep the app on your own machine: it is not for report readers. It listens on
`localhost` only; `--server.address` overrides that, with a warning, since whoever reaches it runs SQL,
reads this machine's files and, through `${VAR}` in a typed URL, its environment variables.

### File sources

*Source: File* in the sidebar, or `--file PATH`, reads a file on this machine with an in-memory DuckDB.
Type its path (Enter opens it) or browse with the folder icon: the app's machine, from the opened file's
directory.
A glob (`/var/log/app/*.log`) reads every match as one; `.gz` files are read too. The format comes from the
extension, or is chosen:

- **CSV, JSON (array or one object per line), Parquet**: the *File* tab shows the columns, their field types and
  the first rows; *Query this file* starts a query with `read_csv`, `read_json_auto` or `read_parquet`. A CSV
  file's dialect (delimiter, quote, header, date formats) is found once, when it opens, and written into the
  `read_csv` options, so no statement looks for it again: on a file of 241 columns and 2,430 lines, a statement
  takes 0.09 s instead of 0.37 s. The column types are still detected on each read. A report on a file that is
  rewritten with another delimiter or date format later can go back to `read_csv_auto('…')`.
  A file that is not UTF-8 (a CSV saved by Excel on Windows) is read as `cp1252`, or `latin-1` where DuckDB
  cannot load its `encodings` extension (offline, in lite): a € or œ then shows wrong. A file delimited by
  something other than commas is also tried with a decimal comma (`1,5`), kept when more columns read as
  numbers. The sidebar says when either applies; both stay in the `read_csv` options.
- **A log** (any other file): one row per line, cut into columns by a pattern. Pick a format (Apache / Nginx
  combined or common, syslog RFC 5424 or RFC 3164, Python logging, which yamlboard's own log uses, or ISO time,
  level, message), or write a *Custom pattern*. Each named group `(?P<name>…)` becomes a column; give it a
  type (text, integer, number, timestamp) and, for a timestamp, a `strptime` format (empty: ISO 8601, UTC
  when it has no offset). The tab shows how many lines match, a few that don't, and the first rows. A value
  that doesn't convert is empty, not an error.

The query is plain DuckDB SQL holding the file's absolute path, so a report drafted from it runs on the board
on a `duckdb:///:memory:` datasource, as long as the file stays there. Patterns run on RE2: no lookaround and no
backreference. A line that doesn't match is left out, so a multi-line entry (a stack trace, a SQL statement)
keeps its first line only, unless **Stack traces** is on: such a line then continues the entry above it, in a
`trace` column (its lines joined by newlines), across the files of a glob too.

## Production logs: `yamlboard fetch`

For a production bug, when the log platform samples or drops the INFO lines: pull the whole logs of a time window
from the VMs, once, and analyse them here.

```bash
pip install "yamlboard[ssh]"   # paramiko
yamlboard fetch vm1 vm2 --path /var/log/myapp --pattern 'app.log*' \
    --from '2026-10-08 13:00' --to '2026-10-08 15:00' --dry-run     # what would be read: nothing pulled
yamlboard fetch vm1 vm2 --path /var/log/myapp --pattern 'app.log*' --from '2026-10-08 13:00' --to '2026-10-08 15:00'
yamlboard dev --file '~/yamlboard-cases/20261009-1012-vm1/*/*.log.gz'   # the command fetch prints
```

- **On the VM** nothing is installed and nothing is written: the VM's own `python3` (3.10 or later, standard
  library only) runs a script sent on stdin, under `nice -n 19` and `ionice -c3` where it is allowed. It opens
  only the files whose period overlaps the window (from their modification time and first timestamp), keeps the
  entries in the window, and sends them back gzip-compressed; a `.gz` inside the window travels as it is.
- **Rotated logs**: the live `.log`, `.log.1`, `.log.2.gz`, `dateext` names, `delaycompress`, `copytruncate`: a
  file is known by its first bytes, whatever its name and compression. A `.gz` that logrotate is still writing
  is read up to where it is complete, never passed on broken.
- **Entries**: a line that starts with a timestamp, and the lines after it that do not (a stack trace): kept or
  left out whole. The timestamp is recognised: ISO 8601 (with or without `T`, fraction, offset, brackets), the
  access log's `[08/Oct/2026:14:02:11 +0200]`, JSON lines (`@timestamp`, `timestamp`, `time`, `ts`…; ISO, epoch
  seconds or milliseconds) and syslog's `Oct  8 14:02:11` (its year from the file's date); else give
  `--time-format` (strptime). A time without an offset, in the logs or in `--from`/`--to`, is the VM's local time.
- **Window**: `--from` and `--to`, or `--last 2h` on the VM's clock, or `--all` (every file: on purpose only).
  `--grep REGEX` keeps the entries whose first line matches.
- **Login**: `[user@]host[:port]` or a `~/.ssh/config` alias (HostName, User, Port, IdentityFile are read); a key
  (`--key`, the agent, `~/.ssh`'s keys) or `--password`, typed in at the prompt, never stored and never on the
  command line. The host must already be in `~/.ssh/known_hosts` (or `--known-hosts`): an unknown host is refused,
  never trusted on first use. No SSH compression: what travels is gzip already.
- **Limits**: `--max-bytes 2GB` for the whole case, `--timeout 30m` per pull. A pull cut by a limit or by Ctrl+C
  keeps what came, cut back to a valid gzip file, and is marked in the manifest.
- **Follow**: `--follow 60s` (no `--to`) keeps the connection open and pulls what was added every minute, until
  Ctrl+C or the case expires. Only the new lines travel, through rotations too, each pull in a new part. On the
  board, *Auto-refresh* shows them.
- **Cases** land in `~/yamlboard-cases/<name>/` (or `$YAMLBOARD_CASES`): a folder per host
  (`part-0001.log.gz`, …) and `manifest.json`: who pulled what, when, from where, what was read of each file, the
  bytes. A case is kept **24 hours at most** (`--ttl` shortens it): production logs can hold personal data. Every
  `yamlboard` command deletes the expired cases first, and an expired case is not read even before; to delete them
  with no command run, put `yamlboard cases` in a timer.

### yamlboard lite: in the browser

`yamlboard lite DIR` writes the dev app's file side as a static site, for local log and data analysis with
nothing to install: open the page, drop a file in. It runs on [stlite](https://github.com/whitphx/stlite)
(Streamlit on Pyodide) and DuckDB-WASM, entirely in the browser tab, so **the file never leaves the machine**.
The `lite` workflow publishes it on GitHub Pages at each push to `main`:
**<https://jeanmicheldurand.github.io/yamlboard/>**. Locally, `python -m http.server -d DIR` serves it (a browser
will not run it from `file://`). `--url https://host/path/` names where it will be published: the page then links to
itself as canonical, and the site gets a `sitemap.xml` (to submit in Google Search Console) and an `llms.txt`.

It has the same *File*, *Query* and *Report* tabs, on CSV, JSON, Parquet, logs and DuckDB database files (a
*Schema* tab then lists their tables). The *Report* tab shows the report as the board does, under its YAML: chart,
pivot, map, detail with its sort and search, filters, full screen, downloads, saved views. What differs:

- **No database server.** A browser cannot open a PostgreSQL connection; a DuckDB file is opened read-only.
- **A copy, not a path.** The page reads its own copy of the file, so *Draft the YAML* asks for the file's path
  on your machine and writes that into the report; the *Report* tab maps it back to the copy to run the view.
  No glob over several files: one file at a time.
- **Report tab.** The fields table is read-only (edit `result_columns` in the YAML; *Update the YAML* still writes
  the map and the view). No auto-refresh or refresh button: the file does not change once opened, and each result
  is kept for the session. A view's downloads are built as the page draws, not on click: Excel up to 20,000 cells (rows ×
  columns).
- **Browsers.** The report waits for each query inside Python, which takes JSPI (Chrome, Edge). Elsewhere the page
  draws again once per new query: the same report, more slowly.
- **Memory.** The tab holds the file several times over (up to 1 GB per file is accepted); a log of a few
  hundred MB is the practical limit.
- **Versions.** Streamlit 1.62 and DuckDB 1.4 (DuckDB-WASM 1.32), pinned in `lite/build.py`; first load fetches
  them from jsDelivr (about 10 s), then the browser caches them.

## Library

```python
from yamlboard import query as q
from yamlboard.engine import Workspace, columns_for, dialect_of, engine_for, run
from yamlboard.schema import Aggregation, Grain

ws = Workspace.open("reports")
report = ws.reports["sales"]
engine = engine_for(ws.url(report))
params = {"start": "2026-01-01", "end": "2026-06-30"}
stmt = q.aggregate(report, dialect_of(engine), params,
                   filters=[q.Filter("region", "in", ("North", None))],
                   rows=[q.Group("order_date", Grain.MONTH)],
                   measures=[q.Measure("amount", Aggregation.SUM)],
                   columns_map=columns_for(engine, report, params))   # match names ignoring case
df = run(engine, stmt)
```

Drafting a report from a query, without the dev app:

```python
from yamlboard import discover

engine = engine_for(discover.to_url("jdbc:duckdb:data/w.duckdb"))
sql = "select * from sales.orders"
print(discover.to_yaml(discover.draft_report(sql, discover.preview(engine, sql), "Orders")))
```

## Development

```bash
uv run pytest                                              # DuckDB and SQLite (temporary files), no server
```

A test that needs a database server is marked `@pytest.mark.db("postgres")` (or `mariadb`, `oracle`, `snowflake`)
and skips unless that server's URL is set: `YAMLBOARD_TEST_PG_URL`, `YAMLBOARD_TEST_MARIADB_URL`,
`YAMLBOARD_TEST_ORACLE_URL`, `YAMLBOARD_TEST_SNOWFLAKE_URL`. `tests/test_sql_databases.py` runs the same report on
SQLite and on each of them; `-m db` selects the marked tests only. `YAMLBOARD_TEST_REQUIRE=postgres,mariadb` makes a
missing URL a failure instead of a skip, as CI does. PostgreSQL, MariaDB and Oracle run in containers (images
measured 2026-12-23: MariaDB 0.5 GB, Oracle Free 6.5 GB):

```bash
uv sync --all-extras
docker run -d --name yb-postgres -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=yb postgres:17-alpine
docker run -d --name yb-mariadb -p 127.0.0.1:53306:3306 -e MARIADB_ROOT_PASSWORD=yb -e MARIADB_DATABASE=yb \
  -e MARIADB_USER=yb -e MARIADB_PASSWORD=yb mariadb:11.4
docker run -d --name yb-oracle -p 127.0.0.1:51521:1521 -e ORACLE_PASSWORD=yb -e APP_USER=yb \
  -e APP_USER_PASSWORD=yb gvenzl/oracle-free:23-slim-faststart
YAMLBOARD_TEST_PG_URL=postgresql+psycopg://postgres:yb@127.0.0.1:55432/postgres \
YAMLBOARD_TEST_MARIADB_URL=mariadb+pymysql://yb:yb@127.0.0.1:53306/yb \
YAMLBOARD_TEST_ORACLE_URL='oracle+oracledb://yb:yb@127.0.0.1:51521/?service_name=FREEPDB1' \
YAMLBOARD_TEST_REQUIRE=postgres,mariadb,oracle \
  uv run pytest -m db
```

```bash
uvx ruff@0.16.10 check src tests packaging examples        # the lint CI runs (settings in pyproject.toml)
```

CI (`tests`) runs on every push and pull request: the lint; the tests on Python 3.10 and 3.13 with DuckDB 1.x, and
on Python 3.13 with DuckDB 2.x (DuckDB 2 needs Python 3.11 or later); the tests on Python 3.10 with every
dependency at the lowest version `pyproject.toml` allows (`uv pip install --resolution lowest-direct`); the `db` tests on PostgreSQL 17 and MariaDB
11.4 as service containers, and on Oracle Free 23 in a job of its own. Snowflake has no container: the `nightly`
workflow runs its tests once a day on the account in the repository secret `YAMLBOARD_TEST_SNOWFLAKE_URL`, and
passes without testing anything while that secret is not set (forks, or before it is added). The tests drop and
create a table `yb_orders` in the URL's schema: give them a scratch schema.

**A release**: set `version` in `pyproject.toml` and `__version__` in `src/yamlboard/__init__.py`, `uv lock`, commit
on `main`, then push a tag `v<version>`. The `release` workflow checks the tag against the version, builds the wheel
and the sdist, builds the executables on a Linux, a Windows and a macOS runner and starts each on the examples,
then makes the [GitHub release](https://github.com/JeanMichelDurand/yamlboard/releases) with notes from the merged
pull requests. What goes into an executable is in `packaging/yamlboard.spec`; to build one here:

```bash
uv run --with pyinstaller==6.22.3 --extra postgres --extra ssh pyinstaller packaging/yamlboard.spec   # dist/yamlboard
```

## License

MIT: see [LICENSE](LICENSE).
