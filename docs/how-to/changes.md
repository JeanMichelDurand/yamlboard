---
title: "Say what a pull request changes"
description: "A comment on each pull request says what it changes in yamlboard reports: who may read them, what they read, their fields and their SQL. No database needed."
---

# Say what a pull request changes

```bash
yamlboard changes reports --from origin/main
```

says, in Markdown, what a branch changes in the reports since it left `main`. The GitHub Action puts it in one comment of the pull request, and
brings it up to date at each push.

It starts with what to look at: a report that more people will see, row-level security taken out, another datasource, alerts, SQL that is [not one query](ci.md) whatever the database, and changes to
`access.yml`, `datasources.yml`, `channels.yml`, `board.yml` or your CI files. Then come the reports: parameters, fields, opening chart, SQL. It also names the
reports that change through a [snippet](snippets.md), and the dashboards with a chart of a report that is gone.

**It shows no figure.** It opens no database, and everything it says is already in the repository.

## On GitHub

Give it a job of its own, beside the one that runs [`check`](github-action.md):

```yaml
on: [pull_request]
jobs:
  changes:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/checkout@v7
        with: {fetch-depth: 0}      # the history, to find where the branch started
      - uses: JeanMichelDurand/yamlboard@v1.16.0
        with:
          reports: reports
          check: "false"
          comment: "true"
```

- **Keep the database's password out of this job.** It can write on the pull request; the job that runs `check` has the password and cannot.
- Use `pull_request`, never `pull_request_target`, which gives a token that can write to a request from a fork.
- A pull request from a fork gets no comment: the text is in the job's summary.
- A comment that cannot be posted does not fail the job.
- When the comparison itself fails, the comment says so, in place of what an earlier push said.

This needs yamlboard 1.16 or later.

## On GitLab

```yaml
changes:
  image: python:3.13
  variables: {GIT_DEPTH: 0}
  rules: [{if: '$CI_PIPELINE_SOURCE == "merge_request_event"'}]
  script:
    - pip install yamlboard
    - git fetch origin "$CI_MERGE_REQUEST_TARGET_BRANCH_NAME"
    - yamlboard changes reports --from FETCH_HEAD --post
```

The text is in the job's page. To post it on the merge request, put a project access token, with the scope `api` and the role *Reporter* or above, in
the masked variable `YAMLBOARD_COMMENT_TOKEN`: GitLab's own job token cannot write a comment. Whoever can change this file in a branch can read an
unprotected variable: use a token of this project only.

## What it does not say

- What is not committed: it reads commits, on both sides.
- What a file that does not load says: it gives its name, and the line of a mistake in its YAML. [`validate`](ci.md) says why.
- What is in a file it does not read. It names the file under *Not compared*, with the reason: over 1 MB, a link, a submodule, a `\` in its name, too
  many levels, or over 20,000 values once the YAML aliases are replaced.
- Everything, when a change is very large: a comment holds 60,000 characters. The longest SQL is left out first, and the text says so.

It was tried on a small server that imitates both services, not on GitHub or GitLab yet.
