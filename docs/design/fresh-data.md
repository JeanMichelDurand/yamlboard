# Fresh data: the cache follows the data, and chosen pages are ready

Status: proposed, 2027-01-02, for yamlboard 1.18. Nothing is built. What was checked in 1.17.0 says so; no speed was measured for this page.

Today a result is kept for a time, 10 minutes by default ([Cache](../how-to/cache.md)). Data loaded every hour is read again for nothing,
and data loaded a minute ago is shown late. Here an author writes a small query whose answer changes when the data does. The board
asks it every few seconds and keeps a result for as long as the answer is the same. When it changes, the pages on a list are read
again before anyone opens them.

A report that does not ask for this works as in 1.17: same cache, same durations, same statements, no new thread.

## Decisions

1. **One version per thing read**: a datasource has one, a report or a source of a joined report can have its own. Never one for the board.
2. **The version is read before the query, and the result is kept under it.** If new data comes in between, new rows are kept under the
   old version and read once more later. Old rows are never kept under a new version.
3. **A time limit stays behind the version**, for what the version does not see.
4. **When the version is not known, the report is cached by time**, as one without a version.
5. **A call from the job that publishes only says "look now".** It carries no version and no data. A lost one costs at most the wait for the next look.
6. **Preparing fills the cache and nothing else.** A reader still goes through sign-in, rights and their own values, and finds a
   prepared result only by asking for the same statement with the same values.

## The keys

```yaml
# datasources.yml
warehouse:
  url: "postgresql+psycopg://reporting:${PGPASSWORD}@db:5432/dwh"
  version:
    sql: select max(finished_at) as data_at, count(*) as loads from ops.loads where status = 'done'
    every: 10s        # between two looks. 10s by default, from 1s to 1d
```

```yaml
# stock.yml: this report reads one table, loaded apart from the others
version:
  sql: select max(batch_id) from stock_batches
```

```yaml
# board.yml: prepared when new data is there, in this order
prepare:
  dashboards: [Sales overview]     # by name, those of the folder
  reports: [stock, sales]          # by id
```

- The most specific `version` wins: the source's, in a joined report, or the report's; then the datasource's. `version: off` takes a report out.
  A joined report has no `version` of its own: each source says its own, in the report or in the shared sources.
- **The version is the whole row**: every column, with its type. A column named `data_at`, a date or a time, is also the age that the page shows.
- It takes no parameter and no reader value: one answer for everybody. `validate` refuses a `:name`, and SQL that is not one query.
  `check` runs it, says how long it took, and refuses an answer that is not one row.
- `cache` keeps its meaning, the longest a result is reused. With a version and no `cache`, that is a day, not 10 minutes. `cache: off` and
  `--cache-ttl 0` still turn everything off, the looks and the preparing too.
- An API has no `version` in 1.18. Its rows are kept by time.
- **Upgrade the boards first.** 1.17 ignores `version` in a report, but refuses a `datasources.yml` that has one (both checked).

### A good version

| The query | What it sees |
|---|---|
| A table that the load writes in the same transaction as the data, or after it | Everything, a correction of the past too. The one to recommend |
| `max(updated_at), count(*)` | New and changed rows, and most deletions. Not a row whose transaction began earlier and was committed later |
| `max(day)` | New days only. **A correction of the past is missed** |

The guide must say two things. The version must be written with the data or after it: written before, old rows would be kept under it. And
it must be read from the same server as the data: behind one address that leads to several copies of a database, the version can come from
one that is ahead, and the rows from one that is late. The time limit ends both mistakes; it does not prevent them.

## How a result is kept

