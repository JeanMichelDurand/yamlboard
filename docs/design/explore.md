# Explore: logs, support, debugging

Status: accepted, 2027-01-02, for yamlboard 1.19. Steps 1 and 2 are built: the key, its checks, the SQL, and the page with its period, its search, its bars and its rows. The cost of its queries was measured, on a made-up log (*What was measured*). The data in the examples is invented.

Someone who looks for the cause of a problem does not know the question in advance. A report answers a question that its author had. Here an author **opens** some columns of a table,
in a file that is reviewed, and a reader goes where they want inside it. No report is written for that question, and no reader writes SQL.

## Three people at work

The owner chose support as the first user: that case leads, here and in the steps.

**1. A support case.** *A customer says that order 4812 never arrived.* The view `order_events`: `at`, `order_id`, `customer_id`, `step`, `result`, `detail`.

1. They start from a number, not from a time: `order_id = 4812`, over the last 30 days. Seven lines, the newest first.
2. The first one says `step = carrier`, `result = refused`. They keep that `result` and drop the order: how many others today?
3. They open the customer's report from the `customer_id`, and the log of that minute from the `at`.
4. They send the page's address to a colleague.

**2. A log search.** *Payments fail since this morning.* The table `app_log`: `at`, `level`, `service`, `host`, `request_id`, `message`.

1. They look at **how many lines there are in time**, for the last hour, then for the day: a jump at 09:10.
2. They take 09:05 to 09:20 on the chart with the mouse, and type `timeout` in the search box.
3. Most lines say `service = payments`. They click it: *keep only it*. One noisy `host` is known and harmless: *leave it out*.
4. They open one line in full, then ask for **what came just before it**, from every service.

**3. A slow job.** *The night load took two hours more.* The view `job_steps`: `started`, `job`, `run_id`, `step`, `seconds`, `rows`.

1. They look at the **longest `seconds` by `step`**, for this job, over two weeks: one step grew.
2. They click it, then its last run: `run_id`. All the steps of that run, in order.
3. The step began at 02:14. They open the database's log around 02:14, to see what ran beside it.

The same moves come back: **a chart of how many, a stretch of time, a text, keep or leave out a value, one row in full, its neighbours, the same moment elsewhere.**

## What is there, and what is missing

| Move | Today, in a report | Missing |
|---|---|---|
| A chart of how many in time | Yes: a count by minute, hour or day | The step that fits the stretch of time; a click takes one bar, not several |
| A short stretch of time | Periods, and a longest span (`max_hours`, `max_days`) | A box takes days, not 09:05 to 09:20. Nothing makes an author set a limit |
| A text | *contains* on one field, under its column in *Detail* | One box for the columns that hold text |
| Find a value in a long list | Yes, since 1.18 (`choices`) | |
| Keep only a value, leave it out | By the *Filters* box, or a click on the chart | From the value itself, in the rows |
| The rows | *Detail*: pages, sort, columns | It counts every row first, and reads page 50 by going through the 49 before: too much on a log. No order unless one is asked for |
| One row in full | One line for each row | A panel with every column, and the whole message |
| Just before and after | | All of it |
| Open it elsewhere | `link`, on exactly the row's values | *Around* a moment: the minutes before and after |
| Wait only if asked; stop a query | `run: on_request`, *Cancel*, 1.18 | |
| When it was read | *as of* | |
| Send it | The page address | The new choices in it |

## The smallest set that serves all three

One new key of a report. An explored source **is** a report: it has the same file, rights, row-level security, types, links, time zone, translations, tests, history and review.

```yaml
id: app_log
title: Application log
rights: [support]
datasource: logs
sql: |
  select "at", id, level, service, host, request_id, customer_id, message
  from app_log
  where "at" >= :since and "at" < :until and region in (:reader_regions)
parameters:
  - {name: since, type: timestamp}
  - {name: until, type: timestamp}
ranges: [{start: since, end: until}]
explore:
  time: at                   # the column that puts the rows in order
  key: id                    # tells apart two rows of one instant
  search: [message]          # the columns of the search box
  opens_on: last_hour
  longest: 7d                # needed: no page reads more than this
  longest_for: {customer_id: 30d, request_id: 30d}   # … but for a query that keeps one value of this column
  timeout: 10s               # the default
result_columns:
  - {name: at, type: timestamp}
  - {name: id, type: integer}
  - {name: level}
  - {name: service}
  - {name: host}
  - {name: request_id, link: {report: requests, filters: {request_id: request_id}, around: 5m}}   # `around`: step 4
  - {name: customer_id, type: integer}
  - {name: message, filterable: false}  # read, and searched, but never filtered, grouped nor listed
```

