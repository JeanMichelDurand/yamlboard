---
title: "Keep what each person builds: PostgreSQL storage"
description: "yamlboard run --store: the PostgreSQL tables yamlboard makes, their upgrades, what personal data they hold, how long, and how to delete it."
---

# Storage

With a PostgreSQL database, the board keeps how each person left each report, the same on any machine and for every
replica. Without one, nothing changes: a report reopens as the browser remembers it.

!!! note "Dashboards are not in it yet"
    The tables for personal and shared dashboards are made, but the board of this version does not use them:
    dashboards are still files.

## Turn it on

```bash
pip install "yamlboard[postgres]"
export YAMLBOARD_STORE='postgresql+psycopg://board:${STORE_PASSWORD}@db:5432/yamlboard'
yamlboard run reports
```

`--store URL` does the same as the variable. `${STORE_PASSWORD}` is read from the environment, so that no password shows
in the list of processes. In a password, write `@` as `%40`, `/` as `%2F`, and `%` as `%25`.

It needs:

- **a folder of reports**: a board that [imports folders](../concepts/board.md) refuses `--store`;
- **[sign-in](../concepts/sign-in.md)**: without `access.yml` nobody can be told apart. The board says so, and does not
  open the storage;
- **a database or a schema of its own for each board**: the tables, all named `yamlboard_…`, go in the connection's
  default schema (the first of its `search_path` that exists). Tables further on that path are another board's, and are
  never read or changed.

## What a person finds again

- **Each report as they left it**: views, chart, grouping, measures, colours, filters, period and sort. A toast says
  so, and *Report's own view* goes back to the report as its file sets it.
- **The last report they opened**, and the advanced mode.

What wins, in order: the page address (a link opens what its sender saw), a chart opened from a dashboard or a saved
view, what the person had left, the report's file. A setting that the report no longer offers is left out.

- Only a change writes: opening a report or a link does not. In two tabs, the last change wins.
- Custom dates are not kept, as in a saved view: they are about the day. Nor are parameters other than a period.
- What a browser had kept before you turned the storage on is not copied: two people may share a browser.
- When the storage does not answer, the report opens as its file sets it, and a line says that changes are not kept. A
  view that could not be read is never written over.

## Upgrades

The board makes the tables when it starts, and upgrades them when a new version needs it. Replicas that start together
wait for one another, and the upgrade is done once. A failed upgrade changes nothing.

```bash
yamlboard store status                    # the tables' version, this yamlboard's, how many people and dashboards
yamlboard store upgrade
yamlboard store downgrade --to N          # says what it would delete; --yes does it
```

- **To keep the board's database user from making tables**, run `yamlboard store upgrade` with a user who may, before
  each new version, then give the board's user its rights:

    ```sql
    grant usage on schema public to board;
    grant select, insert, update, delete on all tables in schema public to board;
    ```

    The storage says so when a right is missing.

- **Going back to an older yamlboard**: stop the board, run `yamlboard store downgrade --to N` with the newer version,
  then install the older one. `--to 0` deletes every table.

- `yamlboard store` exits with 0 when done, 1 when the database does not answer or refuses, 2 for a mistake in the
  command, or when `--yes` is missing.

## When the database is down

The board starts and runs without its storage, with a warning that says why. Only a mistake in the command
stops it: an address that is not PostgreSQL's, a variable that is not set, a missing driver.

It waits 3 s at most for a connection (for each address the host name has) and 2 s for a statement, then does not try
again for 30 s. With the server frozen in the middle of a session, the first request took 5.0 s and the next ones no
time (PostgreSQL 17 on the same machine, 2026-12-29).

One operation that takes too long is given up without this pause: the others go on. One that meets a deadlock is done
once more.

## Limits

A person keeps 200 dashboards, 100 charts set aside and the settings of 1,000 reports; past 1,000, the settings changed
longest ago go. A document is 256 KB at most, and the id of a report or of a person 300 characters.

## Personal data

The tables hold personal data. Say so in your records, and to the people who use the board.

| What | Where |
|---|---|
| Who: the sign-in provider's address, the person's id there, email and name | `yamlboard_people` |
| When they last opened the board, and the last report they opened | `yamlboard_people` |
| The settings of each report they changed, **with the values they filtered on or coloured, which come from your data**: a customer's name, for example | `yamlboard_report_states` |
| Their dashboards and the charts they set aside, with the same kind of values, and who last changed a dashboard | `yamlboard_dashboards`, `yamlboard_worklist` |

Never stored: a report's SQL or its results, a password or a token, a person's rights, groups or
[row-level security](../concepts/row-level-security.md) values.

- **How long**: someone who has not opened the board, or changed anything on it, for 365 days is deleted, with
  everything above. Dashboards they shared stay, without an owner. `--store-keep DAYS` (or `YAMLBOARD_STORE_KEEP`) changes the time. One replica does it,
  once a day; `yamlboard store purge` does it now, and takes the same option.
- **After a long stop**: when nobody opened the board for longer than this time, the days count again from the first
  visit. Nobody is deleted before they had as long to come back, by `yamlboard store purge` either, which says so. This happens once in twice that time at most: on a board opened less
  often than that, people are deleted all the same.
- **On request**: `yamlboard store forget --email ADDRESS` lists who was last seen with this address, and deletes them
  with `--yes`. `--shared-too` deletes the dashboards they shared as well.
- Not covered: your database's backups, and the [run log](run-log.md), which names who ran what.

## Not tried

A connection pooler such as PgBouncer (the storage prepares no statement, so that one can sit between), a managed
PostgreSQL service, a database across a network, versions other than PostgreSQL 16 and 17, Windows.
