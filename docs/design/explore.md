# Explore: logs, support, debugging

Status: proposed, 2027-01-02, for yamlboard 1.19. Nothing is built, and nothing here was measured or tried: what is to be measured says so. The data in the examples is invented.

Someone who looks for the cause of a problem does not know the question in advance. A report answers a question that its author had. Here an author **opens** some columns of a table,
in a file that is reviewed, and a reader goes where they want inside it. No report is written for that question, and no reader writes SQL.

## Three people at work

The owner chose support as the first user: that case leads, here and in the steps.

**1. A support case.** *A customer says that order 4812 never arrived.* The view `order_events`: `at`, `order_id`, `customer_id`, `step`, `result`, `detail`.

1. They start from a number, not from a time: `order_id = 4812`, over the last 30 days. Seven lines, oldest first.
2. The last one says `step = carrier`, `result = refused`. They keep that `result` and drop the order: how many others today?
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
  select at, id, level, service, host, request_id, customer_id, message
  from app_log
  where at >= :since and at < :until and region in (:reader_regions)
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
  longest_of: {customer_id: 30d, request_id: 30d}   # … unless one value of this column is kept
result_columns:
  - {name: at, type: timestamp}
  - {name: level}
  - {name: request_id, link: {report: requests, filters: {request_id: request_id}, around: 5m}}
  - {name: message, explore: shown}     # read, but neither grouped nor listed
```

- **The columns are those of `result_columns`.** In an explored report, each one can be filtered, grouped and counted unless it says otherwise. That is the one thing that changes:
  an author opens a column by naming it, without `filterable` and `groupable` on each.
- **The measures are fixed**: how many, and on a number the sum, the average, the smallest, the largest, with the percentiles where the database has them.
- **The page**, from top to bottom: the period and the search box, what is kept and left out, the chart, the rows, the newest first. The same page for the three examples. The third one groups by
  `step` and measures `seconds` in place of counting.
- A report without `explore` does not change.

### What stays refused

- **No SQL from a reader**, nor an expression, a regular expression or a join. Every value is bound.
- **The author decides what is opened.** A column that `result_columns` does not name does not exist for the page. It cannot be searched or filtered either, as it could be learnt letter by letter.
- **A reader's rights are in every query**: the chart, the rows, the neighbours, the lists, a link's target. `:reader_…` is in the report's `sql`, which each of them goes through.
- **No exploring in an API or a joined report** in 1.19: both load rows before they filter.
- **What is typed in the search box is not in the run log**, as for a searched list: its length is. The audit trail says who explored what, as for a report.

`docs/concepts/security.md:15` must change in the same commit as the first page. It says that a reader is not trusted to *"choose SQL, a column or an aggregate the report does not allow"*. It is still true word for
word, but what "allow" means becomes wider. Proposed: *"… In a report with `explore`, every column that it names is allowed, in any combination: open there only what its readers may see side by side."* A log often holds
personal data and sometimes a secret. The guide must say it before the example, and `validate` must ask for `rights` on a board that has sign-in.

## What it costs

The aim is that a table of 100 million rows is safe to open, for the database and for the board. **To be measured in step 1**, on a generated table of that size, on PostgreSQL and DuckDB at least.

| Limit | How |
|---|---|
| **Time** | `explore` needs a range that the `sql` itself binds, and `longest`. `validate` refuses the report otherwise. The period is in the author's own SQL, so that a partition or an index serves, whatever the database makes of a filter around it |
| **Time, for one value** | Seven days are too short for support: an order is looked for over a month. `longest_of` names the columns for which the author allows more, once **one value of the column is kept**. Not when it is left out, nor for a text, nor for several values: these can still read every line. It is for a column that has an index; yamlboard cannot see that in the file, so the seconds stay the limit if it has none. `validate` refuses a `longest_of` that is not longer than `longest`. When the value is dropped, the period becomes `longest`, with the same end, and the page says so. The key stays only if step 1 measures a real gain with an index |
| **Seconds** | Each query is stopped at 10 s, or at the datasource's `timeout` if shorter. The page then says what to do: a shorter period, or a value to keep |
| **Rows** | 100 at a time, 1,000 on the page. No count of every row: the chart's bars already give it. The next rows are read from the last one's `time` and `key`, never by skipping those before |
| **Bars** | 120 at most. The step follows the period: seconds, minutes, hours, days |
| **Queries** | Two for a page, the bars and the rows. A new choice stops those before, on the databases that can. The list of a column's values is asked for when it is opened, for the same period |
| **Kept results** | As any report's. A period that ends now changes each minute, so the cache helps little here |

What these limits do not do:

- **A text anywhere in a message reads every line of the period.** Without an index for it, the seconds are the limit, and the reader gets an answer that says so, never part of the lines as if it were all.
- **A warehouse that bills what it reads** bills each look. `run: on_request` is there for it, and the guide must say so. Nothing in yamlboard counts bytes.
- **An index is the author's to make**: on the time and the key, and for the text. The guide gives those that were tried, and only those.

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

1. **One page for all, or a mode of a report's page?** This page proposes another layout when a report has `explore`. Can a report have both, a chart to open on and an *Explore* beside it?
2. **Open by default, or column by column?** Here every named column can be filtered and grouped unless it says no. Safer: nothing is, until it is named in `explore`. Longer to write.
3. **10 seconds, 7 days**: should an author be able to go past the first? `longest` is theirs.
4. **Downloads**: what is on the page only, or the rows of the period, as a report allows (100,000)?
5. **Which databases first?** PostgreSQL and DuckDB can be measured here. Where are the logs of the people who ask: there, ClickHouse, a warehouse, files?
6. **Who is the first user?** Answered: support first. The steps are in that order.
