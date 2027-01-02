# Choices searched as the reader types, and a report that runs on request

Status: accepted, 2027-01-02, for yamlboard 1.18. Built: patches 1 to 6, 1b and 1c of the [order of work](#order-of-work). "Tried" means run that day in one Linux container (4 cores, server, database and
browser on the same machine, one reader: a real network adds its own time): Streamlit 1.61, 1.64 and 1.69 in Chromium, PostgreSQL 16, DuckDB 1.5.6, SQLite 3.55.

Without the new keys, nothing changes: not the SQL, not the page. A `choices` that an older report already had, and that was ignored, still is, and `validate` says *not used*:
what is not a mapping, has none of the keys below, or is empty where no list can be. So does a `run` that says neither `on_request` nor `on_open`.

## A. Choices searched as the reader types

### Today

A filter lists the first 500 values of its field, found by running the report's SQL grouped by that field: 390 ms on a bare table of 2 million
rows, and the values after the 500th cannot be reached. A text parameter is a box to type in, with no list.

### What Streamlit allows

Tried: five keys, 600 ms apart, in each widget.

| Widget | Sent before Enter |
|---|---|
| `text_input(live=…)`, in 1.64 and 1.69 | Yes, after a pause in the typing: 250 ms by default |
| `text_input`, `text_area`, `chat_input` | No |
| `selectbox`, `multiselect`, with `accept_new_options` or not | No: they search, in the browser, the list they were given |

- `live` is not in 1.61 to 1.63, nor in yamlboard lite, which runs on Streamlit 1.62. There the same box searches on Enter, and says so.
- It has no effect inside `st.form` (its documentation), where the parameters are. The search goes above the form, as the period does.
- So no component of our own. A combobox of ours would cost its keyboard and screen-reader behaviour, a JavaScript to maintain, a check
  under a strict content security policy and a version for lite, to gain one thing: choices that drop down from the box itself.

Tried with the search in a fragment inside a popover, as the filters are, on 2 million rows: from the last key to the list on screen, median of eight
words, **285 ms with the default pause, 191 ms with a pause of 150**. What is ours is about 35 ms of it. The focus and the text stay in the box; Tab, then Enter, picks a choice.

**On the board itself**, timed in the page from the last key to the choices drawn, median of twenty words, the same rows, Streamlit 1.69, a key every 150 to 200 ms:

| Pause | Choices listed | Time | Searches a word | The same with a key every 90 to 140 ms |
|---|---|---|---|---|
| 150 ms | 50 | 264 ms | 3.8 | 1.0 |
| 100 ms | 50 | 214 and 217 ms | 3.8 | 3.6 |
| 150 ms | 20 | 223 ms | | |
| **100 ms** | **20** | **178 and 193 ms** | | |

Beyond the pause, with 50 choices, some 110 ms: about 12 for the search, under 25 for the rest of the page's run, 5 for the network of one machine, and the rest for the browser, which draws
fifty boxes. Hence 20 by default. With 10, nothing more is gained. When there are more choices than listed, each search is followed by the lookup of the exact value: as many statements again, by key.

### In a report

```yaml
parameters:
  - name: point
    label: Measurement point
    required: true
    multiple: true                   # patch 6; the SQL says: where point_id in (:point)
    choices:
      sql: |
        select id, description, unit, parent, area from points
        where site in (:reader_sites)
      datasource: catalogue          # default: the report's
      value: id                      # what is bound
      label: description             # what is read first
      show: [unit, parent]
      search: {description: anywhere, id: start}
      narrowed_by: {area: area}      # a column of this query: the parameter that narrows it
      min_length: 3
      limit: 20
result_columns:
  - name: customer
    filterable: true
    choices: {}    # no sql: searched in the report's own rows, that field only
```

On a field, `choices` takes the same keys, and `narrowed_by` names other fields: the values chosen in their filters apply to the choices. Without `sql`, all the other
filters apply, as today.

The reader sees the box, then the choices under it, in a list that scrolls past six, the label first, and *More than 20: keep typing*. What is chosen stands under the list, so that the choices do not
move as one is ticked. Under three letters, the box says how many are missing; `min_length: 0` shows the first choices at once, for a list that a parent has made short.

### Decisions

