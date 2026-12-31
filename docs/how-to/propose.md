---
title: "Propose a change from the board"
description: "People change a yamlboard report or dashboard on its page, and the board opens a pull request on GitHub or a merge request on GitLab: yamlboard run --propose."
---

# Propose a change from the board

```bash
export YAMLBOARD_PROPOSE_TOKEN=...
yamlboard run reports --propose https://github.com/acme/bi --propose-folder reports
```

*Propose a change*, beside the title of a report or of a dashboard, opens the same editor as [*Edit*](edit-reports.md), without what writes files: *Open on this chart* and *Datasources*. The person makes the change,
says why in a sentence and presses *Propose*. The board opens a pull request on GitHub, or a merge request on GitLab, and shows its link. Your
team reviews it there, as any change. The person needs no Git, and no account on the service.

The board never merges, and never writes to the main branch.

On a board with `access.yml`, this is for the people whose profile is `editor` or `admin`. **If you gave these profiles for
[dashboards](storage.md), they now also let people read the whole file of the reports they may open**, its SQL included, and propose changes to
it. Without `--propose`, nothing changes for them.

## Before you start

**CI runs before the review.** If your CI runs [`yamlboard check`](ci.md), it runs the proposed SQL as soon as the request is open, with the
database account of your CI. That account must read staging data only, or the job must
[wait for an approval](ci.md#check-on-a-staging-database).

**Run `yamlboard check` there.** A report must be [one query](ci.md): with several statements, the board would run them all, and what they write stays. The
dialog refuses a query that is surely not one, and the request says so first when it cannot tell: on a board
with `access.yml`, always for a changed query with a shared snippet or source. An API's `request` (Flux, Cypher, AQL) is not looked at. `check` also finds what only the database
can say. On a board with `access.yml`, nothing has run the query before it.

**Protect the main branch.** Ask for a review, and make no exception for the board's account. No token can be limited to some branches: on a
branch without protection, whoever takes the token can write to it. The board warns you when it starts, and on each request, when it does not
know the branch to be protected.

## The board's account

One account proposes for everyone.

| | GitHub | GitLab |
|---|---|---|
| Account | A user made for the board, with a fine-grained personal access token | A project access token |
| On | This repository only | This project only |
| Rights | *Contents*: read and write. *Pull requests*: read and write | Role *Developer*, scope `api` |
| Do not give | *Workflows*, *Administration* | *Maintainer* |

On GitLab.com, project access tokens need a Premium or Ultimate plan. Without one, make a user for the board, with the Developer role on this
project only, and give the board that user's personal access token.

Put the token in the variable `YAMLBOARD_PROPOSE_TOKEN`: not on the command line, not in a file of the reports folder. Note when it expires: people are
then told that the board's account is refused.

## Options

| Option | What it is |
|---|---|
| `--propose URL` | The address of the repository's page |
| `--propose-branch BRANCH` | The branch to ask to change (default: the repository's own) |
| `--propose-folder FOLDER` | Where the reports are in the repository (default: its top) |
| `--propose-service github` or `gitlab` | What a server of your own runs: GitHub Enterprise Server, or GitLab |

The address starts with `https://`. A server whose certificate this machine does not know is refused.

## Who may propose

- **With [`access.yml`](../concepts/sign-in.md)**: the people whose [profile](storage.md) is `editor` or `admin`, on the reports they may
  open.
- **Without**: whoever opens the board. It then listens on this machine only, as with `--edit`. They can also run SQL from the dialog, with
  the board's database account: do not put a proxy in front of such a board. To share it, write an `access.yml`.

An editor who opens the dialog reads **the whole file of the report**: its SQL, the rules of its
[row-level security](../concepts/row-level-security.md), its `rights` and who gets its alerts. Give the profile to people who may read that.

On a board with `access.yml`, the dialog does not run the query, not even to test it. The board's database account reads more than the person may. The
review, and CI, check the query.

## What can be proposed

- A change to a report that exists. Not a new report, nor a new `id`.
- A change to a dashboard of the `dashboards/` folder, or a new one: *New dashboard*, or *Edit* on a dashboard the board
  [keeps for you](storage.md), then *Propose* beside *Save*. Its charts can only be of reports this person may open.

Never `access.yml`, `datasources.yml`, `channels.yml`, `board.yml`, `theme.yml` or a snippet.

When a dashboard has charts of reports that the person may not open, the editor says how many, and nothing else about them. They stay in the
file, with their filters and colours. Whoever can read the repository sees the whole file, as always.

Only the lines that change are written again, in a dashboard too. The editor opens the file **as it is on the main branch**, and says so when the board shows another version. If somebody changes the file at the same
time, Git merges the two, or the request shows a conflict: nothing is written over.

## A reload loses the proposal

If you reload the page before you press *Propose*, your change to a report, or to a dashboard of the `dashboards/` folder, is lost. The board
does not keep it, as [*Edit*](edit-reports.md#changes-not-saved) does: it would hold a copy of a file that you may no longer be allowed to read.
A dashboard that is in no file yet does come back, without the reason you typed.

## Review a proposal

The request says who asks, why, and what the change touches. A [comment](changes.md) can say more, for every pull request. Look twice at these, which it names first:

- `rights`, and row-level security that is taken out: more people would see the report, or more rows;
- `datasource`, `sources` and the SQL: what the report reads;
- `alerts`: who gets an email with its figures.

**The request is opened with the board's account.** So GitHub and GitLab do not know who asked for it, and somebody who may approve
requests could approve their own. The name is at the top for that reason. If this matters to you, ask for two approvals.

## What others can read

| Repository | The request shows |
|---|---|
| Private, or internal | The person's name, as your sign-in gives it, and the reason they typed |
| Public | The reason only |

It never shows an email address. Each request has a number, which the [audit trail](audit-trail.md) keeps with the person who asked.

## When it does not work

What the person typed stays in the dialog, and they can press *Propose* again: the board goes on from where it stopped.

| Message | What to do |
|---|---|
| The board's account is refused | The token has expired, or lacks a right. The board's log has the service's answer |
| Its file is not on the main branch under this name | The file was renamed there, or `--propose-folder` is wrong |
| The version on the main branch cannot be opened from here | It has a mistake, another `id`, or `rights` this person does not have |
| The service asks to wait | GitHub and GitLab limit how much an account may do |
| Too many proposals | A board sends 20 an hour, and one person 5. With several replicas, each counts its own |
| Too many tries | The same for opening the dialog and pressing *Propose*: 200 an hour for a board, 30 for one person |
| The file is too long to be proposed, or holds too many values | Change this file in Git. The dialog takes 100,000 characters, 20,000 values once the YAML aliases (`*name`) are replaced, and 1,000,000 characters of SQL once its snippets are |
| A shared snippet or source needs an argument or a parameter | On a board with `access.yml`, the dialog does not say which one: this person may not read that file |

## What has been tried

The tests run on a small server that imitates both services, written from their documentation. It was not tried on GitHub, GitLab or their
self-hosted versions yet: try it on a test repository first, and [tell us](https://github.com/JeanMichelDurand/yamlboard/issues) what does not work.
The address used for GitHub Enterprise Cloud with data residency (`NAME.ghe.com`) is not confirmed.
