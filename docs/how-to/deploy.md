---
title: "Deploy reports from Git to the board"
description: "After a merge, check the reports folder and copy it to S3, Azure, Google Cloud or a database you have; the board takes the new version without a restart."
---

# Deploy reports from Git

Your reports are in Git. The board runs on a server, or on several, which may reach neither Git nor a shared folder.
`yamlboard deploy` checks the reports folder after a merge and copies it to one place. The board reads that copy, and takes a
new version without a restart.

```bash
yamlboard deploy reports s3://acme-boards/sales.zip      # the job that runs after the merge
yamlboard run s3://acme-boards/sales.zip                 # the board
```

Git stays the only source. Nobody edits the copy: the next deployment replaces it.

## Where the copy goes

| Place | Address | Install |
|---|---|---|
| S3 | `s3://BUCKET/NAME` | `yamlboard[s3]` |
| Azure Blob Storage | `azure://ACCOUNT/CONTAINER/NAME` | `yamlboard[azure]` |
| Google Cloud Storage | `gs://BUCKET/NAME` | `yamlboard[gcs]` |
| PostgreSQL | `postgresql+psycopg://USER:${PASSWORD}@HOST/DATABASE` | `yamlboard[postgres]` |
| MySQL, MariaDB | `mysql+pymysql://USER:${PASSWORD}@HOST/DATABASE` | `yamlboard[mariadb]` |
| Oracle | `oracle+oracledb://USER:${PASSWORD}@HOST:1521/?service_name=SERVICE` | `yamlboard[oracle]` |
| SQL Server | `mssql+pyodbc://…` | `yamlboard[mssql]` |

- In object storage, the copy is one object. In a database, it is the one row of the table `yamlboard_deployed`, which the
  command makes. Give a second board another name, or another schema or database.
- S3, Azure and Google Cloud are signed in to as their own tools do: a role, a managed identity, a workload identity, or
  their usual variables. For a server that speaks S3, set `AWS_ENDPOINT_URL`.
- In single quotes, the shell leaves `${PASSWORD}` as it is, and yamlboard reads the variable. The password then
  stays out of the process list.
- The address a host gives you, `postgres://…` or `mysql://…` without a driver, works as it is: yamlboard takes the driver in the table.
  An address of another kind is an error, exit code 2. Messages show an address without its user, password and options.

What was tried: PostgreSQL 16 and MariaDB for real, and S3, Azure and Google Cloud on emulators (moto, Azurite,
fake-gcs-server). The real three were not tried, nor SQL Server, nor Oracle 19c. The automatic tests run on Oracle 18c and 23ai, and on
MySQL 8.4.

## Two accounts

**Whoever can write the copy controls the board**: the SQL it runs, who may see what, and any `${VAR}` the board can read,
which a changed `datasources.yml` could send to another server. The copy is not signed: its checks find damage, not an attacker. So:

- the job that runs after the merge has an account that writes, and nothing else has it. Never the job that checks pull
  requests: it runs code nobody has reviewed;
- the board has another account, which only reads.

| Place | The board needs | The job needs |
|---|---|---|
| S3 | `s3:GetObject` on the object | also `s3:PutObject`, and `s3:ListBucket` on the bucket: without it, S3 does not tell a missing object from a refusal |
| Azure | *Storage Blob Data Reader* on the container | *Storage Blob Data Contributor* |
| Google Cloud | *Storage Object Viewer* on the bucket | *Storage Object User* |
| Database | `SELECT` on `yamlboard_deployed` | `CREATE TABLE` the first time, then `SELECT`, `INSERT`, `UPDATE` |

On Oracle, an account sees its own schema only: give the board's account a synonym
(`CREATE SYNONYM yamlboard_deployed FOR deployer.yamlboard_deployed`).

Keep the copy private too. Whoever reads it sees the SQL, the email addresses in `access.yml`, and the history: for each report, its last 20
commits, with the author's name and the first line of the message. Email addresses are taken out of the history. The board shows that history
to its readers only with [`--history`](report-history.md).

## With GitHub Actions

[The action](github-action.md) checks the reports, runs them, then deploys:

```yaml
on:
  push:
    branches: [main]

permissions:
  contents: read
  id-token: write          # to sign in to the cloud without a stored key

concurrency: deploy-reports   # one deployment at a time

jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: production     # its secrets and its cloud role are for this branch only
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0        # the whole history: it says which commit is newer
      - uses: aws-actions/configure-aws-credentials@v5
        with:
          role-to-assume: arn:aws:iam::123456789012:role/deploy-reports
          aws-region: eu-west-1
      - uses: JeanMichelDurand/yamlboard@v1.16.0
        with:
          reports: reports
          extras: auth,s3
          check: "false"        # or true, with a staging database
          deploy-to: s3://acme-boards/sales.zip
```

Limit the environment to the main branch (*Settings › Environments › Deployment branches*), and the cloud role to that
environment. The action refuses to deploy on `pull_request` and `pull_request_target`, but that is a reminder, not the protection: a pull
request can change the workflow.