1. **The search runs in the database, with a limit**: `SELECT … FROM (<sql>) WHERE … LIMIT 21`. The text is bound. `%`, `_` and the escape character are
   escaped by the function that the *contains* filter uses, so they are ordinary characters. Case is ignored.
2. **What is searched is shown**: `search` takes only the columns of `value`, `label` and `show`, else `validate` refuses the report. A hidden column could be learnt
   letter by letter. The column of `narrowed_by` needs no showing: its value is the one the reader has chosen already. So only the values chosen narrow a list: a filter on a part of a text, or one that excludes, would tell a hidden column bit by bit.
3. **No sort in the database.** The 20 found are sorted on the page. Sorting all that match costs more as the word is common (table below). So
   the best match could be missing: a value equal to what is typed is looked up by its key, once the others are drawn, and shown on top.
4. **Rights.** The choices' SQL binds `:reader_…` as the report's does. If the report binds a reader value, in its `sql` or in any of its `sources`, that the choices' `sql` does
   not, the report does not load. Nor the other way round: limiting the list alone would hide a value, not its rows. This proves that the value is used, not that it is used as well: a reviewer must still read that SQL. Without `sql`, the rows are the
   report's own. `yamlboard changes` shows the choices' SQL, as it is a new thing that people can read.
   `yamlboard test` as a reader runs the choices too.
5. **The choices' SQL is held to the rules of the report's**: one statement (`one_statement`) in `validate`, `check`, `test` and `mcp`; rolled back; a time limit; an error is
   one of the sentences of `engine._KINDS`. The page never sends one that is certain not to be one query, validated or not. `mcp` returns no choice, no label and no count.
6. **A choice is a help, not a check.** A value from an address, a saved view or a default that is not in the list is bound and the report runs, with its own
   row rights. The page looks up the label of what is chosen (`value IN (…)`). One not found is shown as it is, with *not in the list*:
   the same words whether it does not exist or the reader may not see it. Addresses and saved views hold values, never labels.
7. **When the parent changes**, what was chosen stays, marked if it is no longer in the list. Nothing is removed in silence.
8. **`multiple`** expands into one bind per value, as the reader values do, 1,000 at most. It is accepted only as `IN (:name)`, and only with
   `required: true`: with no value, `IN` keeps no row, which reads as an empty report. An optional list is a filter. What is
   ticked for a parameter applies with the form's *Run*, as its other parameters do: applied at once, each tick of a list would be a query on the report's rows.
