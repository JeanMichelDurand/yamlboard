# Deploy: from a merge to the board, through a copy nobody edits

Status: accepted, 2026-12-30, for yamlboard 1.16, and built but for the Git branch at the end. How to use it:
[Deploy reports from Git](../how-to/deploy.md).

Git is the only source. After a merge, `yamlboard deploy` checks the reports folder and copies it to one place: an object in
S3, Azure or Google Cloud storage, or a row in a database. The board reads that copy and takes a new one without a restart.

```bash
yamlboard deploy reports s3://acme-boards/sales.zip      # the job that runs after the merge
yamlboard run s3://acme-boards/sales.zip                 # the board
```

## Decisions

1. **The copy is one file, replaced in one write.** It holds the whole folder. There is no pointer to move, no list of
   versions and nothing to clean up, so there is no moment when half a version can be read.
2. **It is made from the commit, not from the files on disk.** A `.env` that Git does not track, or a password the job wrote
   into `datasources.yml`, cannot get in.
3. **A write replaces only the copy the command has just read** (compare and swap). Of two deployments at once, one wins.
4. **Newer means "descends from", never a date.** The deployed commit must be an ancestor of the new one.
5. **A page run uses one version from start to end**: reports, rights, datasources and channels come from the same directory.
6. **A folder without `access.yml` is deployed only with `--no-sign-in`.** Rules lost by mistake stop the deployment.

## The copy

A zip. Each file has its path in the reports folder, and `.yamlboard/manifest.json` describes them:

| Key | What it holds |
|---|---|
| `format` | `1`. A board refuses a number it does not know |
| `yamlboard`, `commit`, `deployed_at` | The version that made it, the full commit id, the time in UTC |
| `sign_in` | `false` only with `--no-sign-in` |
| `files` | Each path and its SHA-256 |
| `history` | For each report, by its id, its last 20 commits: id, date, author's name, first line of the message, and whether older ones are missing. Not the rest of the message: the copy leaves the repository's own access rules, so it carries the least. From `history.of`, which keeps a commit only while the file held that id: a report made from a restricted one does not bring its messages. `history.of` reads it back on the board (`run --history`), and a report that is not in it has no history |

- Only the kinds of file a board reads go in: YAML, SQL, JSON, and a theme's images and fonts. The others are left out, as hidden files
  are, and named. A list of what is wanted holds better than a list of the names a password file may have.
- Links, submodules and Git LFS pointers are refused, since they are not the file itself. So are two paths that differ only by case.
- 20 MB at most, unpacked. The example folders are 21 to 134 KB, 11 to 56 KB zipped (measured, 2 to 42 files).

In a database it is the one row of a table, `yamlboard_deployed` (`id`, `revision`, `content`). The command creates the table. A second
board has its own schema or database, as for [storage](storage.md). The SQL is plain enough for PostgreSQL, MySQL, MariaDB, Oracle 19c and SQL Server: an
`UPDATE` whose count of rows says whether the copy was the one read. MySQL's `max_allowed_packet` is compared before writing, since the
server cuts the connection without a reason.

## `yamlboard deploy REPORTS TO`

1. Read the files of `HEAD` under `REPORTS` into a temporary folder.
2. Refuse passwords (below), then run `yamlboard validate` on that folder. An error, or no report at all, ends here.
3. Read the deployed copy and compare commits:

| The deployed copy | What happens |
|---|---|
| None | Write, if there is still none |
| The same commit and files | Nothing to do, exit 0 |
| An ancestor of `HEAD` | Write, if it is still the one just read |
| Newer than `HEAD`, or from another branch | Refused, exit 3 |
| Unreadable, or a commit this clone does not have | Refused, exit 3 |

4. When the write finds another copy, start again from step 3. If that copy is ours, an answer was lost on the way: done.

| Option | What it does |
|---|---|
| `--replace` | Deploy whatever is there: an older commit to go back, or a copy that cannot be read. What changes in `access.yml` is said in kinds and counts, with no name: a CI log may be public |
| `--no-sign-in` | The folder has no `access.yml`, and everyone who reaches the board sees every report. Refused if there is one, so it cannot stay in a workflow by habit |
| `--dry-run` | Steps 1 to 3, and write nothing |
| `--datasources`, `--strict`, `--format` | As for `validate`. The file named by `--datasources` is checked and not copied |

The usual way to go back is `git revert` and a merge, which needs no option. The command needs the full history
(`fetch-depth: 0`) and refuses a shallow clone. An interrupted command leaves the old copy: each storage keeps an
object only once it is complete, and a database commits the row or not.

**Passwords.** Refused, with the file and the key but never the value: a password, token or key written in
`datasources.yml` or `channels.yml` in place of `${VAR}` or `${file:}`; a private key; `secrets.toml`; a file ending in `.env`. This
catches accidents. It does not find a password in a report's SQL.