- **The columns are those of `result_columns`.** On the Explore page, each one that readers see can be filtered, grouped and counted unless it says otherwise. That is the one thing that changes:
  an author opens a column by naming it, without `filterable` and `groupable` on each.
- **What is written on a field wins**: `filterable: false`, `groupable: false` or `measures: []` closes it. No new word is needed on a column for that.
- **A column with `visible: false` is never opened**, whatever else it says: not by a filter, a group, a smallest or largest value, a list or an order, nor by its name in an address. So `time`, `key` and the searched columns are visible ones,
  and `validate` refuses any other. It checks every name that `explore` gives.
- **Only the Explore page has these wider columns.** The report's ordinary page, dashboards, alerts, exports made elsewhere and the assistants' tools keep what each field says today.
- **The measures are fixed**: how many, and on a number the sum, the average, the smallest, the largest, with the percentiles where the database has them.
- **The page**, from top to bottom: the period and the search box, what is kept and left out, the chart, the rows, the newest first. The same page for the three examples. The third one groups by
  `step` and measures `seconds` in place of counting.
- A report without `explore` does not change. An `explore` that an older report holds for its own use, without `time`, `key` nor `longest`, stays ignored, and `validate` warns.

### What stays refused

- **No SQL from a reader**, nor an expression, a regular expression or a join. Every value is bound.
- **The author decides what is opened.** A column that `result_columns` does not name does not exist for the page. It cannot be searched or filtered either, as it could be learnt letter by letter.
- **An address holds names, never SQL.** The column, the measure, the step and the direction it asks for are looked up in the file's lists, and refused if they are not there.
- **A reader's rights are in every query**: the chart, the rows, the neighbours, the lists, a link's target. `:reader_…` is in the report's `sql`, which each of them goes through. One list does not: that of a
  `choices` with a `sql` of its own. It has its own `:reader_…`, and `validate` refuses it when one of the report's is missing.
- **No exploring in an API or a joined report** in 1.19: both load rows before they filter.
- **What is typed in the search box is not in the run log**, as for a searched list: its length is. The audit trail says who explored what, as for a report.
  **It is in the page's address**, as the values of filters are: sharing a search is the point in support. The guide says it plainly: the text is then in the browser's history, in the logs of a proxy, and with whoever gets the link.
  Its `%` and `_` are plain characters.

`docs/concepts/security.md:15` changed with the first page. It said that a reader is not trusted to *"choose SQL, a column or an aggregate the report does not allow"*. It is still true word for
word, but what "allow" means became wider. Added: *"… In a report with `explore`, every column that it names is allowed, in any combination: open there only what its readers may see side by side."* A log often holds
personal data and sometimes a secret. The guide must say it before the example, and `validate` must ask for `rights` on a board that has sign-in.

## What it costs

The aim is that a table of 100 million rows is safe to open, for the database and for the board. It was measured on a made-up table of that size, on PostgreSQL and DuckDB only.

| Limit | How |
|---|---|
| **Time** | `explore` needs a range that the `sql` itself binds, and `longest`. `validate` refuses the report otherwise. Both ends are required, and every run checks them: a link's and a kept choice's too. A `max_days` or `max_hours` in the report's `rules` applies as well: the shorter wins. `check` proves that the `sql` limits its rows with it (below). The period is in the author's own SQL, so that a partition or an index serves, whatever the database makes of a filter around it |
| **Time, for one value** | Seven days are too short for support: an order is looked for over a month. `longest_for` names the columns for which the author allows more to **a query that keeps one value of the column**. Not when it is left out, nor for a text, nor for several values, nor for an empty one: these can still read every line. It is a rule of **each query, not of the page**: what came just before a row *from every service*, and the list of a column's values, which leaves out that column's own filter, no longer keep the value. They get `longest`. It is for a column that has an index; yamlboard cannot see that in the file, so the seconds stay the limit if it has none, or if the value is one that most lines hold. `validate` refuses a `longest_for` that is not longer than `longest`. When the value is dropped, the period becomes `longest`, with the same end, and the page says so. Over 30 days on PostgreSQL, one order takes 1 ms with an index on it, and 7 s without |
| **Seconds** | Each query is stopped at `timeout`, 10 s by default, or at the datasource's `timeout` if shorter. Oracle can take twice that, and BigQuery only tries (`docs/how-to/query-timeout.md`). The page then says what to do: a shorter period, or a value to keep |
| **Rows** | 100 at a time: *Older* puts the next ones in their place, and *Newer* goes back to the same ones. No count of every row: the chart's bars already give it. The next rows are read from the last one's `time` and `key`, not by skipping those before: a row written in the meantime would push one already seen onto the next page. It is not for speed: 4,900 rows are skipped in 6 ms |
| **Bars** | 120, and one more where the period begins inside the first. The step follows the period: from a minute to a week |
| **Queries** | Two for a page, the bars and the rows. A new choice stops those before, on the databases that can. The list of a column's values is asked for when it is opened, for the same period |
| **Newer rows** | The period is fixed when the page opens: the bars and each page of rows are of the same one. *Newer* goes back towards its end, never past it. A reload, or a new period, moves the end to now, and shows the rows written since, those that came late too |
| **Neighbours** | They have a period of their own, around the row and no longer than `longest`. So the edge of the reader's period never reads as *nothing before* |
| **Downloads** | The same rights, columns, filters, period and seconds as the page, the rows that the report's `export` allows, and the file says when it is cut |
| **Kept results** | As any report's. A period that ends now changes each minute, so the cache helps little here |