The board gives each version a number of its own, which goes up each time the row changes, even back to an earlier one. A result's key is
what it is today (datasource, SQL, values with the reader's among them), with these in place of the time slot:

- the number of the version of each thing the report reads, and the time slot for each that has none;
- the day, in UTC and in the board's zone, as a report's SQL can say `current_date` with no change in the data;
- the reader's last refresh, as today.

A page run reads the numbers once, so that its charts on one datasource agree. They are still several statements: a load that ends
between two of them can show in one chart and not in the other until the next look, as today.

**Another store than Streamlit's.** `st.cache_data` keeps 256 results per duration, whatever their size, and cannot drop those of one
version. With a limit of a day, old versions would fill it and push out what was prepared. Results with a version go to a store of ours,
like `keep.Keep`, which already keeps charts within a limit in bytes: it drops the old version's results once the new one is
known, and a statement asked by several readers runs once. The results of other reports stay where they are.

**Periods that end now.** *Last 7 days* and *last hour* on a time, not on a date, end at the current minute, so their statement changes every minute
(checked: two statements a minute apart). Nothing prepared would be found two minutes later. For a report with a version, "now" becomes the
minute the version was first seen, and moves on once it is 10 minutes old, the age a result can have today. Such a report is therefore ready
for the 10 minutes after new data, not for longer. Dates and whole periods, such as *this month*, are not concerned.

## Looking

One thread per datasource that has a version, as `deployed.Follower` does for a deployed copy. It looks at the versions that somebody
used in the last 10 minutes, and at those of the prepared pages. The first page that needs a version not yet known waits for it, 5 seconds at most.

| Case | What happens |
|---|---|
| **It fails** | The last known version holds for the report's `cache`, else the board's `--cache-ttl`, counted from the last good look. After that, results are kept by time. The log says it once, and once when it is back. An unchanged version is the same version again |
| **It is slow** | It is stopped after 5 seconds, or the datasource's `timeout` if shorter, and counts as a failure. No reader waits for it, but for the first look. The next look waits `every`, or 10 times what this one took if that is longer |
| **It hangs**, its driver never answering | It counts as a failure from the 5th second. No second look starts behind it |
| **It gives no row, or only NULLs** | No version: kept by time, and the log says so. An empty table gives a NULL, which cannot be told from a wrong filter |
| **It gives several rows** | A mistake of the author: the same, and `check` refuses it |
| **Two looks at once** | Never: one at a time for each version, so that a late answer cannot replace a newer one. A call during a look asks for one more after it |

**Several readers at once.** The first to ask runs the statement, the others wait for its result or its error. This is so today within one
process (checked: 20 threads, one run) and stays so, also with what is being prepared.

**Several replicas.** *1.17 has no cache shared between replicas*: it is in the roadmap under "Later". Each replica looks, keeps and prepares for
itself, so the database gets each query once per replica, and two replicas can differ for the time of one look. A reader stays on one
replica, so they do not see the data go back and forth. If a shared cache comes, its key needs the version's row in place of the number,
which means something in one process only.

**Load on the database.** At `every: 10s`, one version costs at most 8,640 looks a day on each replica (86,400 / 10), and none
while nobody reads and nothing is prepared. On a warehouse that bills its running time, a look every 10 seconds can keep it from stopping: the guide
will say to write `every: 1h` there and let the job call. Looks are counted in the metrics, and are not in the run log one by one, which
they would fill: only a change and a failure are.

## The call

`yamlboard run DIR --hints [HOST:]PORT` opens a small server of its own, as `--metrics` does: off by default, on this machine only unless the address
says otherwise, never on the readers' port, which the pages' sign-in does not protect.

```bash
curl -X POST -H "Authorization: Bearer $YAMLBOARD_HINT_TOKEN" http://board:9465/look
```

- **Who may call:** whoever has the token, which the board reads from `YAMLBOARD_HINT_TOKEN`. Without the variable, or with fewer than 32 characters,
  `--hints` does not start. Compared in constant time, never logged.
- **What it does:** every version in use is looked at now. Only the token is read: nothing else in the call counts.
- **The answer:** `204`, or `401` for a wrong token. It names no datasource and does not wait for the look.
- **Too many calls** are one look a second at most.
- It is plain HTTP, for a private network. Further away, it goes behind a proxy with HTTPS.
- Behind a load balancer, one replica gets the call and the others see the change at their next look. A job that wants all of them calls each.

## Preparing

A round starts when a version changes, when the board starts, and when the reports folder changes. It goes down the list and asks for what each page
asks when it opens with its default parameters and filters. What is already there costs nothing.

- **Readers first.** One statement at a time per datasource. New data during a round does not start the list again: it goes on
  under the new version, then reads again the pages it had done under the old one. So the last pages of a long list are not always the ones left out.
- **Row rights.** The board cannot list its readers: `access.yml` holds domains and groups, not people. It remembers, in memory, the sets of values
  of the readers who opened a listed page in the last 24 hours, and prepares once for each set, 20 a page at most, the most recent first. Two
  readers with the same values share one. After a restart, the first reader of each set waits, as today.
- **A prepared result never reaches another reader.** The values are in the statement and in the key, as today; no result is looked up by
  page, report or group. The sets are dropped when `access.yml` changes, and are never written to the log.
- A report that binds `:reader_email` is not prepared: there would be a set for each person. `validate` says so.
- **Not ready:** a page opened from a link with filters, a saved view, or the settings a reader left. They wait for their query, as today.
- **The run log** marks these runs as prepared, and the [usage pack](../how-to/usage.md) must not count them as readings. The audit trail has nothing until
  a reader gets the rows; then it says so, as for any result of the cache.
- A listed page without any version is refused by `validate`. A chart without one, on a dashboard that has others, is a warning: it is not prepared.
- Only results are prepared. Drawing the charts stays, so this alone does not reach the roadmap's 200 ms.

There is no "start page" setting today: a board opens on the reader's last report, else the first of its list. The page people start from is one of the names on the list.

## What the page says

| Case | Beside the title |
|---|---|
| Without a version | `as of 14:32 UTC`, as today |
| With one | `as of 14:32 UTC, no newer data at 16:05` |
| With `data_at` | `data of 14:30 UTC, no newer data at 16:05` |
| The version cannot be read | `as of 14:32 UTC, newer data not checked since 14:50` |

- A chart that joins sources shows the oldest `data_at`, and none if one of its sources does not have it. A dashboard has no age of its own: each chart says its own.
- `data_at` is one time for everybody, whatever their rows. An author who would not show it gives it another name.
- **An open page does not change by itself.** The next click does it. With auto-refresh, a report with a version is drawn again
  on the timer, and its queries run only if the version changed. The refresh button still runs them each time, and looks now.

## Elsewhere

- **Exports, alerts and mailings by command** read the database each time, with no cache: no change. Running an alert when new data is there is a later idea.
- **A download of every row** runs its own statement, as today.
- **yamlboard lite and the dev app** accept the keys and do nothing with them. Lite has no cache and no version to ask.
- **A deployed copy**: the keys come with the folder. A new copy with the same version query keeps the number, and the results of the reports that did not change.
- **Joined reports**: the rows loaded into DuckDB are kept under the numbers of their sources, in place of the time slot of `sources.engine_at`.
- **DuckDB files** run one statement at a time: a look waits behind a long query, and that wait is not counted in its 5 seconds.

## Tests

1. **Never old as new.** A made-up database, a clock and a random order of loads, corrections, looks, queries, failures and calls, many
   times: a result kept under a version never has rows older than it. The same test must fail when the version is read after the query.
2. **One query, not N.** Threads released together at a change; the runs are counted in the log. Also while the page is being prepared.
3. **Rights.** Two readers with other values, one prepared: the other gets their own rows and a run of their own. Again after `access.yml` changed.
4. **Ready means ready.** For each listed page of the examples: prepare, open it, and no statement runs. This is what keeps the preparing
   and the pages from drifting apart.
5. **Nothing changed.** On a folder without the keys: the same statements and keys as 1.17, no thread, no port. The existing cache tests are not edited.
6. Each row of the table of failures; the call with no token, a wrong one and a flood; the usage pack on a log with prepared runs.
7. On PostgreSQL, MariaDB and Oracle in CI. Two replicas: each sees the change by itself. Snowflake, BigQuery and Databricks will not have been tried,
   nor what a look costs there: the guide must say it.
8. Measured before and after, with the script of `tests/load`: a listed page after new data, and the memory of the new store. Its limit in bytes comes from there.

## Patches

| | What | Alone, it gives |
|---|---|---|
| 1 | `versions.py`: the looks, the numbers, the failures. No Streamlit, used by nothing yet | The hard part, tested alone |
| 2 | The keys of a datasource and a report, `validate`, `check`, the store, the page's words, `cache.md` | The cache follows the data |
| 3 | Joined reports and shared sources | Several versions in one report |
| 4 | `prepare`, without row rights, with "now" held for 10 minutes | Pages ready for everybody |
| 5 | The sets of reader values | Pages ready with row rights. Alone, as it is the one to review for rights |
| 6 | `--hints` | The call |

1.18 can ship after any patch from the second on.

## Rejected

| Alternative | Why not |
|---|---|
| One version for the board | A load of one table would throw away every result |
| The publishing job sends the version, or empties the cache | A lost call would leave old data shown as current, and whoever can call could decide what is shown |
| No time limit behind the version | One bad version query would show old data for ever |
| Look when a reader asks, with no thread | Every opening would wait for a look, and nothing could be prepared |
| The database tells the board (triggers, `LISTEN`) | One way per database, and often a right to write. The board only reads |
| Work the version out from the tables' own metadata | Another rule for each database, and a view or a joined table hides what is read |
| The version's text in the key, in place of a number | A version that comes back would bring back what was kept under it before, rows read between two looks included |
| Prepare by opening the real pages in a hidden browser | Heavy, and it would need a reader's session |
| Prepare for every combination of the rules of `access.yml` | It doubles with each rule, for readers who may not exist |
| Replicas that agree through the board's storage | A database for a feature that must work without one |

## Open choices

| Question | Recommended | The other way |
|---|---|---|
| While a new version is being read, should readers get the old rows, marked as such? | No: they wait, as today, mostly for a result already on its way | Faster, but two readers see two figures, and each chart needs a third state |
| The time limit with a version and no `cache` | A day | The board's 10 minutes: safer with a bad version query, but it asks again for nothing |
| "Now" held for up to 10 minutes | Yes | Exact to the minute: pages with such a period are never ready |
| The list of prepared pages | In `board.yml`: its cost and its order show in one place | `prepare: true` in each report and dashboard |
| An open page that redraws itself on new data | Not in 1.18 | Close to "new rows shown as they arrive", planned for 1.19 |
| A version for an API | Not in 1.18 | A second `request`, for APIs that say when they changed |
| A version read from another datasource than the data | Not in 1.18: the order of decision 2 would rest on two servers | Cheaper when the data is in a warehouse billed by its running time |
