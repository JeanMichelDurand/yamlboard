# What a pull request changes, in a comment

Status: accepted and built, 2026-12-30, for yamlboard 1.16 (`changes.py`, `comment.py`); not tried on the real services.

A reviewer sees lines of YAML and JSON. The comment says what they do: which reports change, who will read them, what they read. It is
written once for each request and brought up to date at each push.

## The smallest design

```bash
yamlboard changes reports --from origin/main
```

prints, in Markdown, what differs between the reports folder and the same folder where the branch left `main`. It reads files and Git only: **it
opens no database, and needs no secret**. The GitHub Action gets an input, `comment: true`, off by default, that posts it.

## What it shows

| | Shown |
|---|---|
| First | What to look at: `rights`; row-level security taken out; `datasource`, `sources`; alerts and who gets them; `access.yml`, `datasources.yml`, `channels.yml`, CI files changed (the name only) |
| Each report | New, removed, renamed or changed: its parameters, its fields (added, removed, and what readers may do with each), its opening chart, its SQL as a diff |
| Through others | The reports that change because a **snippet** or the shared sources they use changed. The files' diff does not show it |
| Dashboards | Charts added, changed and taken out, and those left on a report that is gone |

**Never a figure, a row or a value from a query.** Figures before and after, in the roadmap's line, are not in this version: everyone who
reads the repository would read them, and they need the database's password in the job that can write. They stay possible later, on their own.

What it shows is already in the repository, so it tells its readers nothing new. Names and SQL come from the pull request, so from
anyone who can open one: they go in code blocks and cannot call a command, mention someone or hide a line, as in a [proposal](propose.md). At
most 60,000 characters (GitHub takes 65,536): beyond, the SQL is left out first, and the comment says so.

## With which rights

| | Account | Rights |
|---|---|---|
| GitHub | The job's own `GITHUB_TOKEN` | `contents: read`, `pull-requests: write` |
| GitLab | A project access token, in a variable | GitLab's job token can read a merge request's notes, not write them |

- **A job of its own**, apart from the one that runs `check`: the job with the database's password cannot write on the request, and the one
  that writes has no password.
- `pull_request`, never `pull_request_target`: that one gives a fork's request a token that can write. A request from a fork gets a token that only
  reads, so the comment goes to the job's summary instead, and the job passes.
- The job installs yamlboard and reads the reports as data. It runs no code of the request, and reads both sides from Git's objects: a link in the
  request to a file of the machine, such as its credentials, is never followed.
- It changes one comment, which has a hidden mark **and** was written by the same account: somebody else's comment with the same mark is left alone.
- A comment that cannot be posted is a warning. It never fails a request.

On GitLab, this version writes the text in the job's page, and posts it only when it is given a token (`YAMLBOARD_COMMENT_TOKEN`).

## Limits

- It needs the history back to where the branch started: `fetch-depth: 0` in `actions/checkout`. Without it, the command says so.
- A file that does not load is named, with no more: `validate` says why, on its line.
- A file that is not read (over 1 MB, a link, too many levels or values) is named with its reason: never taken for a report that is gone, nor for
  no change.
- When the comparison fails or takes too long, the comment says so: what an earlier push said must not stay.
- It compares what is written, not what the database would answer.

## Decisions

| | Question | Decided |
|---|---|---|
| 1 | Figures before and after | Not in this version, not even as an option |
| 2 | The comment on by default in the Action | No: it needs a right that today's workflows do not give |
| 3 | The text in the job's summary | Always, when `changes` runs: it needs no right |
| 4 | Post on GitLab | Yes, with a token of its own; the job's page without |
| 5 | A snippet that changes many reports | Name the first 20, then the number of the others |
| 6 | The SQL's diff | As the author wrote it, snippets not expanded |