What these limits do not do:

- **A text anywhere in a message reads every line of the period**, or the whole table. Without an index for it, the seconds are the limit, and the reader gets an answer that says so, never part of the lines as if it were all.
- **A warehouse that bills what it reads** bills each look. `run: on_request` is there for it, and the guide must say so. Nothing in yamlboard counts bytes.
- **An index is the author's to make**: on the time and the key, and for the text. The guide gives those that were tried, and only those.

## Decided in step 1

- **What proves that the period limits the rows.** The file cannot: `validate` sees that the `sql` uses `:since` and `:until`, and `where :since is not null` uses one too. `yamlboard check` asks the `sql` for one hour of 1971, then of 2100.
  A row in the first answer: `at < :until` is missing. In the second: `at >= :since` is. Such a report is refused. A table with no row in the period, or a report with `:reader_…`, proves nothing, and `check` says so.
- **The period is also around the `sql`**, in every statement. It costs nothing more, and a row outside the period, or without a time, is never shown or counted, whatever the `sql` does.
- **No other parameter than the two ends of the period.** The page would not show it, and its default would leave rows out unsaid. A column that readers filter on takes its place.
- **No new way to cut time.** The database counts by minute, hour or day, as for any chart, in the board's time zone, and the page adds them up into bars of 15 minutes or 6 hours. At most some 3,600 rows come back. So no bar is shorter than a minute.
- **The next page** reads `at <= :at and (at < :at or …)`. The first part alone is what an index serves. The second leaves out, by their key, the rows of the same instant that came before it.
- **Some clocks are finer than Python's**, which stops at the microsecond: Snowflake's, ClickHouse's, Trino's, SQL Server's, DuckDB's `TIMESTAMP_NS`. Python's time of the last row is then a little off,
  and rows written in one batch would be lost between two pages. So the statement asks the database for that row's own time, by its key, in the microsecond around it, and compares with that. Tried on DuckDB: rows 100 ns apart, seven to a page, are all read. In SQLite a time is a text, which can be written in several ways for the same instant: the same answer.
- **The `key` is never empty, and never twice in the same millisecond**, which is the most that a database's time can be off Python's. `check` looks for a row without one, and for two of exactly the same instant. A page that shows a row without a key refuses to go on, and says why, rather than miss some. Two rows of one instant with the same key cannot be told
  apart when the page is read: one of them can be missed.
- **`last 7 days` in the week when the clocks go back** has an hour more. It is still 7 days.
- Run on DuckDB, SQLite, PostgreSQL and MariaDB. Oracle's test runs in CI. For the other databases, the SQL was only read.

## What was measured

100,000,000 lines over 30 days, one by one in the order of time; a page of 100 rows; `frequent` is a text in one line of 20, `rare` in one of 5 million. In seconds, the first time, when the system has nothing of the files in memory. PostgreSQL's own cache, 128 MB, was not emptied, and the tables were just
vacuumed: a table that is written all day can be slower.

**PostgreSQL**, a table of 15.2 GB. Without an index each query reads all of it: **6.3 to 7.3 s**, whatever the question and the period. With an index on the time and the key (3.1 GB, made in 20 s):

| | 1 hour | 24 hours | 7 days |
|---|---|---|---|
| The bars | 0.02 | 0.55 | 3.6 |
| The newest rows, or page 50 | 0.001 | 0.001 | 0.002 |
| The rows before or after one | 0.001 | 0.001 | 0.001 |
| The bars, with a text | 0.04 to 0.05 | 6.7 | 7.2 to 7.8 |
| The newest rows, with a frequent text | 0.001 | 0.003 | 0.003 |
| The newest rows, with a rare or absent text | 0.04 | 4.0 | **28** |
| The bars, one service of 12 kept | 0.02 | 6.6 | 7.4 |
| The rows of one customer of 200,000 | 0.01 | 6.6 | 6.8 |

