---
title: "Keep what each person builds: PostgreSQL storage"
description: "yamlboard run --store: the PostgreSQL tables yamlboard makes, their upgrades, what personal data they hold, how long, and how to delete it."
---

# Storage

With a PostgreSQL database, the board keeps how each person left each report and the dashboards they build, the same on
any machine and for every replica. Without one, nothing changes: a report reopens as the browser remembers it, and
dashboards are files.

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

## Personal and shared dashboards

*New dashboard* then *Save*, on the [Dashboards](../concepts/dashboards.md) page, keeps the dashboard for its author: only
they see it. The files of `dashboards/` are still listed for everyone; *Edit* on one makes a personal copy, and
the file does not change.

`profiles`, in `access.yml`, says who may do more. Without it, everyone is a reader.

```yaml
profiles:
  admin: {emails: [ana@example.com]}
  editor: {groups: [9a1c2f4e-0000-0000-0000-000000000000]}
```

| May | Reader | Editor | Admin |
|---|---|---|---|
| Build personal dashboards, change and delete them | Yes | Yes | Yes |
| Share their own with everyone who may open the board, and stop | No | Yes | Yes |
| Change, stop sharing or delete a shared dashboard of someone else | No, only a copy | No, only a copy | Yes |

- **A profile shows no report and no row more.** Each person sees, on a shared dashboard, the charts of the reports their
  [rights](../concepts/sign-in.md) allow; one with none of them is not in their list. An admin does not see personal ones.
- **The values picked in a shared dashboard's filters and colours show to everyone who opens it**, with its title and texts. Its owner's
  email shows too, or their name when the sign-in vouches for no email.
- **Two people changing one dashboard**: the second *Save* writes nothing, and offers to save a copy or to open the latest.
- An admin who changes a dashboard with charts they may not see is told how many, and saving keeps them.
- With `yamlboard run --edit` as well, *New dashboard* writes a file, as without storage.
- To send a dashboard by email, or its link to Slack or Teams, once or on a schedule: [Send dashboards](send-dashboards.md).
- Sharing, stopping and deleting are in the [run log](run-log.md) file, with who did it. The
  [audit trail](audit-trail.md), when it is on, records these and each save.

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

    Run the two `grant` lines again after each `store upgrade` that makes tables: they give rights on the tables that exist then.
    Without it, the new features fail and so does *Delete my data*, and the storage pauses, for the old tables too. It says which
    right is missing.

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
| On a board that [writes to people](send-dashboards.md) (`people` or `dashboards` in `channels.yml`) only: the email, domain, tenant, groups and roles of their last sign-in, and its date | `yamlboard_people` |
| What they send: which dashboard, to which addresses and channels, when | `yamlboard_mailings` |
| The [alerts they set](reader-alerts.md), with the values they filter on, what they were last told, and why one is not checked | `yamlboard_alerts` |
| Their dashboards and the charts they set aside, with the same kind of values, and who last changed a dashboard | `yamlboard_dashboards`, `yamlboard_worklist` |

Never stored: a report's SQL or its results, a password or a token, a person's rights or
[row-level security](../concepts/row-level-security.md) values; nor their groups, unless the board writes to people.

- **On a board that writes to people, or posts dashboards to Slack or Teams for them**, the groups and roles are those of the last sign-in: each one replaces them, and they stay as long as the
  person does, though nothing is computed with them after 30 days (or `sign_in_days`). *Delete my data* and `yamlboard store
  forget` remove them with the rest.
- **How long**: someone who has not opened the board, or changed anything on it, for 365 days is deleted, with
  everything above. Dashboards they shared stay, without an owner. `--store-keep DAYS` (or `YAMLBOARD_STORE_KEEP`) changes the time. One replica does it,
  once a day; `yamlboard store purge` does it now, and takes the same option.
- **After a long stop**: when nobody opened the board for longer than this time, the days count again from the first
  visit. Nobody is deleted before they had as long to come back, by `yamlboard store purge` either, which says so. This happens once in twice that time at most: on a board opened less
  often than that, people are deleted all the same.
- **By the person**: *Delete my data and sign out*, beside *Sign out*, with the dashboards they shared if they ask.
- **On request**: `yamlboard store forget --email ADDRESS` lists who was last seen with this address, and deletes them
  with `--yes`. `--shared-too` deletes the dashboards they shared as well.
- Not covered: your database's backups, and the [run log](run-log.md), which names who ran what.

## Not tried

A connection pooler such as PgBouncer (the storage prepares no statement, so that one can sit between), a managed
PostgreSQL service, a database across a network, versions other than PostgreSQL 16 and 17, Windows.
