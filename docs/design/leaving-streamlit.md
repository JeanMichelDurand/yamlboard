# Leaving Streamlit: a compiled backend and Angular, analysed

Status: analysis of 2026-12-30 on yamlboard 1.11.0 (commit `81b9728`), kept as it was written, with the corrections below. The
decision is in [ADR 1](adr/0001-stay-on-streamlit.md): stay on Streamlit. The Angular trial, and Go, are proposed, not decided.

**[M]** measured for this analysis, **[R]** read in the code or in a vendor's page, **[O]** the author's opinion. A star (*) marks general
knowledge, not checked.

## Since the analysis

- **Option (a) is in 1.12.0**: the Streamlit setting is off by default, and the memory leak is fixed. Only its optional part, lighter
  chart building, is not done. "Today" below means 1.11.0.
- **The load figures of 1.12.0** are in [Load of one replica](../reference/load.md), from longer runs. Do not compare them line by line with
  the short runs below.
- **The setting costs some memory.** Over five minutes no difference showed; in runs of an hour, with the leak fixed, the board took 16 to 24
  MiB more without Streamlit's clean-up [M].
- **Memory levels off** [M]. 1.12.0 ran for five hours on two boards side by side, 128,837 clicks in 21,483 visits, without an error:

  | Average of the hour, MiB | 1st | 2nd | 3rd | 4th | 5th |
  |---|---|---|---|---|---|
  | Small result | 392 | 398 | 397 | 401 | 401 |
  | About 4,700 rows | 422 | 433 | 433 | 436 | 436 |

  After the second hour it moved within a range of 11 to 14 MiB, with a drift of 1 to 2 MiB an hour, too small to tell from that. The leak, at 0.5 MiB a
  visit or more, would have added about 5 GiB to each. Not measured: several days, dashboards, and more than 8 readers at a time.
- **1.12 and 1.13 built on Streamlit what option (b) was to bring**: a theme, an accessibility audit, and
  [reports framed in another application](embedding.md), Angular in the example. For embedding, what (b) would still add is a component
  without a frame. The table "Effect on the roadmap" is as planned before that.

## 1. Conclusion

**Do not rewrite the backend in a compiled language. Fix one Streamlit setting now, then decide on an Angular front end over
the existing Python core, by a small trial.** If the reason is only speed or the number of readers, the setting may be enough.

**Why**

1. **Most of today's limit is one Streamlit option, not Python.** After each click, Streamlit runs a full memory
   clean-up that blocks every other reader: 62% of the server's Python time [M]. `--runner.postScriptGC=false`, which works today
   without a code change, gives [M]:

   | One CPU, cached results | Today | With the option |
   |---|---|---|
   | CPU per click | 125 ms | 47 ms |
   | 30 readers, a click every 5 s: median / 95 in 100 | 0.27 / 0.60 s | 0.05 / 0.11 s |
   | 60 readers, a click every 4 s: median / 95 in 100 | 2.46 / 6.35 s | 0.08 / 0.25 s |
   | Clicks a second at which it saturates | about 6 | not reached at 15.8 (83% CPU) |

   Memory was the same with and without it over 5 minutes (not over an hour: see above); both grew, from a leak of our own (section 2). A reader alone on the board gains nothing: about 0.14 s a click both ways.
2. **Leaving Streamlit gives the next gain; leaving Python adds little.** For one cached answer: Streamlit 47 ms of
   CPU, an HTTP API on the current Python core 1.4 ms, Go 0.09 ms. When the query really runs (1 million rows, DuckDB), Python
   takes 62 ms and Go 51 ms: the database dominates [M].
3. **The core is already separate.** The query builder, rights and drivers do not import Streamlit [R]. About 20% of the code is
   screens; a compiled backend means rewriting nearly all the rest too, with its security rules.