- **Two things the author or the administrator can do.** With `random_page_cost` at 1.1, for a fast disk, what is slow over 24 hours takes 0.8 s or less for the bars and 1.4 to 1.7 s for the rows; over 7 days it stays at 6.6 to 11.5 s.
  With a trigram index on the message as well (7 GB, made in 12 minutes), a rare or absent text takes 0.004 s on any period. It makes a frequent text slower: its bars take 0.9 s for 1 hour in place of 0.05, and 8.6 s for 7 days.
- **Stopped at 10 s**, a long query gave back after 10.3 to 10.5 s. It used no CPU in the 3 s after, and the next query was answered in 0.01 to 0.04 s.

**One order or one customer**, on a table of 100,000,000 steps of orders (16.7 GB; an order has 7 lines over 3 days, a customer about 500 in the month), the last rows first:

| | 7 days | 30 days |
|---|---|---|
| PostgreSQL, no index on the value | 7.2 to 7.4 | 7.2 to 7.5 |
| PostgreSQL, an index on (value, time, key) | 0.001 to 0.004 | 0.001 to 0.005 |
| DuckDB, no index | 0.03 to 0.10 | 0.03 to 0.32 |

**DuckDB**, a file of 2.9 GB in the order of time, needs no index: 0.1 s for the bars of 24 hours and 0.5 s for 7 days; 0.2 s and 1.2 s with a text; 0.04 s or less for the newest rows and the neighbours.
An index on the value changed nothing but the size of the file, 12.2 GB in place of 2.7. Stopped at 2 s, a query gave back after 2.0 s, and the process used 0.2 s of CPU in the 3 s after.

**What follows.** 10 s and 7 days are good defaults. One case of the first table goes past them, and the limit stops it. But the disk here is fast: where it is slower, what takes 7 s here can be stopped as well. The index on the time and the key is what makes a log
of this size usable on PostgreSQL. `longest_for` is worth its key.

On 2027-01-02, PostgreSQL 16 with its default settings, and DuckDB 1.5.6, on a cloud machine with 4 CPUs, 15 GB of memory and a disk that reads about 2.5 GB/s. The median of 3 periods or values, of one period for PostgreSQL without an index. Not measured: a table in partitions, several readers at once,
any other database. The scripts are `tests/load/explore.py` and `tests/load/explore_support.py`.

## Steps

Each is reviewed alone, and useful alone. A size S is up to two days, M up to five.

| | What | Alone, it gives | Size |
|---|---|---|---|
| 1 | The generated table and its measures. The key `explore`, its checks, and the SQL of the bars and of the rows, for each database. No page | The limits above, proved or changed | M |
| 2 | The page: the period with its hours and minutes, the search box, the bars, the newest rows, older and newer | The log search, without the clicks | M |
| 3 | On a value: keep only it, leave it out. A row opened in full. The choices in the page's address | Most of the support case | M |
| 4 | Before and after a row; `around` in a link | The support case, whole, and the slow job | S |
| 5 | A stretch of time taken on the chart, with the mouse and with the keyboard | The log search, whole | M |
| 6 | Groups and measures of a number on the same page | The slow job, whole | S |

The security page changes with step 2. **After step 4, 1.19 can go out**: the period can be typed, and a slow job can have a report of its own until step 6.

In 1.20: the values themselves drawn in time, several measures on one axis. The key `explore` says nothing of measures now, so that they can be added to it without changing what is written.

Later, if asked for: new rows as they arrive, several sources on one time axis, and what was found kept as the draft of a report. All three are in the roadmap as P2. The first asks the
database again and again, so it needs the measures of step 1.

## Rejected

| Alternative | Why not |
|---|---|
| A box where readers type SQL | A reader would have the rights of the board's account, and row-level security would be a wish |
| A new kind of file | Rights, row-level security, links, tests and history would be written twice, and could differ |
| Opening a table by its name alone, with every column it has | A column added to the table next month would be open to all that day, with no review |
| A store of our own for logs, with an index | Another product. The logs stay where they are |
| The rows loaded in the browser and searched there | A limit of rows that reads as an answer, and every row sent to each reader |

## Questions for the owner

1. **One page for all, or a mode of a report's page?** This page proposes another layout when a report has `explore`. Answered for now: a report may have both. With no chart of its own, it opens on *Explore*.
2. **Open by default, or column by column?** Here every named column can be filtered and grouped unless it says no. Safer: nothing is, until it is named in `explore`. Longer to write. Answered for now: as proposed.
3. **10 seconds, 7 days**: should an author be able to go past the first? Answered for now: the author sets the seconds, never above the datasource's `timeout`; 10 is the default.
4. **Downloads**: what is on the page only, or the rows of the period, as a report allows (100,000)? Answered for now: what the report's own `export` allows, and the file says when it is cut.
5. **Which databases first?** PostgreSQL and DuckDB can be measured here. Where are the logs of the people who ask: there, ClickHouse, a warehouse, files?
6. **Who is the first user?** Answered: support first. The steps are in that order.
