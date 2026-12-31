---
title: "GitHub Action: check reports on every pull request"
description: "Check yamlboard reports on every pull request with the yamlboard GitHub Action: validate the YAML, run each report on a staging database, and see each error annotated on its file."
---

# The yamlboard GitHub Action

The action runs [`yamlboard validate` and `yamlboard check`](ci.md) on a directory of reports, and shows each error
as an annotation on the report's file: in the job summary, and on the pull request's diff when the file changed. It
is a composite action: it runs on your runner, so `check` reaches the databases that runner reaches.

```yaml
- uses: actions/checkout@v7
- uses: JeanMichelDurand/yamlboard@v1.16.0
  with:
    reports: reports
    extras: postgres,auth
    params: |
      start=2026-12-01
      end=2026-12-07
```

A complete workflow, with the staging secret and the dates of the last seven days:
[`examples/ci/github-action.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/ci/github-action.yml).

## Inputs

| Input | Default | What it does |
|---|---|---|
| `reports` | `reports` | The directory of report files, from the repository root |
| `datasources` | `<reports>/datasources.yml` | Another datasources file |
| `python-version` | `3.13` | The Python that runs yamlboard (3.10 or later) |
| `extras` | `auth` | yamlboard's extras, comma-separated: the drivers (`postgres`, `snowflake`, `oracle`, `mariadb`) and `auth`, which `validate` needs to read `access.yml` |
| `version` | the action's own | A yamlboard version from PyPI (1.5.0 or later). Empty: the code of the tag you use, so `@v1.5.0` runs yamlboard 1.5.0 |
| `check` | `true` | `false` validates the YAML only, with no database and no secret |
| `params` | none | `check`'s parameter values, one per line: `NAME=VALUE` for every report that declares `NAME`, `REPORT_ID:NAME=VALUE` for one report |
| `tests` | `true` | `false` skips [`yamlboard test`](data-tests.md), which runs after `check` and does nothing when no report declares `tests:`, and is skipped with a notice on a yamlboard older than 1.6.0 |
| `deploy-to` | none | Where to [copy the reports](deploy.md) once all the rest passed. For the job that runs after the merge: refused on a pull request |
| `deploy-no-sign-in` | `false` | `true` deploys a folder without `access.yml`: whoever reaches the board sees every report |
| `probe-only` | `false` | `true` runs only the SQL with no rows, not the default view's aggregate |
| `comment` | `false` | `true` says [what the pull request changes](changes.md) in a comment, in a job of its own |

`check` runs once `validate` passed, then `test`, then the deployment. The job fails when any of them finds an error.

Inputs are plain text, not shell: to pass a computed date, write it to `$GITHUB_OUTPUT` in an earlier step and use
`${{ steps.<id>.outputs.<name> }}`, as the example does.

## Secrets

`datasources.yml` reads the password from `${VAR}`; set `VAR` from a secret in the job's `env:`, and the action's
steps see it. The job runs the pull request's own SQL with that password, so give it a **read-only login** and a
protected environment with required reviewers, as [Check reports in CI](ci.md#check-on-a-staging-database) explains.
Pull requests from forks get no secret: use `check: "false"` for them, also when the datasource needs no password
([why](ci.md#pull-requests-from-people-you-do-not-trust)).

## Your own annotations

The action calls `yamlboard validate --format github` and `yamlboard check --format github`. In another workflow,
the same flag prints each warning and error as a GitHub workflow command (`::error file=...::message`) on stdout,
besides the usual lines on stderr.