**Options** (sizes on the roadmap's scale, for an experienced developer; the counts are in section 8)

| Option | Gain | Cost | Main risk | Roadmap 1.12 to 1.14 |
|---|---|---|---|---|
| **a. Stay, optimise** | About 3 times more clicks per replica | 3 pieces, XS to M | Low; the look stays Streamlit's | Continues |
| **b. Python core, HTTP API, Angular** | Up to 30 times less CPU per cached click than (a); real embedding; full control of the look | About 20 pieces, up to XL | A public API to secure; two interfaces for a time | 1.12 continues; 1.13's embedding, theming and translations move onto it |
| **c. Compiled backend and Angular, step by step** | (b), plus start in 0.1 s and about 150 MiB less memory | About 37 pieces, many XL | Two engines that must give the same SQL and rights | Stops, or is built twice |
| **d. Full rewrite as 2.0** | As (c) | As (c), with no users until the end | Highest: breaks the 1.x promise or copies it blind | Stops |

**First steps**

1. **Now (XS):** make the option yamlboard's default, with a longer memory test. Publish the load figures again.
2. **Then (one L):** a trial, not a release: one report page in Angular over a read-only API, with sign-in, row-level security
   and one Vega-Lite chart. **Go on** only if the API passes the existing row-level security cases, a click takes under
   0.1 s plus the query, and a target user prefers it. **Stop** if not.

**What should trigger the bigger move**

- *To (b):* a named client needs reports inside their Angular application; or the accessibility audit finds faults inside
  Streamlit that we cannot fix; or, with the option on, a replica must hold more than 15 clicks a second.
- *To (c):* a client refuses Python on the server, in writing; or (b) is live and Python itself, not the database, uses more
  than half of the CPU.

**What would change this advice:** a client's refusal of Python leads to (c) in Go. Embedding, or the look, leads to (b)
now. Speed or number of readers alone leads to (a). A team that knows only Java or C# makes (c) easier to staff, not cheaper.

## 2. What limits yamlboard today

Machine: 4 CPUs (Intel Xeon, KVM), 16 GB. Python 3.13.18, Streamlit 1.64.0, DuckDB 1.5.6, pandas 3.0.6. The project's own
load test (`tests/load/load.py`): one report, 1 million rows, readers who change the chart's period. Runs of 20 to 60 seconds,
one run per line, so small differences mean nothing.

### Load [M]

| Setting | CPUs | Readers, pause | Clicks/s | Median | 95 in 100 | CPU | Memory |
|---|---|---|---|---|---|---|---|
| Today | 1 | 1, 10 s | 0.1 | 0.18 s | 0.19 s | 2% | 385 MiB |
| Today | 1 | 30, 10 s | 3.0 | 0.16 s | 0.33 s | 42% | 391 MiB |
| Today | 1 | 60, 10 s | 5.5 | 0.22 s | 0.51 s | 73% | 408 MiB |
| Today | 1 | 60, 4 s | 6.0 | 2.46 s | 6.35 s | 100% | 420 MiB |
| Today | 2 | 40, 10 s | 3.9 | 0.30 s | 1.63 s | 62% | 399 MiB |
| Today, no result cache | 1 | 30, 10 s | 3.0 | 0.34 s | 0.86 s | 66% | 401 MiB |
| Option on | 1 | 30, 10 s | 3.1 | 0.06 s | 0.11 s | 15% | 397 MiB |
| Option on | 1 | 60, 4 s | 13.8 | 0.08 s | 0.25 s | 62% | 423 MiB |
| Option on | 2 | 60, 4 s | 13.6 | 0.18 s | 0.72 s | 79% | 426 MiB |
| Option on | 1 | 120, 6 s | 15.8 | 0.15 s | 0.41 s | 83% | 450 MiB |

- The "about 30 active readers" published then was prudent and right for that setting. The unit that matters is **clicks a second**:
  about 6 today, more than 15 with the option.
- This machine is faster than the one behind the published figures. Compare lines here with each other only.

### Where the time goes [M]

A profile of 20 busy readers, Python time only:

| Share | What |
|---|---|
| 62% | Streamlit's forced clean-up after each run (`gc.collect(2)` in `script_runner.py`, option `runner.postScriptGC`) |
| 19% | The page itself: yamlboard's code and the Streamlit widgets it draws. Chart building, about 8%, is inside |
| The rest | Streamlit's messages and sessions |

Streamlit's documentation, as quoted by a search result, says the option can delay apps that use much memory. yamlboard is one: it
loads pandas, Altair and Arrow.

### Which limits belong to what

| Limit | Comes from | Goes away with |
|---|---|---|
| 78 ms of clean-up per click | Streamlit's default | The option |
| About 47 ms per click: the whole page is drawn again | Streamlit's design | (b), (c), (d) |
| A second CPU makes waits longer | Python's global lock, most likely [O]: threads of one process take turns | More replicas; several processes in (b); (c) |
| A reader is tied to one replica; clicks wait 17 to 18 s when it stops (project's figure) | Streamlit's session in memory | (b), (c), (d) |
| 385 MiB with one reader | Python libraries, Streamlit included | Partly (b): 221 MiB in the prototype. (c): 73 MiB, with DuckDB alone |
| Memory per reader: about 0.4 MiB on this small report | Session and results | Little to gain |
| Query time | The database | Nothing: it stays |
| Browser drawing time | The chart library | Nothing: it is already JavaScript |

**A memory leak, found and fixed after this analysis.** Memory grew by about 0.3 MiB for each visit, without end, with the
option on or off: 430 visits took it from 317 to 455 MiB in 18 minutes. The cause is not the option. When a reader leaves, Streamlit
drops their session without closing it, and keeps the functions behind our download buttons, which held the whole session and its
results. With a small change in `report_view.py`, all the sessions of readers who left are freed. The Docker
image was not concerned: it turns Streamlit's file watcher off, and the session was kept through it.

### What a reader sees, in Chromium on the same machine [M]

| | Today | Option on |
|---|---|---|
| Server ready after start | 1.0 s | 1.2 s |
| First page, empty browser cache | 2.4 s, 5.2 MiB, 148 requests | the same |
| First page, warm browser cache | 0.9 s | the same |
| A click, alone on the board (median of 8) | 0.14 s | 0.15 s |

A company network adds to the first line above all. Not measured: dashboards, sign-in, exports, a remote database.

### Sizes

| | Size | Source |
|---|---|---|
| Wheel | 0.5 MB | [M] |
| Installed with every extra and the development tools | 689 MB, of which Arrow 152, DuckDB 58, Snowflake 55, pandas 49, Streamlit 34 | [M] |
| Docker image | 1,077 MB on disk, about 260 MB compressed | [R] `Dockerfile` comment; no Docker daemon here |
| Executable | 189 MB (Linux), 132 MB (Windows) | [R] release 1.11.0 |
| Go prototype, DuckDB as its only driver | 80 MB | [M] |

Removing Streamlit saves little on disk: about 80 MB with the libraries only it brings. Arrow, DuckDB, pandas and the drivers are the bulk.

### Prototypes [M]

The same aggregate, served three ways on one CPU, at full speed. "Python core" is a FastAPI server that calls yamlboard's own
report loading, parameter checks, query builder and engine.

| | Cached: CPU per answer | Cached: answers/s | Query on each request | First answer after start | Memory |
|---|---|---|---|---|---|
| Streamlit, option on (one click) | 47 ms | more than 15 | not run at full speed | 1.2 s, server only | 397 MiB |
| Python core, server builds the chart | 15 ms | 68 | not measured | 1.0 s | 272 MiB |
| Python core, rows only | 1.4 ms | 691 | 16/s, 62 ms each | 0.75 s | 221 MiB |
| Go, rows only | 0.09 ms | 11,772 | 20/s, 51 ms each | 0.09 s | 73 MiB |

- **These flatter the prototypes.** They have no sign-in, rights, audit or page controls, and Go does far fewer checks than
  the Python core. A real page also sends more than one request per click.
- Building the Vega-Lite description in Python costs 10 to 12 ms, against 0.01 ms for the SQL. In (b), build it in the browser, or cache it.

## 3. The code by role

29,513 lines of Python in `src`, 26,384 lines of tests [M]. The split, by file, is a judgement.

| Role | Lines | With (b) | With (c) or (d) |
|---|---|---|---|
| Pure logic: schema, SQL building, rights, alerts, audit, settings, storage rules | 9,700 | Keep | Rewrite |
| Drivers and sources: dialects, engine, joins, REST, Flux, files, PostgreSQL storage | 6,700 | Keep | Rewrite; the dialects' SQL text ports as is |
| Charts: Vega-Lite, Plotly, Gantt, graphs, KPI, maps | 2,600 | Keep first, move to TypeScript later | Rewrite in TypeScript |
| Screens, dev app included | 6,050 | Rewrite, dev app last or never | Rewrite |
| Command line and tools | 3,050 | Keep | Rewrite. `fetch` runs a Python script on the remote server: keep that script |
| Lite | 1,400 | Keep | See section 6 |

- **JavaScript that carries over:** about 770 lines inside Python files: the dashboard editor (416), the map (251), the sortable
  table (94), local settings (11). They have no framework, so Angular can wrap them.
- **Tests:** 1,750. About 970, in files that never mention Streamlit, hold the core and protect (b) unchanged. The other 760 or so are in files
  that do; many of them test pages and need a new form. With (c), all need porting, or a harness that runs both engines.
- **The best migration asset is `tests/compat`**: the example reports of six older versions, and a contract file. Any new
  engine must pass it.

## 4. The backend language

### There is no SQL parser to replace [R]

yamlboard does not parse SQL when it runs. It wraps the author's SQL as a subquery and finds `:name` with a few regular expressions
that skip texts and comments. `sqlglot` is used in tests only. So this is not a blocker in any language. One trap: Go's and
Rust's standard regular expressions have no look-behind, which these patterns use. They would become small hand-written scanners.

### Drivers

"Official" means published by the database's vendor. "Native" means a C library to ship. Versions and dates of Go, Rust and .NET packages were read
in their registries on 2026-12-30. The Java column, and cells marked *, are from general knowledge: Maven Central refused the requests.

| Datasource | Python (today) | Go | Rust | Java, Kotlin | C# |
|---|---|---|---|---|---|
| Oracle 19c | Official, thin, no client | [Official](https://github.com/oracle/go-oracledb), pure Go, **19c and later**, UPL; first tag August 2026. Older: [go-ora](https://github.com/sijms/go-ora), community, 10.2 and later | [`oracledb`](https://docs.rs/crate/oracledb/latest): official and pure Rust, but **beta**. [`oracle`](https://github.com/kubo/rust-oracle) needs Oracle's client | Official, thin* | [Official](https://www.nuget.org/packages/Oracle.ManagedDataAccess.Core), fully managed; Oracle's own licence |
| SQL Server | Needs Microsoft's ODBC driver | Official, no native library | [tiberius](https://github.com/prisma/tiberius), community | Official* | Official |
| PostgreSQL, TimescaleDB, Redshift | psycopg | pgx | postgres, sqlx | Official* | Npgsql |
| MySQL, MariaDB | PyMySQL | go-sql-driver | mysql_async | Official* | MySqlConnector |
| Snowflake | Official | [Official](https://github.com/snowflakedb/gosnowflake) | Community only | Official | Official |
| BigQuery | Official | Official | A crate at version 0.21; publisher not checked | Official* | Official |
| Databricks | Official | [Official](https://github.com/databricks/databricks-sql-go), Apache 2.0 | None found | [Official](https://github.com/databricks/databricks-jdbc), Apache 2.0 | [Experimental](https://arrow.apache.org/adbc/20/driver/status.html), through ADBC |
| DuckDB | Official, native | [Official](https://github.com/duckdb/duckdb-go), native, linked in; needs a C compiler to build | Official*, native | [Official](https://github.com/duckdb/duckdb-java), native | [Community](https://github.com/Giorgi/DuckDB.NET), native |
| SQLite | Built in | Pure Go | Native, linked in* | Community, native* | Microsoft, native* |
| ClickHouse | Official* | Official | Official* | Official* | Official* |
| Trino | Official* | Official, Apache 2.0 | Community | Official* | Not found under the name tried |
| Neo4j | Official* | Official | Community, release candidate | Official* | Official |
| ArangoDB | Community* | Official | Community | Official* | Community |
| InfluxDB, REST, GraphQL | Our own HTTP client | To rewrite | To rewrite | To rewrite | To rewrite |

### The rest

| | Python + FastAPI | Go | Rust | Java, Kotlin | C# |
|---|---|---|---|---|---|
| Drivers missing or weak | None; SQL Server's ODBC | None; Oracle's official one is young | Oracle, Snowflake, Databricks | None | Databricks |
| Time limits and cancelling | Done for 9 databases; 4 not tried on a server | One standard way (`context`); **each driver to test again** | Differs per library | One standard way* | One standard way* |
| Joins in DuckDB | Done | Same engine | Same engine | Same engine | Same engine |
| Sign-in (OpenID Connect) | Authlib, in use | go-oidc | openidconnect | Spring Security* | Built in* |
| One-file executable | 189 MB today | Best: 80 MB with DuckDB | As good | Native image possible; drivers may resist* | Possible* |
| In the browser, for lite | Works today | Possible, large* | Best fit* | Weak* | Heavy* |
| Contributors [O] | Data teams, our first users | Many platform teams | Few | Many in companies | Many in companies |

**If a compiled language is imposed: Go** [O]. It has a driver for every datasource, the easiest delivery, and Oracle's own driver
now covers 19c. Prove that driver on a real 19c first. Java is the safest choice for drivers and suits a company that runs only
Java, but loses the light install. C# is held back by Databricks. Rust is not ready here: Oracle in beta, Snowflake and Databricks unofficial.

A move also re-opens what "tested" means. Databricks, BigQuery, SQL Server and Snowflake have not yet run on a real server
even today. Another driver starts that work again, for all of them.

## 5. The front end in Angular

Angular 22 is current (22.3.4 on npm, MIT). Versions and licences below were read on npm on 2026-12-30.

| Screen or part | Library | Licence | Size | Carries over |
|---|---|---|---|---|
| Report page: filters, periods, groups, measures, address state | Angular Material and CDK | MIT | XL | The rules, in `query.py` and `settings.py`. The page logic (`report_view.py`, 1,244 lines) is rewritten |
| Charts, click to filter | vega-embed; plotly.js | BSD-3; MIT | M | **The chart descriptions as they are.** Only the click wiring changes |
| Pivot | CDK table, or AG Grid Community | MIT | M | Nothing: its own pivot is a paid feature*, but our SQL does the pivot |
| Detail table: sort, search, pages | The same | MIT | M | `sort_table` JavaScript |
| KPI cards | Our own HTML | - | S | The figures |
| Dashboard view | CSS grid | - | L | The JSON files |
| Dashboard editor | Ours, or angular-gridster2 | MIT | L | 416 lines of JavaScript |
| Map | maplibre-gl | BSD-3 | S | 251 lines of JavaScript |
| Graph | @viz-js/viz | MIT | S | Graphviz text, as it is |
| Gantt | Vega-Lite, Plotly | as above | S | The descriptions |
| Report editor (`--edit`) | CodeMirror and forms | MIT | L | The rules in `report_forms.py`, `yaml_edit.py` |
| Dev app | CodeMirror | MIT | XL | Keep it on Streamlit: it serves one person, locally |
| Themes, logo | CSS variables | - | S | Colours |
| Translations | @angular/localize or ngx-translate | MIT | M | Nothing: none exist |
| Accessibility | CDK's helpers | MIT | M | Audit needed in any case |
| Embedding | Angular component, or a web component | MIT | M | Nothing |

- **Avoid PrimeNG 22**: its licence is free only under conditions, such as under 1 million dollars of yearly revenue.
- Vega runs expressions as code by default. A strict browser security policy needs its interpreter build*.
- Contributors would now need Python and TypeScript. The project had one contributor on 2026-12-24 (adoption plan).

## 6. What must not break

| Promise | (a) | (b) | (c), (d) |
|---|---|---|---|
| Report files, `datasources.yml`, `access.yml`, `channels.yml` | Safe | Safe: same loader | Every key, default and error rewritten. Pydantic's lenient conversions are a hidden contract |
| Datasource addresses | Safe | Safe | They are SQLAlchemy's (`postgresql+psycopg://`): need a translator for each driver |
| Command line and exit codes | Safe | Safe | 16 commands to copy |
| Options passed on to Streamlit (`--server.port`) | Safe | **Need a mapping**: scripts use them | The same |
| Saved views, dashboards, storage tables | Safe | Safe | Same tables, new code; both versions must be able to run together |
| Links with a report's state in the address | Safe | Must be read as they are today | The same |
| Parameter rules that hold a regular expression | Safe | Safe | Python's regular expressions differ from Go's and Rust's |
| Python library page | Safe | Safe | Lost |

The layout, colours and widget names may change in any version, by `compatibility.md`. So (b) can ship within 1.x. (c) could in
theory; (d) could not in practice.

**What replaces lite?** It runs Streamlit and yamlboard's Python in the browser, with DuckDB-WASM.

| Choice | For | Against |
|---|---|---|
| **Keep it as it is** (advised with a and b) | No work | Looks different from an Angular board |
| Angular page, Python core still in the browser (Pyodide) | Same screens as the board, same rules, no Streamlit to download | An L; Python still downloads |
| Core in Go or Rust compiled for the browser | Faster start | Only with (c) or (d) |
| Core in TypeScript | Smallest | A second query builder to keep equal: no |

## 7. Security

**The good news** [R]: rights are not enforced by hiding buttons. `query.py` refuses any field, group or measure the report does not
allow, values are bound, and reader values are a type that no browser input can produce. An API reuses all that.

**What Streamlit gives today for free, and an API must do itself:**

| Today | With an API |
|---|---|
| `board.gate` runs before each page; parts that refresh alone call `recheck` | One check on **every** route, on by default: a route without it must fail a test |
| Rights and reader values sit in server memory | Work them out from the signed session on each request, never from the request's content |
| The browser sends widget changes; the server picks the query | The browser names report, fields and filters. The server must never accept SQL, a datasource name or a reader value |
| Only what is drawn is sent | Report descriptions must be filtered: no SQL, source addresses, rules, or reports the reader may not see. *Advanced mode* shows SQL today: decide again |
| "Not found" and "not allowed" are controlled by the page | Give the same answer for both, or names of hidden reports leak |
| Dashboard cells of hidden reports are dropped | The same rule in the API, and saving must keep the cells the editor cannot see |
| A result is recorded in the audit trail before it is shown | Every route that returns rows or files records first, or refuses |
| Streamlit's cross-site protection and sign-in cookie | Our own: `HttpOnly`, `Secure`, `SameSite` cookies, a CSRF token on each write, a content policy. Tokens stay on the server |
| No limit on queries per reader; a page slows people down | **A limit per reader becomes necessary**: a script calls an API far faster than a person clicks |
| Exports are built in the session | Signed-in download route, with the same formats, spreadsheet-formula protection and row limits |

**To test again:** one matrix over every route: no session, expired session, wrong report, a value outside the reader's rows, a
field the report does not offer, a forged reader value, a cached result of another reader, a cross-site write. Take the cases from
`test_rls.py`, `test_access.py` and `test_audit.py`.

For embedding, a short-lived signed token from the host application is the usual pattern (Superset and Metabase do so). The
roadmap already plans it in 1.13. With (c), these rules are rewritten, not reused: the main security argument against it.

## 8. The options in detail

Sizes follow the roadmap's scale (XS an hour, XXXL a month or more). They rest on the line counts of section 3, the size of each screen, and
two small prototypes. They are judgements, not measures: expect the big ones to be wrong by a factor of two. They were not
turned into dates, because the project's past pace, with agents and in a few intense days, says little about an Angular team.

### a. Stay and optimise

- **Pieces (3):** the option as default (XS); an hour-long memory run and the leak it needs fixed first (M); the published load page (S).
  Optional: lighter chart building (M).
- **Reader sees:** the same board, faster when busy. **Going back:** remove one option.
- **Risk:** Streamlit may rename the option; a test should hold it. Memory with very large results was not tested.
- **Does not solve:** redrawing the page per click, sticky sessions, Streamlit's look, embedding inside an application.

### b. Python core, HTTP API, Angular

- **Backend pieces (6):** sign-in and sessions (L); report and query routes (L); cache without Streamlit (M); exports (M); storage and
  dashboard routes (M); the security test matrix (L).
- **Front pieces (15):** the rows of section 5 except the dev app and the embedding component, plus the shell and navigation (M).
- **Packaging** is inside the shell piece: the built page ships in the wheel, so users need no Node.
- **Steps the user sees:** 1. nothing (trial); 2. `yamlboard run --ui next`, reports only, read-only; 3. dashboards; 4. editing; 5. it becomes
  the default, and the Streamlit board stays for one or two minor versions; 6. Streamlit remains for `dev` and lite.
- **Going back:** at each step, drop the option. Files and storage do not change.
- **Gain:** no sticky sessions, so any replica serves any reader; several processes per replica; low CPU per click; a component for host applications.
- **Risk:** two interfaces to keep equal in the meantime. Limit it: no new feature on the old one after step 3.

### c. Compiled backend and Angular, step by step

- **Pieces (about 37):** the 20 of (b), then about 17: schema, query builder, dialects, engine and drivers, DuckDB joins, REST and
  Flux client, rights and audit, alerts and channels, storage, settings and dashboards, snippets, files and discovery, Excel and CSV,
  command line, chart descriptions, `fetch` and dbt, a harness comparing both engines. About half are L or XL.
- **How:** only after (b), behind the same API, one route at a time. For each request, compare the SQL and bound values of both engines.
- **Reader sees:** nothing new after (b), but a faster start. **Going back:** send the route to Python again, as long as both exist.
- **Gain over (b):** 1.4 ms of CPU per cached answer, about 150 MiB, start-up, no Python on the server.
- **Risk:** a subtle difference in SQL, dates or rights shows wrong rows without an error.

### d. Full rewrite as 2.0

- The pieces of (c), without the step-by-step safety, plus a migration guide. 1.x needs fixes throughout.
- **Reader sees:** nothing for a long time, then everything changes. **Going back:** none, once companies have moved.
- With no company known to use yamlboard at 1.6 (adoption plan), a break would hurt few people. But it would also delay the proofs the roadmap needs.

### Effect on the roadmap

| Version | a | b | c, d |
|---|---|---|---|
| 1.12: Jira and ServiceNow, audit, usage, metrics | As planned | As planned: core work, kept | Stops or is done twice |
| 1.12: accessibility, theming | On Streamlit | Audit now, fix in Angular: do not pay twice | The same as b |
| 1.13: embedding, host identity, translations | An iframe, with limits | **Become part of (b)** | After the rewrite |
| 1.13: Streamlit in Snowflake, Databricks Apps | As planned | Needs the Streamlit board kept, or a review: Databricks Apps can run other web servers* | Likely lost for Snowflake |
| 1.13, 1.14: new databases | As planned | As planned | Each written for the new engine |

## 9. Recommendation by reason for moving

| If the main reason is | Then |
|---|---|
| Slow when many people use it | (a), measure again, stop there if it is enough |
| Slow for one person | Neither: look at the query and the first page (5.2 MiB) |
| Many more readers | (a) and more replicas; (b) past 15 clicks a second per replica |
| The look, or finer interaction | (b) |
| Reports inside an Angular application | (b), with the embedding component early |
| A client or security team refuses Python | (c) in Go, after (b). Ask first whether the container image is acceptable |
| A single small executable | Go gives it, but a 189 MB file that works today is a weak reason |
| The team knows Angular | (b) |
| The team knows Java or C# and not Python | (b) first; then (c) in their language if they will maintain it for years |

**If lite may be dropped**, (c) gets easier, but not enough to change the advice. **If the roadmap may stop**, (b) goes faster; (c) and (d) still lack a reason.

## 10. Limits of this analysis

- One simple report, small results, short runs, one run per line, everything on one machine.
- Not measured: dashboards, sign-in, exports, a remote database, large results, the Docker image, an Angular page. No prototype of the front end was built.
- Java, C# and Rust were not run. Their column rests on package registries, READMEs and general knowledge.
- No driver was tried on a server for this report, Oracle 19c included.
- **Refused by the network:** `docs.streamlit.io`, `angular.dev`, `docs.oracle.com`, `docs.rs`. Maven Central answered "too many requests". Facts about them
  come from search results or the installed source, and need a check before a decision that depends on them.
- The prototypes and test scripts were throwaway and are not kept. The load figures can be repeated with
  `tests/load/load.py`; since 1.12.0, `STREAMLIT_RUNNER_POST_SCRIPT_GC=true` before the command gives the setting called "today".

**Sources:** repository files named in the text; [go-oracledb](https://github.com/oracle/go-oracledb),
[go-ora](https://github.com/sijms/go-ora), [godror](https://github.com/godror/godror), [rust-oracle](https://github.com/kubo/rust-oracle),
[oracledb for Rust](https://docs.rs/crate/oracledb/latest) (search result), [ODP.NET Core](https://www.nuget.org/packages/Oracle.ManagedDataAccess.Core),
[duckdb-go](https://github.com/duckdb/duckdb-go), [Snowflake drivers](https://docs.snowflake.com/en/developer-guide/drivers) (search result),
[Databricks drivers](https://docs.databricks.com/aws/en/dev-tools/sql-drivers-tools) (search result), [ADBC driver status](https://arrow.apache.org/adbc/20/driver/status.html) (search result),
[Superset embedded SDK](https://www.npmjs.com/package/@superset-ui/embedded-sdk) and [Metabase embedding](https://www.metabase.com/docs/latest/embedding/securing-embeds) (search results),
[Streamlit configuration](https://deploy-preview-315--streamlit-docs.netlify.app/library/advanced-features/configuration) (search result, an old copy).