**The action** gets `deploy-to`, and `deploy-no-sign-in` for a folder without rules. That step runs last, after `validate`, `check` and `test`, and stops with an error on a
pull request. In GitLab CI, the job runs the same command.

## The board

`yamlboard run ADDRESS` reads the copy, checks it, unpacks it into a private temporary directory, then starts as it does on a
folder. If it cannot, it does not start. `--edit` is refused on a copy.

- **A new version.** One thread asks the storage every 30 seconds whether the copy changed, so no page waits for it. A copy it
  does not have is read whole, checked, loaded, and only then current. Loading the example folders takes 0.02 to 0.11 s (measured).
- **Checked again.** The hashes and the list of files must match, every path must stay inside the directory, every report and the
  access rules must load, and every right must be defined. Otherwise the board keeps the version it has, and says why in its log.
  This also covers a board older than the command that made the copy.
- **One version per page run.** `reports_dir()` is settled when the run starts and kept in the session. Each version has its own
  directory, and the caches are per directory, so none mixes two. A part of the page that reruns alone checks first, and
  reruns the whole page when there is a new version (`board.recheck`).
- **Replicas** each ask for themselves: for some 30 seconds one may serve the version before, whole, with its own rights.
- **Rules never go away.** A copy without `access.yml` and without `sign_in: false` is always refused. A board that has had
  rules refuses any copy without them until it restarts, as for a folder today.
- **The storage does not answer** (network, 5xx, too many requests). The board goes on with its version for one hour, then shows nothing until
  it can read again. `--copy-outage` sets the time, 0 included. This is looser than a folder, which closes within a minute.
- **The storage answers that the copy is gone, or refuses the account.** The board shows nothing at the next question: someone may be taking it
  away on purpose. S3 says 403 for a missing object to an account that may not list: the same.
- **A version's directory** goes with the last session that shows it. This user alone can read it. The board gives its files a new date once a day, or a
  system that empties `/tmp` would take them.
- **At the next restart only**: `theme.yml`, and turning `embed` on. Streamlit reads them as it starts. The log says when a new version changes one.
- **`board.yml`** sets the time zone and the first day of the week, so it changes the figures: it comes from the same version as the reports
  (`board._read`), at once. If a later key of it could only be set at the start, the whole version would have to wait for the restart.
- `alert`, `send` and `export` take the same address: they read the copy once, and work on it as on a folder.
- `--metrics` gets the deployed commit, and whether the last copy was taken.

A folder of files goes through none of this. Extras: `s3` (boto3), `azure` (azure-storage-blob, azure-identity), `gcs`
(google-cloud-storage), and those of the databases. Each finds its account as its own tools do, so a job can sign in with
OpenID Connect and hold no key. An address takes `${VAR}`.

| Storage | Address | Write only if unchanged |
|---|---|---|
| S3 | `s3://BUCKET/NAME` | `If-Match`, `If-None-Match` |
| Azure | `azure://ACCOUNT/CONTAINER/NAME` | The same |
| Google Cloud | `gs://BUCKET/NAME` | `ifGenerationMatch` |
| Database | Its SQLAlchemy address | `UPDATE … WHERE revision = …` |

An S3-compatible server that ignores these headers loses decision 3: the guide will say to run one deployment at a time.

## Threats

| Threat | Answer |
|---|---|
| Someone writes to the storage | They control the board: its SQL, its rights, and any `${VAR}` it can read, sent where they like. Only the after-merge job may write; the board's account reads one object or one table. The hashes find damage, not an attacker |
| A pull request deploys itself | It never gets that account: a protected environment, or OpenID Connect limited to the main branch. The refusal in the action is only a reminder |
| An old job runs again and brings old rights back | Refused by decision 4 |
| A right is withdrawn while the storage is down | It counts within an hour, or the board closes |
| Someone reads the copy | They see the SQL, the emails in `access.yml` and the history. Keep it private. No password is in it |
| A crafted zip | Paths outside the folder, links, repeated names, files not in the manifest and sizes over the limit are refused before anything is written |
| History shows what a reader may not see | A commit message can name another report. The copy carries it; the page that will show it has to decide |

## Left out

A signature, older versions kept in the storage, a deployment of one report alone, a command to browse the
copy. **Following a Git branch** comes later: it makes the same file from a commit on the board's side, and everything after
that is shared.

## Decided

| Question | Answer |
|---|---|
| The storage does not answer | One hour, and an option. Gone or refused: closed at once |
| Which databases | Those companies have: PostgreSQL, MySQL, MariaDB, Oracle 19c, SQL Server |
| A signature | No: a key to keep on both sides, and the storage's own rights do that job. The guide says what a writer can do |
| An older commit | The job is red: green would let someone believe they went back |
| The history | Names, never an email |
| `theme.yml` | At the restart |
| `board.yml` | With the reports, never apart |