## With GitLab CI, or another tool

```yaml
deploy-reports:
  image: python:3.13
  rules:
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
  resource_group: deploy-reports     # one deployment at a time
  variables:
    GIT_DEPTH: 0                     # the whole history
  script:
    - python -m pip install "yamlboard[auth,s3]==1.16.0"
    - yamlboard deploy reports s3://acme-boards/sales.zip
```

Protect the variables that hold the account, so that only the main branch gets them.

## What the command does

1. It takes the files **of the last commit**, not those on the disk. A file the job made, or a password it wrote into
   `datasources.yml`, is not in the copy. It takes the kinds of file a board reads: `.yml`, `.yaml`, `.sql`, `.json`, `.jwks`, and the images and
   fonts of a theme. The others, and hidden files, are left out, and named. A link, a submodule or a Git LFS pointer is refused.
   Data files (`.csv`, `.parquet`, `.duckdb`, `.db`, `.sqlite`, `.xlsx`) are not copied either, and the command warns about them: a report that reads
   `reports/data/orders.csv` does not find it in the copy. Put that data in a database, or at an address the board can reach.
   The command warns about a change you have not committed, and about a file a board would read that Git does not have: never added, or ignored.
2. It looks for passwords, and stops if it finds one: a password, a token or a key in a YAML file, a password in an address, a private key.
   Write `${VAR}` or `${file:…}` alone in its place. Text around it is refused, except a word such as `Bearer` in a header.
   In a report's request to an API, neither works: put the key in [`auth` or `headers`](rest-api.md) of `datasources.yml`. This catches
   accidents. It does not find a password in a report's SQL.
3. It runs [`yamlboard validate`](ci.md). One error, and nothing is deployed: the board keeps the version it has.
4. It compares commits. The one that is deployed must be in the history of the new one, so an old job that runs again does not
   bring old rights back.
5. It replaces the copy in one write, and only if the copy is still the one it has just compared with.

| Exit code | Meaning |
|---|---|
| 0 | Deployed, or deployed already |
| 1 | Not deployed: a report, a password, the storage. The copy is as it was. If the answer of the storage was lost, the message says so: run the same command again |
| 2 | A mistake in the command |
| 3 | Refused: what is deployed is newer, of another branch, or cannot be read |

`--dry-run` does all but the writing. `--strict` is `validate`'s. `--datasources FILE` checks the reports with another file, which is
not copied: give it to the board too.

The files may take 20 MB in all, and a path 500 bytes. A Git command that takes more than two minutes is stopped, and nothing is deployed. MySQL and MariaDB refuse a statement larger than their `max_allowed_packet` (16 MB by default in
MariaDB): the command says so before it writes.

### Go back

Revert the change in Git and merge: that is a new commit, deployed like any other. In a hurry, check out the older commit and add
`--replace`. The rights go back too: someone you have removed from `access.yml` since is there again. The command says
what changes in the rights, in kinds and counts, without a name.

### A board without sign-in

A folder without `access.yml` shows every report to whoever reaches the board. The command refuses to deploy one, since the file may
have been lost by mistake. If you want it, add `--no-sign-in` (in the action, `deploy-no-sign-in: "true"`). With an
`access.yml` in the folder, that option is refused, so it cannot stay in a workflow by habit.

## The board

`yamlboard run ADDRESS` takes the options of a folder, except `--edit`. `yamlboard alert`, `send` and `export` take an address too: they read the
copy once, when they start.

- **A new version** shows within 30 seconds or so, on the next click. All of it changes at once: reports, dashboards, `access.yml`, `board.yml`, datasources, channels.
  A page never mixes two versions. With several replicas, one may show the version before for these 30 seconds, whole, with its own rights.
- **A version that does not load** is not taken: a damaged copy, a report this board's yamlboard does not read. The board keeps the one it has and
  its log says why. Use the same yamlboard version to deploy and to run.
- **Rules do not go away.** A board that has had an `access.yml` does not take a copy without one until you restart it.
- **At the next restart only**: `theme.yml`, and `embed` in `access.yml` when the board had none. The log says when to restart.
- **The copy is deleted, or the board's account is refused**: the board shows nothing within 30 seconds. That is also how to close it from a
  distance. It opens again when that copy is back, or a new one that loads.
- **The storage does not answer**: the board goes on with the version it has for one hour, then shows nothing until the storage answers.

This last rule is looser than on a folder, where a board that cannot read its rules closes within a minute. During that hour, a right you
take away does not count yet. `--copy-outage SECONDS`, or `YAMLBOARD_COPY_OUTAGE`, sets another time. With `0`, the board closes at the
first question without an answer, so each short cut of the network closes it.

A board that starts needs the copy: without it, it does not start. It unpacks each version in a temporary directory that its user
alone can read, and deletes a version once nobody shows it. In a container with a read-only file system, mount a writable `/tmp`.

[`--metrics`](metrics.md) shows the commit, and whether the last copy was taken: alert on `yamlboard_copy_up_to_date == 0`.
