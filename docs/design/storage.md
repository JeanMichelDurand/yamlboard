# Storage: what each person keeps, and dashboards people build

Status: accepted, 2026-12-29, for yamlboard 1.10. It follows the rules of [modes](modes.md). It is built with the
recommended answer to the [four points at the end](#for-the-owner-to-decide), which the owner may still change: each
is one constant of `store.py`, except the fourth. "Measured" means a throwaway prototype
run on 2026-12-29 in one Linux container (PostgreSQL 16.16, headless Chromium), not a production server.

## Decisions

1. **`yamlboard run DIR --store URL` turns storage on.** PostgreSQL only, through the `postgres` extra. `URL` takes
   `${VAR}`; `YAMLBOARD_STORE` does the same, and keeps a password out of the process list. No folder, no store: a
   board that imports folders refuses `--store`.
2. **Storage needs sign-in.** Without `access.yml` nobody can be told apart: the board says so, and works as light.
3. **What is stored is what a file holds today**: a saved view, a dashboard's JSON. The same code checks it when it
   opens (`settings.restore`, `dashboards.load`, `dashboards.plan`), against the reports this reader may see.
4. **A person's report state saves itself; a dashboard is saved by a button**, since others may be reading it.
5. **Profiles are in `access.yml`, not in the database.** Whoever can write to the store gains no right.
6. **Our own numbered migrations, no Alembic**: a handful of tables, and one dependency less for a security review.
7. **One editor for light and full**: an in-page component, no library. In light, *Save* downloads the file, as today.

## Tables

All in the connection's default schema: each transaction sets `search_path` to it alone. One store serves one board: give a second board its own database or schema.

| Table | Columns | Notes |
|---|---|---|
| `yamlboard_schema` | `version`, `compatible_from`, `applied_at`, `purged_at`, `used_at`, `back_at` | One row. `purged_at`: one replica purges a day. The last two: see Retention |
| `yamlboard_people` | `id`, `issuer`, `subject`, `email`, `name`, `last_report`, `advanced`, `last_seen` | Unique on (`issuer`, `subject`) |
| `yamlboard_report_states` | `person_id`, `report_id`, `state`, `updated_at` | One row per person and report; goes with the person |
| `yamlboard_dashboards` | `id` (UUID), `owner_id`, `name`, `reports`, `doc`, `shared`, `version`, `updated_by`, `updated_at` | `reports`: the ids in `doc`, so listing reads no document. `owner_id` empties when the owner is deleted |
| `yamlboard_worklist` | `id` (UUID), `person_id`, `report_id`, `title`, `cell`, `added_at` | Goes with the person |

- Documents are `json`, not `jsonb`: a dashboard comes out as it was saved, keys in order, so an export to Git gives a
  clean diff. `jsonb` also refuses a text holding a NUL (`\u0000`); `json` took it (measured).
- Limits, checked before writing: 256 KB a document, 200 dashboards, 100 worklist items and 1,000 report states a person (the oldest
  goes), 300 characters an id. They stop a
  runaway, not a use: the states of the example reports' opening views take 331 to 459 bytes.

## Migrations

- Each step is an `up` and a `down` in `store_schema.py`. An upgrade runs in **one transaction that takes a
  PostgreSQL advisory lock first**: a failure leaves nothing half done, and replicas starting together wait for one
  another. Measured, 10 rounds of 8 connections migrating an empty database at once: with the lock, applied once each
  round and no error; without it, 7 of the 8 failed each round.
- The board upgrades the store when it first connects. Where its database user may not create tables, an operator runs
  `yamlboard store upgrade` with another user, and the board only checks the version.
- **Rolling upgrade**: old replicas keep running on the new tables. A step adds; what an old version still uses is
  removed one release later. `compatible_from` is the oldest schema version whose code can use these tables: a board
  older than that treats the store as down, and says why.
- A replica that waited for the lock looks in `pg_class` for the tables, not with `to_regclass`: on a connection that
  had looked before, that one still said there were none, and the migration failed (seen with 8 replicas).
- `yamlboard store downgrade --to N`, run with the newer version before the older one is installed and with the board
  stopped, prints what it will delete and needs `--yes`. `yamlboard store status` shows both versions.

## The store interface

`store.py` is pure (no Streamlit, no SQLAlchemy). Pages never ask which mode they are in, only what the store can do.

```python
class Store(Protocol):
    keeps_reports: bool; keeps_dashboards: bool; has_worklist: bool     # what the page may offer
    def visit(self, who: Person) -> None: ...                           # once a session
    def preferences(self, who: Person) -> Preferences: ...              # and keep_preferences: last report, advanced
    def report_state(self, who: Person, report: str) -> str | None: ...
    def keep_report_state(self, who: Person, report: str, state: str | None) -> None: ...      # None: forget it
    def dashboards(self, who: Person) -> list[Entry]: ...  # theirs and the shared ones: names and report ids
    def dashboard(self, who: Person, id: str) -> Stored: ...                          # its document and version
    def save_dashboard(self, who: Person, doc: str, id: str | None = None, seen: int | None = None,
                       placed: Sequence[str] = ()) -> Stored: ...
    def share(self, who: Person, id: str, shared: bool, seen: int) -> Stored: ...
    def delete_dashboard(self, who: Person, id: str, seen: int) -> None: ...
    def worklist(self, who: Person) -> list[Item]: ...     # and add_item, remove_item
    def forget(self, who: Person, shared_too: bool = False) -> None: ...
# Raises: StoreDown, Conflict, Missing, Refused
```

| Mode | Store | Report state | Dashboards | Worklist |
|---|---|---|---|---|
| Lite | `NoStore` | None | None | No button |
| Light | `SessionStore` | The browser, as today (`local_settings`) | Files; *Save* downloads | For the session |
| Full | `PostgresStore` | The store | Files, and the store's | The store |

- **`Person` carries the profile, and the store checks it again** in each write (`store.may(who, action, entry)`,
  pure; `owner_id` is in the SQL too). A hidden button is not a control.
- The browser answers after a round trip, a store at once. `report_state.py` hides that from the page: `open`, `keep`
  and `forget`, in front of either.
- The store has its own small connection pool. It does not use `engine.run`, which rolls back its transaction and
  writes its values to the run log. The run log gets who shared or deleted which dashboard, never a document.
- Nothing here touches how a report's data is fetched, so the sources and API datasources of 1.9 change nothing: a
  view is a report id and settings, whatever the report reads.

## Identity and profiles

- A person is the ID token's **issuer and subject** (`iss`, `sub`), never their email: an address can pass to someone
  else, who would open the first person's dashboards. The trusted email (`Access.reader`) is kept to show who shared a
  dashboard and to find a person to delete. A token without both gets no storage.
- Changing the sign-in provider, or its client id with Microsoft Entra ID, changes the subject: people start afresh.
- `board.person()` is the only place that makes a `Person`, from what `gate` accepted. A signed token from a host
  application, or the identity Databricks passes on, plugs in there.
- **No sign-in**: the store is not opened, not even for shared dashboards. Deleting `access.yml` must not publish them.

```yaml
profiles:                     # access.yml; matched as `rights` are. Anyone else is a reader.
  admin: {emails: [ana@example.com]}
  editor: {groups: [8a1c…]}
```

| May | Reader | Editor | Admin |
|---|---|---|---|
| Open reports and shared dashboards, within their rights | Yes | Yes | Yes |
| Keep their report states | Yes | Yes | Yes |
| Build personal dashboards, use the worklist | [Decision 2](#for-the-owner-to-decide) | Yes | Yes |
| Share their own with everyone, and stop | No | [Decision 1](#for-the-owner-to-decide) | Yes |
| Change or delete another person's shared dashboard | No, only save a copy | No, only save a copy | Yes |

An admin gets no report or row by being one, and never sees someone's personal dashboards. No `profiles` in the file:
everyone is a reader. A change to `access.yml` counts within a minute, as today (`_access` is cached for 60 s).

## A report reopens as it was left

- Order: the link, then what the session holds, then the store, then the YAML. A setting the report no longer allows
  is skipped, as for a file.
- **Only a change by the reader writes.** The state is compared with the one the report was first drawn with; opening
  a report, or a link, writes nothing. So a field removed by mistake and put back the next day costs nobody their
  view, unless they changed it in between.
- Written on the run after the change, if different. Measured on the same machine as the database: 0.25 ms to read or
  to write a 1.6 KB state (median). Over a network, add its round trips.
- Not kept, as in a saved view file: custom dates, and parameters other than a period. They are about the day.
- A browser's own stored state is neither copied into the store nor read any more: it belongs to a browser, which two
  people may share.

## A shared dashboard gives no right

- **Each reader's own session computes it**: their reports (`workspace`), their values (`reader_values`), and the same
  query builder. The store holds no result, so there is nothing to show someone by mistake.
- A chart of a report the reader may not see is dropped, title included; so are the dashboard's filters and colours on
  a field none of the remaining charts has. A dashboard with no chart left is not listed.
- A chart whose report is gone or does not load is dropped the same way, as nothing says any more who may see it. Only
  the dashboard's owner and admins see the chart, with the report's id.
- **Saving keeps what the editor cannot see.** Today's page saves only the cells it shows, which would delete the
  others' charts. The page says "2 charts you may not see are kept", and the save puts them back in their place. A copy
  leaves them out.
- **A filter's values are text the sharer wrote**, such as a customer's name, and everyone who sees the chart reads
  them. Where a chart's report shows each reader their own rows, sharing lists these values and asks to confirm.
- Names, titles and descriptions now come from colleagues, not from the reviewed folder: they are shown as plain text.
  As Markdown, one could load an image from another site and tell it who reads the page.
- A stored document never points at a file: its views are written in (`load(base=None)`), and a copy of a file
  dashboard gets its view files' content.
- The address holds the name the list shows, with the dashboard's id when two have the same name. So renaming a dashboard
  changes its address. Neither gives a right.
- **Any dashboard can be downloaded as a file** and reviewed in Git, as today. Files stay read-only on the board.

## Two tabs, two people

| What | Rule |
|---|---|
| Report state | The last change wins, per report. A tab where nobody changed anything writes nothing, so an idle one never undoes the other |
| Dashboard | Each save names the version it started from; if it is no longer the current one, nothing is written. The page keeps the edit and offers *Save as a copy* or *Open the latest*. Measured, 8 saves of one version at once: one written, seven refused |
| Worklist | Items are added and removed one by one: nothing to conflict. Those placed on a dashboard leave the worklist in the transaction that saves it |

## When the store is down

- The board starts and opens every report and file dashboard. One line says that views and personal dashboards are not
  available. Only a mistake in the command stops the start: not a PostgreSQL URL, an unset variable, no driver.
- Connecting takes 3 s at most, a statement 2 s, counted by the server, and a transaction 4 s, counted by the board: a
  server frozen in the middle of a session counts nothing (5.0 s for the first request, measured). Signing in and
  rolling back have limits too. After a failure the process does not try again for 30 s: a server that
  accepts and never answers cost 3.0 s per attempt (measured), which each click would otherwise pay.
- A statement that took too long, or a deadlock, is about one operation: it fails alone, with no pause. A deadlock is
  tried once more.
- **A state that was not read is not written**: the defaults shown meanwhile never replace what the store holds.
- An edited dashboard stays in the session and can be downloaded; *Save* works again when the store does.

## Retention and deletion

- A person who has not opened the board for the [chosen time](#for-the-owner-to-decide) is deleted, with their states,
  worklist and personal dashboards. Shared dashboards stay, without an owner, for admins. `--store-keep DAYS` changes
  the time.
- The purge runs once a day at most, from whichever replica gets its lock, or with `yamlboard store purge`.
  Its batches of 500 people shrink after a timeout; someone who cannot be deleted even alone waits for the next one.
- `last_seen` moves with a visit, and with a write once a day. A person is deleted when both it and `back_at` are older
  than the time to keep. `back_at` is the day of the first visit after a stop longer than that (`used_at` is the last
  time a process saw a visit): a board switched off for a year must not delete everyone when it returns.
- *Delete my data*, in the account menu, does it now, and asks whether to delete the shared dashboards too.
  `yamlboard store forget --email ADDRESS --yes` does it for someone who left. Database backups follow their own rules.

## Never stored

A report's SQL or YAML; a result; a credential or token; a reader's rights, profile, groups or row-level security
values; the pages they open, except the last report and the date of their last visit.

What is stored **is** personal data all the same: issuer, subject, email, name, that date, and the filter values and
coloured values the person chose, which come from the data. The how-to page must say so.

## The editor

One Streamlit component (custom components v2, inline JavaScript, no library, as `sort_table.py`): the reports and the
worklist on the left, the grid on the right. The grid keeps the file format: an order, a width in columns, a height. No
free placement, so every dashboard still opens in light. Cards show a title and a kind of chart; the real charts are
drawn below by the page. A component cannot hold Streamlit's own elements.

A 68-line prototype app was driven in Chromium on Streamlit 1.64.0 and 1.61.0, our oldest: dragging a report into
the grid, reordering, resizing by the edge, Escape to cancel, arrow keys with the focus kept, and touch all worked, with
no script error. What it settles:

- **Pointer events, not HTML5 drag and drop**: the same code serves mouse and touch.
- **Everything has a keyboard way**: arrows move, Shift and arrows resize, Enter adds. Some people cannot drag.
- **The browser holds the layout while it is edited**, and sends a numbered copy after each change. The page's answer
  is ignored when older than the last one sent, so quick edits on a slow page (1 s a run) were not undone.
- A rerun during a drag (auto-refresh: 8 in one drag) did not lose it, because the drag lives outside the redraw.
- A change reached Python and came back in about 70 ms, with 12 cells as with 50; no chart was drawn in that page.
  So only the editor reruns on a move (a fragment), and the charts follow when the reader asks for the preview.

Not tried: Firefox, Safari, a screen reader, a real phone. Text goes in with `textContent`, never as HTML.

**Send to dashboard**, on a report's title line, adds the view on screen to the worklist: the report, a title, the
settings a saved view holds, and custom dates as the chart's own period. It names the parameters it cannot keep.

## Tests

- One set of contract tests runs on `PostgresStore` (`db("postgres")`, the server CI already has) and on `MemoryStore`,
  a test double the pages are tested with, so the double cannot drift.
- Migrations: 8 at once from nothing; up, down and up again; each version's tables with rows in them; a step that fails.
- Rights: two readers on one shared dashboard, a hidden report, row-level security, an editor saving over a chart they
  cannot see, each refused action called on the store directly.
- Down: at the start, in the middle of a session, silent; then back, with the stored state unchanged.
- The editor: its layout rules are pure Python. Dragging needs a browser: a `browser` CI job with Playwright, the first
  in this repository, as AppTest runs no JavaScript.
- Two board processes on one store: a state saved on one opens on the other.

## Work packages

A comes first and is small. B to F then run in parallel, each on its own files, against `MemoryStore`. G joins them.

| | Package | Owns (tests and docs page included) | Size |
|---|---|---|---|
| A | Contract: `Store`, `Person`, `may`, `NoStore`, `SessionStore`, `MemoryStore`, the contract tests, `edit`'s signature | `store.py`, `tests/store_contract.py`, `tests/test_store.py` | S |
| B | PostgreSQL: tables, migrations, timeouts, purge, `--store`, `yamlboard store …` | `store_pg.py`, `store_schema.py`, `store_cmd.py`, `cli.py`, `lite/build.py`, `docs/how-to/storage.md` | L |
| C | Identity and profiles: `profiles` in `access.yml`, `board.person()`, `board.store()`, *Delete my data* | `access.py`, `board.py`, `reference.py`, `docs/concepts/sign-in.md` | M |
| D | Report state, and the *Send to dashboard* button | `report_state.py`, `local_settings.py`, `board_pages/report.py`, `report_view.py` | M |
| E | Stored dashboards: list, save, share, copy, conflict; empty dashboards; cells kept or dropped; plain text | `dashboards.py`, `board_pages/dashboard.py`, `docs/concepts/dashboards.md` | L |
| F | The editor component and its browser tests | `dashboard_editor.py`, `.github/workflows/ci.yml`, `pyproject.toml`, `uv.lock` | L |
| G | Joining: the editor and worklist in the dashboards page, two processes on one store, changelog, `AGENTS.md`, `modes.md` | Everything, once B to F are merged | M |

- D starts from `main` with 1.9 merged: 1.9 changes `report_view.py`. C and E meet the same branches in `board.py` and
  `board_pages/dashboard.py`. B adds no dependency, so only F touches `pyproject.toml`.
- E and F agree on one function, fixed in A: `dashboard_editor.edit(layout, reports, worklist, key) -> Layout | None`.
- If the version must be cut, B, C and D alone give "each report reopens as its reader left it, on any machine".

## For the owner to decide

| | Question | Recommendation | Consequence |
|---|---|---|---|
| 1 | Who may share a dashboard with everyone? | Editors and admins | Good dashboards spread without waiting for an admin; the list needs tidying now and then. Admins only: a short list, and a bottleneck |
| 2 | May a reader build personal dashboards? | Yes | Everybody arranges their own, and an editor is only someone who shares. No: "reader" means reading only, and most people get only the report states |
| 3 | How long is an absent person's data kept? | 12 months without a visit | Longer than any leave or yearly report, but a leaver's data is not kept for ever. Shorter: less personal data, and people back from a long leave start afresh |
| 4 | Shared with whom, in 1.10? | Everyone who may open the board | Simple to explain, and rights already hide what each may not see. Sharing with chosen people or groups means a screen to pick them and a list of who has access: about one more L, better after first use |