9. **Typing faster than the answers.** Streamlit shows only the last answer. Tried with answers of 1.5 s: *val*, *valve pu* and *valve pump* were all asked, and only the
   last one was shown. But the first two went on in the database: the board must cancel the search before (see [cancelling](#cancelling)).
   **In a fragment, as the box is, it is otherwise** (seen in the log of two readers on a list of 1.5 s, and in the code of Streamlit 1.69): a run of a fragment is never cut short by the next one, which waits for
   its end. One reader has one search at a time in the database, and the last one typed is late by the one before. So the new search cannot be what cancels the old: patch 1b
   stops the old one as soon as Streamlit has the next. On that list, the last choices came 1.7 s after the last key instead of 6.3: 25 searches for 6 words, 19 of them stopped.
10. **Time limit**: 5 s, or the datasource's `timeout` if it is shorter. Past it: *The search took too long: type more letters.*
11. **Cache**: a small one of its own, so that searches do not push the reports' results out; by SQL and values, the reader's among them. Two readers with other rights never share one.
    With a [version of the data](fresh-data.md#with-cancelling), searches are in the store of the reports' results, which has a limit in bytes and lets the least recently used go.
12. **No prepared statement**, for a search nor for any query of the board on PostgreSQL. psycopg prepares a statement after five runs, and PostgreSQL may then stop looking at its values. Tried:
    the same search on two columns took 1 ms ten times, then 1.8 to 2.1 s from the eleventh on, in one transaction or on a connection in autocommit. **The board did not have
    this**: it rolls back after each statement, and psycopg then forgets what it prepared (3.1 and 3.3). Eight statements of reports, twenty times each through the
    board's own engine: the same times before and after. `prepare_threshold=None` says it, rather than count on what the driver does at a rollback.
    An author's `prepare_threshold` in the address wins.
13. **Logs.** The run log has each search with the length of what was typed, not its text, and marks it as a search: the usage pack does not count it as a
    reading, and the metrics count it apart (`yamlboard_searches_total`). The audit trail has one `read` a tab for each box, not one per pause.
14. **The pause** is 100 ms where the board can [cancel](#cancelling) the search before. Elsewhere it is 250 ms, or Enter.

### Which index

PostgreSQL, 2 million rows, an id of 38 characters, a description of 39 on average, `gin_trgm_ops` on both and `text_pattern_ops` on `lower(id)`:

| Search | Median |
|---|---|
| Anywhere in the description, a rare word | 1 ms |
| The same, a common word (one row in seven or so) | 28 ms; 136 ms if sorted |
| The same, two letters | 896 ms; 2,168 ms if sorted |
| Start of the id, or anywhere in the description | 1 ms |
| Anywhere in the description, in one parent | 1 ms |
| No index, a word that is not there | 332 ms |

The start of a value is written `lower(id) LIKE lower(…)`, which the index on `lower(id)` serves: 0.2 ms, against 319 ms for `ILIKE`, which only a trigram index
serves.

Two letters are too short for an index of three-letter pieces: hence `min_length: 3`. The two text indexes took 173 and 137 MB for a table of 244 MB, and 17 and 14 s to build.
With 250,000 names under 8 levels, no index is needed: 45 to 85 ms.

| Database | Anywhere in a text | State |
|---|---|---|
| PostgreSQL | `pg_trgm`, GIN | Tried |
| DuckDB | None: it scans. 2 to 124 ms on one column, up to 275 ms on two | Tried |
| SQLite | It scans: up to 282 ms. An FTS5 table with `trigram` answers in under 1 ms, but not with the `ESCAPE` that we write | Tried |
| Oracle, SQL Server, MySQL, MariaDB, Snowflake, BigQuery, Databricks, Redshift, ClickHouse, Trino | Each has its own kind, or none, and some serve only their own operator, not `LIKE` | To try before the guide names one |

Where nothing helps, or where each query is billed by what it reads, the list belongs in a small database beside: that is what `datasource` is for. A DuckDB file
runs one statement at a time: a search there waits for the report that is running.

### What cannot search

- An API (`request:`): no SQL to search with. `choices` is refused, with the reason. A report that joins `sources` may have choices, if they name a datasource that is a database.
- A dashboard's variable searches the choices of each report that has the field and that this reader may open, each distinct query once, its reader values counted, and merges
  them, as today's list does.

## B. A report that runs on request

```yaml
run: on_request      # default: on_open
```

### What the reader sees

1. The page opens with its title, parameters and filters, and *This report runs when you ask for it*, with a **Run** button. None of the report's
   statements is sent, not even the one that reads the names of the columns, and none of its choices', with one exception: the label of a value that a link or a default
   has chosen may be looked up, by its key and with the reader's values. A filter's values are typed, or searched if it has `choices` with a `sql`: today's list of 500 would run the report.
2. After *Run*: the seconds that pass and **Cancel**, then the report.
3. A request is for the parameters, the period and the filters as they are. Grouping, chart, sort and pages then run without asking again: the reader has accepted the wait,
   and can cancel.
4. **When a parameter, the period or a filter changes**, the figures go and the *Run* button is back. Old figures under new filters would be read as the new ones.
   What *ends now* ends when *Run* was pressed: the clock of the page is held until the next one, as each minute would else be another query.
5. A result already there for exactly these choices is shown at once, with *as of* its time. `st.cache_data` cannot be asked whether it holds a result without making it, so the
   board keeps what was run on request with the [results kept under a version](fresh-data.md), whose store can be: by statement and values, the reader's among them, for the time
   `cache` says. Of a report with a `version`, the version is part of the name.
   **Once it is gone**, with its time or for want of room, the button is back: only *Run* sends again a query that the request already had. A statement it had not, another
   grouping, runs by itself.
   **New data** takes nothing off the page and runs nothing: what was shown stays, *as of* its time, with *newer data is there* and a *Run* button. The store therefore does
   not drop an old version's results of such a report at once: they go with their time, or when the room is needed.
   A list with its own `sql` can be searched before *Run*: it is a query of its own, of 20 rows, stopped after 5 s.
6. A link opens the report with its choices and does not run it: a link must not be able to start a slow query. *Auto-refresh* is not offered.
7. The request is the session's. It is in no address, no saved view, no frame's address and not among what the editors keep over a reload. After a lost connection, the
   button is back.
8. *Download* of every row is not there before *Run*.

### Cancelling

Tried on PostgreSQL, with the page's own script waiting for the query:

- A click is answered while a query runs: Streamlit starts a new run of the page beside the old one. Not so for a click inside a fragment, which waits (decision 9).
- **The old query goes on.** After four clicks on a button that ran a 6 s query, four were active in the database, and still four with the tab closed.
  This is so today for every slow report.
- *Cancel*, which calls the driver's `cancel()`: the page is back in 215 to 333 ms, and the query is gone from the server.
- Another click with the same choices, while it runs, does not ask twice: Streamlit's cache makes the second wait for the first.

So, for *Cancel*, no thread and no polling: a spinner that counts, a button, and a register of who waits for what (`running.py`):

- **A slot** is one place on one reader's page that shows one result at a time: a session and a search box, a session and a dashboard's cell, a session and its report. A new
  request in a slot leaves the one before, and no other.
- **A result has those who wait for it**, counted before the call that the cache shares. Its statement is stopped when the last one leaves: one reader's cancel never takes a
  result from another. Who arrives while it is being stopped has it run again, and never sees *cancelled*. The rows of a joined report, which several
  results wait for, are counted the same way.
- **A result prepared ahead**, a command's or an alert's, is in no slot: nobody's click stops it. It counts as one who waits: a
  reader's query that it waits for goes on when that reader leaves.
- **A cancel never reaches the next user of a connection.** The statement leaves the register, under the lock that a cancel takes, before its connection is given back. A
  connection that was sent a cancel is closed, never pooled, even if the statement ended first: PostgreSQL acts on a cancel a little after it is sent.
- **A cancel is sent again** until the statement ends, six times in about 23 s: DuckDB forgets one that comes just before the statement begins, which then went on
  (2 runs of a test in 8).
- **A page that is rerun, and a closed tab** (patch 1b), say nothing to the thread that waits. But Streamlit asks the run of a page to stop in both cases, and the board reads that,
  twenty times a second while a query runs: one thread for all of them, which ends after a minute with nothing to watch. It costs 3 µs a result, cached or not. It is a private name of Streamlit, which a test reads on
  each version; a version without it would leave the queries to go on, as before.
- **Each datasource sends its own stops**, two at a time, and one waits per statement at most. So a database that does not answer holds its own, and no other's: with several such
  databases, two threads each, and that is the only limit.
- **Two seconds, not at once.** The new run often asks for the same rows: it then waits for the query of the old one. Tried in Chromium on PostgreSQL: another grouping leaves one query after 2.0 s, a closed tab
  none after 2.1 s; of two readers on a dashboard, one leaves and the other's query goes on.
- **What goes on all the same**: the query of a file being downloaded, and a detail's page when the next one is asked for, which waits for it.

DuckDB and SQLite have `interrupt`, which the time limit uses already; PostgreSQL has its driver's `cancel`. The others need each driver's own way, some a second
connection: until it is written and tried, the page says *The page stops waiting; the database may go on*, and the `timeout` remains. So does a request to an API: its source is
not followed by the next one, but it ends by itself. Behind PgBouncer, a cancel goes through it: not tried.

### Elsewhere

| Where | What happens |
|---|---|
| A dashboard | The cell keeps its size, its title and its own *Run*. Above, *Run the 3 charts on request* when there are several. The other charts do not wait for it, and the page counts as drawn without it. They run apart from the four workers of the others. A filter that changes brings the button back. Nothing but *Run* runs the same chart again, not a click elsewhere, nor an auto-refresh if dashboards have one. Its variables leave out today's list of values for such a report, unless its `choices` have a `sql` |
| `yamlboard export`, `check`, `test`; an alert of a file | Run as today: the command, or its schedule, is the request |
| An alert that a reader sets | Refused, with the reason: it would run a slow query as often as the schedule says, and its author has not chosen that |
| A report that is also prepared ahead (`prepare`) | `validate` warns: it is asked for and run anyway |
| A dashboard sent by email | Runs it: there is no button in an email |
| A dashboard's HTML page, from the board | A chart that was not run is there by its title, with *not run* |
| A frame in another application | The same button |
| yamlboard lite | The button, without *Cancel*: one thread does everything |
| Run log and metrics | The statements as today, and a cancelled one is `cancelled`, not an error |
| Audit trail | Nothing when the page opens, as nothing was read. `read` `ok` when rows are shown; `read` `failed` with a new reason, `cancelled` |
| Results prepared ahead (1.18) | Not for a report on request: that would run it at each change of the data. `validate` says that the two contradict each other |

## How it will be tested

- **SQL**: each dialect's search, as text; on DuckDB and SQLite, and on the database servers of CI: `%`, `_`, `\`, quotes, upper case, accents, an empty result, NULL.
- **Rights**: two readers, one box: other choices, other cache. A reader value missing from the choices: refused. A value that is not allowed and one that
  does not exist: the same words.
- **Pages** (AppTest): nothing is sent to the database before *Run*; a change brings the button back; a link does not run; a cell does not hold up the others.
- **In Chromium**, as AppTest neither types nor waits: the search with the keyboard alone, answers slower than the typing, *Cancel*, on the oldest Streamlit and the newest. A screen reader is a
  check by hand: whether it says that the list has changed is not known.
- **Speed**: the 2 million rows above, as a script in the repository. On PostgreSQL, the same search twenty times on one connection, for decision 12.
- **Cancelling**: a cancel sent as the statement ends, hundreds of times, with other readers on the same pool, who never fail; one who arrives as it is cancelled has the rows.
- **Without the new keys**: the reports frozen for compatibility give the same SQL.

## Order of work

| Patch | Holds | Size |
|---|---|---|
| 1 | Cancelling: the register, PostgreSQL, DuckDB and SQLite, `cancelled` in the log, the metrics and the audit trail. No page uses it | S |
| 1b | The queries that any report leaves behind are cancelled: another choice, a closed tab | S |
| 1c | No prepared statement on PostgreSQL: a guard, as nothing was prepared (decision 12) | XS |
| 2 | `run: on_request` on a report's page. A dashboard's cell and its HTML page say *not run* | S |
| 3 | The cell's own *Run*, in frames too | S |
| 4 | `choices` in the schema, its checks, its SQL for each database, `validate`, `check`, `changes`. No page | M |
| 5 | The search box for a filter | M |
| 6 | The same for a parameter, `multiple` | M |
| 7 | Dashboard variables that search. 1.18 does not wait for it | M |

Each is reviewed alone, and 1 to 3 do not need the rest. The guide, with the index of each database that was tried, grows with 5 and 6.

## Rejected

- **Loading the whole list in the browser**: 2 million rows, and every one of them sent to each reader.
- **A component of our own**: see above. To open again only if readers ask for a list that drops from the box.
- **A search index kept by yamlboard**: a copy of the data to refresh, with its own rights.
- **A thread for the query and a page that asks every second**: tried, and it works, but *Cancel* took 1.3 s to show and nothing was gained.
- **`run: on_request` as a reader's setting**: who knows what a query costs is its author.
- **Running at once when the last run was quick**: the same report would behave in two ways.
- **Keeping old figures, greyed, after a change**: a screenshot of them carries the wrong filters.

## Decided

| Question | Answer |
|---|---|
| The pause before a search | 100 ms where the board can cancel, for the 200 asked for in all; 250 elsewhere. It was 150 until it was measured on the board |
| Are values outside the list refused, if the author asks (`strict`)? | No, not now: it would look like an access rule, which the report's SQL is |
| May an author say that a list is open to all, though the report has row rights? | No, not now: refuse, and see who asks |
| Does a change of grouping or page need another *Run*? | No |
| Is a cached result shown on opening? | Yes, with its time, from a store that can be asked without running |
| The author's own matching in the choices' SQL (`:search`), for a full-text index | Later: each has operators of its own, so `%` or `"` would not be ordinary characters |
| Cancelling the abandoned queries of every report, not only these | Yes, in patch 1b, as it changes all pages |
