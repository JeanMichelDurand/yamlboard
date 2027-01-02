# Fresh data: the cache follows the data, and chosen pages are ready

Status: accepted after a review, 2027-01-02, for yamlboard 1.18, and built, but for the pages with row rights. What was checked in 1.17.0 says so.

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
4. **When the version is not known, or was not confirmed lately, the report is cached by time**, for the board's duration at most.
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
# stock.yml: it also reads a table whose load writes nothing in ops.loads
version:
  sql: select max(batch_id) from stock_batches
```

```yaml
# board.yml: prepared when new data is there, in this order
prepare:
  dashboards: [Sales overview]     # by name, those of the folder
  reports: [stock, sales]          # by id
```

- **A report's `version` is added to its datasource's: a change of either one counts.** The load of `warehouse` above still makes `stock` be read again. So
  one line in a report never hides what its datasource watches. There is no "mine only": `version: off` takes a report out of both.
- A joined report has no `version` of its own: each source says its own, in the report or in the shared sources, added to its datasource's.
- **The version is the whole row**: every column, with its type. A column named `data_at`, a date or a time, is also the age that the page shows.
- It takes no parameter and no reader value: one answer for everybody. `validate` refuses a `:name`, and SQL that is not one query.
  `check` runs it, says how long it took, and refuses an answer that is not one row.
- It is a statement like a report's: one query (`one_statement`), rolled back, stopped at its time limit. Its row is in no log and no error:
  the log has the number the board gave it, and a failure is one of the sentences of `engine._KINDS`. `yamlboard mcp` never returns it.
- `cache` keeps its meaning, the longest a result is reused, and its default: the board's 10 minutes. **With a version, write a longer `cache` beside it**,
  such as `cache: 1d`, once the version is known to see every change. It is not done alone: a `version` on a datasource reaches all its reports, those on tables
  the load does not write too. `cache: off` and `--cache-ttl 0` still turn everything off, the looks and the preparing too.
- `validate` warns when the SQL of a report with a version reads the clock (`now()`, `current_date`): its result changes with no new data.
- On a DuckDB in memory, a version can read files (Parquet, CSV), which are the same for every connection, but not tables: each connection is a
  database of its own. One that names a table fails, and the report goes by time. `validate` warns of it.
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
one that is ahead, and the rows from one that is late. The time limit ends both mistakes; it does not prevent them. It also says that a prepared page
wants a written `cache`, or it is ready for 10 minutes only.

## How a result is kept

The board gives each version a number of its own. It goes up each time the row changes, even back to an earlier one, and no number is used twice in a
process. A result's key is what it is today (datasource, SQL, values with the reader's among them), with these in place of the time slot:

- the number of each version the report depends on, and the time slot for each thing it reads that has none;
- the day, in UTC and in the board's zone, as a report's SQL can say `current_date` with no change in the data;
- the reader's last refresh, as today.

**A number is used only while it is confirmed**: the last look that gave it began less than a minute ago, or the next one is not more than 10 seconds
late. After a call, a look must begin within 6 seconds, or the number is not used until one does. Otherwise, and as soon as a look fails, the report is cached by time: the board's duration, or the report's `cache` if it is shorter,
never longer. A board that nobody used for 10 minutes has stopped looking, so its first reader waits for a look before any number is used.

A page run reads the numbers once, so that its charts on one datasource agree. They are still several statements: a load that ends
between two of them can show in one chart and not in the other until the next look, as today.

**Another store than Streamlit's.** `st.cache_data` keeps 256 results per duration, whatever their size, and cannot drop those of one
version. With a `cache` of a day, old versions would fill it and push out what was prepared. Results with a version go to a store of ours,
like `keep.Keep`, which already keeps charts within a limit in bytes: it drops the old version's results once the new one is
known, and a statement asked by several readers runs once. The results of other reports stay where they are.

- **The run belongs to the store, not to the reader who asked first.** If they leave, the others still get the result. Each one who gets it has their own
  line in the audit trail, and is checked again when they get it.
- **A result that arrives for a dropped number** goes to those who asked and is not kept.

### With cancelling

A statement that nobody waits for is stopped ([Cancelling](search-and-request.md#cancelling)). One register says who waits, `running.py`; the store tells it.

- **Who waits for a run is counted, not who wants a result.** A reader who refreshed waits for a new run: the one they left stops, if nobody else waits for it.
- **Who arrives while a run is being stopped** makes it again, and never sees *cancelled*. Nothing of a stopped run is kept.
- **A round counts as one who waits**, and no click stops it. It lets the readers' queries go first, but when one of them is the very one it is to read, it waits for it with them.
- **A look is for everybody**: no reader stops it.
- **A list that is searched** is kept under the versions too, by its SQL and its values, the reader's among them. On the report's datasource, the versions are
  the report's. On another one, they are that one's. If it has none, the list is kept by time, for the board's duration at most: the report's long `cache` was written for its version.
- **"Now" is held for a search too**: a list without `sql` is the report's own rows, in the period of the page.
- **The labels of the values that a report's view filters on** are part of what its page asks, so they are prepared. Not those of a list on another datasource,
  which the report's version says nothing of: that page asks one more query.

**Periods that end now.** *Last 7 days* and *last hour* on a time, not on a date, end at the current minute, so their statement changes every minute
(checked: two statements a minute apart). Nothing prepared would be found two minutes later. For a report with a version, "now" is held: it is the
minute the version was first seen, and moves in steps of 10 minutes from there, counted on a clock that no change of the machine's time moves. Seen at 14:32:20, it is 14:32
until 14:42:20, then 14:42. So such a report is ready for the 10 minutes after new data, not for longer. Dates and whole periods, such as *this month*, are not concerned.

- The page shows the two bounds it used: *last hour, 13:32 to 14:32*. A download of every row uses the same ones.
- It is never of the day before: at midnight, in the board's zone, it moves to the first minute of the day.
- If the machine's time is set to another one, "now" is the current minute until the next change of the data.
- Without a usable number, "now" is the current minute. Exports, alerts and mailings by command always use the real one.

## Looking

One thread per datasource that has a version, as `deployed.Follower` does for a deployed copy. It looks at the versions that somebody
used in the last 10 minutes, and at those of the prepared pages, and ends when there are none. A page that needs a version with no usable number waits for a look,
5 seconds at most, unless the last one has just failed, or none can come in time: another version of the same datasource has held the thread for more than 5 seconds.
The next look comes `every` after the last one ended, or 10 times what it took if that is longer, 3 minutes at most.

| Case | What happens |
|---|---|
| **It fails** | By time at once, until a look succeeds. The log says each reason once, and once that it is back. An unchanged row is the same number again |
| **It is slow** | It is stopped after 5 seconds, or the datasource's `timeout` if shorter, and counts as a failure. An answer that comes later is dropped |
| **It hangs**, its driver never answering | It counts as a failure from the 5th second. No second look starts behind it; the datasource's other versions stop being confirmed, and go by time |
| **It gives no row, or only NULLs** | No version: kept by time, and the log says so. An empty table gives a NULL, which cannot be told from a wrong filter |
| **It gives several rows** | A mistake of the author: the same, and `check` refuses it |
| **Two looks at once** | Never: one at a time for each version, so that a late answer cannot replace a newer one. A call during a look asks for one more after it |
| **The machine's time changes** | Nothing: every duration is counted on a monotonic clock. Only the times shown to readers are the machine's |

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

- **Who may call:** whoever has the token, which the board reads from `YAMLBOARD_HINT_TOKEN`, a `${file:/path}` too (`refs.py`, so it is taken out of every
  message). Without it, or with fewer than 32 characters, `--hints` does not start. Two tokens, with a comma between them, are both accepted while a job moves to
  the new one. Compared in constant time.
- **What it does:** every version in use is looked at now, **then about 5 and 30 seconds later**: a job can call just before the others see what it committed.
- **The answer:** `204`, or `401` for a wrong token. It names no datasource and does not wait for the look. Another path is a `404`, another method a `405`.
- **What is read:** the headers, 8 KB at most, within 5 seconds, 16 requests at once at most. A body is thrown away.
- **Too many calls** are one look a second at most, and never sooner than 10 times what the last look took (3 minutes at most). A refused call costs no look.
- An accepted call is in the log with its caller's address. Refused ones are counted in the metrics.
- It is plain HTTP, for a private network. Further away, it goes behind a proxy with HTTPS. In Docker, it must listen on `0.0.0.0` inside the container, its
  port published for the job's network only. A load balancer that serves the readers must not send this port on.
- Behind a load balancer of its own, one replica gets the call and the others see the change at their next look. A job that wants all of them calls each.

## Preparing

A round starts when a version changes, when the board starts, when the reports folder changes, and when the day does, in UTC or in the board's zone: a result is of one day. It goes down the list and asks for what each page
asks when it opens with its default parameters and filters. What is already there costs nothing.

- **Readers first.** One statement at a time per datasource, after those of the readers that run there, 10 seconds at most. Each datasource has its own rounds: one that hangs does not stop the others.
- A page that fails is read again a minute later, then after twice as long each time, half an hour at most: one error at night must not leave a page unprepared all day,
  nor a broken one load the database.
- A new day alone waits up to a minute, by chance, so that the replicas do not all ask at midnight. The wait is drawn once a day: a version that comes and goes meanwhile does not put the pages off. A page that fails does not change that for the others.
- Ready means that the results are in the store when the round ends. If some had no room there, the log says so once.
- **It ends.** New data during a round does not start the list again: it goes on under the new version, then does **one** more pass, for the pages
  done under the old one. Whatever comes after waits for the next round, which starts a minute after the last one ended at the soonest. So data that changes all the
  time makes the board neither read without a stop, nor always leave out the last pages. The metrics count the rounds and those that ended with a page not ready.
- **A report that binds a reader's value is not prepared in 1.18**, as the board does not know its readers' values ahead: see [Later](#later-pages-ready-with-row-rights).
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
| A newer version is known | The chart reads again. If it is not drawn again, `as of 14:32 UTC, newer data is there` |
| No usable number | `as of 14:32 UTC`, as today: nothing more is known |

- **The second time is when the last look that gave this result's own number began**, not when it ended, nor the last look of all. Each result carries its number,
  so a page drawn slowly cannot give an old result the time of a newer look.
- With two versions, the second time is the earlier of their two looks, and there is newer data if either changed.
- A chart that joins sources shows the oldest `data_at`, and none if one of its sources does not have it. A dashboard has no age of its own: each chart says its own.
- `data_at` is one time for everybody, whatever their rows. An author who would not show it gives it another name.
- **An open page does not change by itself.** The next click does it. With auto-refresh, a report with a version is drawn again
  on the timer, and its queries run only if the version changed. The refresh button still runs them each time, and looks now.

## Elsewhere

- **Exports, alerts and mailings by command** read the database each time, with no cache: no change. Running an alert when new data is there is a later idea.
- **A download of every row** runs its own statement, as today, with the page's held "now".
- **yamlboard lite and the dev app** accept the keys and do nothing with them. Lite has no cache and no version to ask.
- **A deployed copy**: the keys come with the folder. A new copy with the same version query keeps the number, and the results of the reports that did not change.
- **Joined reports**: the rows loaded into DuckDB are kept under the numbers of their sources, in place of the time slot of `sources.engine_at`.
  - **The results made from them end with them.** One made nine minutes after the rows were loaded is as old as the rows, not new.
  - **A source without a version** (an API, or `version: off`) changes unseen. So the whole is kept for the board's duration at most, "now" is not held, the page
    does not say that no newer data is there, and it is not prepared. The versions of the other sources still count: a change of one loads all again.
  - All the sources are loaded again when one changes, as they are one load. Keeping the others would save queries, and need their rows twice in memory.
  - The rows of an older version are let go, 10 seconds after their last use. All the loads together keep their limit of 300 MB, which was there before.
  - The age of the data is the oldest `data_at`. A day counts from its first instant.
  - Read ahead, a report that joins takes its turn on each of its databases at once, and holds none while it waits. Who asked first goes first, but a
    report that waits for one database lets three pages of the others pass, then goes next; not if that database has been busy for 10 seconds, as one that hangs must not stop
    the others. Once it has its turn and one of them hangs, it does hold the others, until that one's time limit. It also waits for readers, up to 10 s, while it holds them all.
- **DuckDB files** run one statement at a time: a look waits behind a long query, and that wait is not counted in its 5 seconds.

## Later: pages ready with row rights

Designed, reviewed on 2027-01-02, and left out of 1.18 until a board has measured the need. `access.yml` holds domains and groups, not people, so the board would remember the
sets of values used on a prepared page, and read the page ahead once for each set.

**The one rule.** Preparing only fills the store. A reader gets a result only by asking, from their own session, the same statement with the same values. Nothing is looked up by
page, person, group or set. So a mistake in the sets can cost queries or memory, and cannot show rows to the wrong reader.

- **Off, unless a page of `prepare` asks for it.**
- **Which values.** Those that the report binds, and no others. Never `:reader_email`, which would be a set for each person, nor an empty set, which gives no rows. Not in a joined
  report: each set would be a DuckDB of its own, outside the store's limit in bytes.
- **Where they come from.** A set is added once the query of a signed-in or framed session came back. Never from an email, an alert, `export`, `check`, the board's own reading, an address, a saved
  view or a file. Not from a frame whose application can itself put the values in the token.
- **The statement is the reader's byte for byte**, its values in the same order, with the same types and the same repeats. Tested by counting the statements that reach the database.
- **When a right is removed.** Every set is dropped at any reload of the folder, not only when `access.yml` changes, and nothing is prepared while the rules do not load. A
  round checks it before each report.
- **When a person leaves.** Nothing names them. A set goes 72 hours after a reader last used it, so that Friday's reader is ready on Monday. Reading ahead is not a use.
- **Memory of the process only**: no file, no storage. The log says how many sets, and how many were left out, never which. The metrics get no new label. The audit trail has a line when a reader gets the rows, as today.
- **Limits**: 20 sets a page, the last used first, 100 in all, and a limit on the size of one, to be measured. Pages for everybody come first. The real limit is the time: a round must end before the
  next version, and the log says what was left out.
- **The guide must say** that a page that opens fast tells its reader that somebody with the same values used it in the last 72 hours; that the database gets queries for a person who left, for as long;
  and that a set is ready only on the replica that saw it.

## Tests

1. **Never old as new.** A made-up database, a clock and a random order of loads, corrections, looks, queries, failures and calls, many
   times: a result kept under a version never has rows older than it, and is never said to be current at a time when newer data was there. The same test must fail when the version is read after the query.
2. **One query, not N.** Threads released together at a change; the runs are counted in the log. Also while the page is being prepared.
3. **Rights.** Two readers with other values, one prepared: the other gets their own rows and a run of their own. Again after `access.yml` changed, with a
   frame's token, and with a joined report whose source binds a reader value.
4. **Ready means ready.** For each listed page of the examples: prepare, open it, and no statement runs. This is what keeps the preparing
   and the pages from drifting apart.
5. **Nothing changed.** On a folder without the keys: the same statements and keys as 1.17, no thread, no port. The existing cache tests are not edited.
6. Each row of the table of failures; the call with no token, a wrong one, a long or slow request and a flood; a first reader who leaves while others wait; the usage pack on a log with prepared runs.
7. On PostgreSQL, MariaDB and Oracle in CI. Two replicas: each sees the change by itself. Snowflake, BigQuery and Databricks will not have been tried,
   nor what a look costs there: the guide must say it.
8. Measured before and after, with `tests/load/fresh.py`: a listed page after new data, and the memory of the new store ([numbers](../reference/load.md#a-dashboard-after-new-data)).

## Patches

| | What | Alone, it gives |
|---|---|---|
| 1 | `versions.py`: the looks, the numbers, the failures. No Streamlit, used by nothing yet | The hard part, tested alone |
| 2 | The keys of a datasource and a report, `validate`, `check`, the store, the page's words, `cache.md` | The cache follows the data |
| 3 | `--hints` | The call |
| 4 | `prepare`, without row rights, with "now" held | Pages ready for everybody |
| 5 | Joined reports and shared sources | Several versions in one report |
| 6 | The sets of reader values | [Later](#later-pages-ready-with-row-rights), not in 1.18 |

## Rejected

| Alternative | Why not |
|---|---|
| One version for the board | A load of one table would throw away every result |
| The publishing job sends the version, or empties the cache | A lost call would leave old data shown as current, and whoever can call could decide what is shown |
| A limit of a day when a version has no `cache` | One line on a datasource would take every report there from 10 minutes to a day, those it does not see included |
| The last number kept for a while after a failure | Nobody would know whether the data had changed. By time is what readers have today |
| A report's version in place of its datasource's | More exact, but it hides without a word what the datasource watches |
| No time limit behind the version | One bad version query would show old data for ever |
| Look when a reader asks, with no thread | Every opening would wait for a look, and nothing could be prepared |
| The database tells the board (triggers, `LISTEN`) | One way per database, and often a right to write. The board only reads |
| Work the version out from the tables' own metadata | Another rule for each database, and a view or a joined table hides what is read |
| The version's text in the key, in place of a number | A version that comes back would bring back what was kept under it before, rows read between two looks included |
| Prepare by opening the real pages in a hidden browser | Heavy, and it would need a reader's session |
| Prepare for every combination of the rules of `access.yml` | It doubles with each rule, for readers who may not exist |
| Replicas that agree through the board's storage | A database for a feature that must work without one |

## Decided at the review

| Question | Answer |
|---|---|
| While a new version is being read, do readers get the old rows, marked as such? | No: they wait, as today, mostly for a result already on its way |
| "Now" held for up to 10 minutes | Yes, and the page shows the bounds |
| The list of prepared pages | In `board.yml`: its cost and its order show in one place |
| An open page that redraws itself on new data | Not in 1.18. It is close to "new rows shown as they arrive", planned for 1.19 |
| A version for an API | Not in 1.18 |
| A version read from another datasource than the data | Not in 1.18: the order of decision 2 would rest on two servers |
