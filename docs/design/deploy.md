# Deploy: from a merge to the board, through a copy nobody edits

Status: proposed, 2026-12-30, for yamlboard 1.16. Nothing is built yet.

Git is the only source. After a merge, `yamlboard deploy` checks the reports folder and copies it to one place: an object in
S3, Azure or Google Cloud storage, or a row in PostgreSQL. The board reads that copy and takes a new one without a restart.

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
| `history` | For each file, its last 20 commits: id, date, author's name, first line of the message. Renames are followed |

- Hidden files and folders are left out: the board reads none. The command names those it leaves out.
- Links, submodules and Git LFS pointers are refused, since they are not the file itself. So are two paths that differ only by case.
- 20 MB at most, unpacked. The example folders are 21 to 134 KB, 11 to 56 KB zipped (measured, 2 to 42 files).

In PostgreSQL it is the one row of a table, `yamlboard_deployed` (`content`, `revision`). The command creates the table. A second
board has its own schema or database, as for [storage](storage.md).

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
| `--replace` | Deploy whatever is there: an older commit to go back, or a copy that cannot be read. Says if `access.yml` changes, since going back also gives back the rights of that day |
| `--no-sign-in` | The folder has no `access.yml`, and everyone who reaches the board sees every report. Refused if there is one, so it cannot stay in a workflow by habit |
| `--dry-run` | Steps 1 to 3, and write nothing |
| `--datasources`, `--strict`, `--format` | As for `validate`. The file named by `--datasources` is checked and not copied |

The usual way to go back is `git revert` and a merge, which needs no option. The command needs the full history
(`fetch-depth: 0`) and refuses a shallow clone. An interrupted command leaves the old copy: each storage keeps an
object only once it is complete, and PostgreSQL commits the row or not.

**Passwords.** Refused, with the file and the key but never the value: a password, token or key written in
`datasources.yml` or `channels.yml` in place of `${VAR}` or `${file:}`; a private key; `secrets.toml`; a file ending in `.env`. This
catches accidents. It does not find a password in a report's SQL.

**The action** gets one input, `deploy-to`. That step runs last, after `validate`, `check` and `test`, and stops with an error on a
pull request. In GitLab CI, the job runs the same command.

## The board

`yamlboard run ADDRESS` reads the copy, checks it, unpacks it into a private temporary directory, then starts as it does on a
folder. If it cannot, it does not start. `--edit` is refused on a copy.

- **A new version.** When a page runs, the board asks the storage whether the copy changed, at most every 30 seconds. A copy it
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
- **The storage does not answer, or the copy is gone.** The board goes on with its version for one hour, then shows nothing until
  it can read again. A folder that cannot be read closes the board within a minute today.
- **At the next restart only**: `theme.yml`, `board.yml`, and turning `embed` on. Streamlit reads them as it starts. The log says when
  a new version changes one.
- `alert`, `send` and `export` take the same address: they read the copy once, and work on it as on a folder.
- `--metrics` gets the deployed commit, and whether the last copy was taken.

A folder of files goes through none of this. Extras: `s3` (boto3), `azure` (azure-storage-blob, azure-identity), `gcs`
(google-cloud-storage), and `postgres`, which exists. Each finds its account as its own tools do, so a job can sign in with
OpenID Connect and hold no key. A PostgreSQL address takes `${VAR}`.

| Storage | Address | Write only if unchanged |
|---|---|---|
| S3 | `s3://BUCKET/NAME` | `If-Match`, `If-None-Match` |
| Azure | `azure://ACCOUNT/CONTAINER/NAME` | The same |
| Google Cloud | `gs://BUCKET/NAME` | `ifGenerationMatch` |
| PostgreSQL | `postgresql+psycopg://…` | `UPDATE … WHERE revision = …` |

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

A signature, older versions kept in the storage, other databases, a deployment of one report alone, a command to browse the
copy. **Following a Git branch** comes later: it makes the same file from a commit on the board's side, and everything after
that is shared.

## To decide

| | Question | Recommended |
|---|---|---|
| 1 | How long does a board go on when its storage does not answer? | One hour. Zero is what a folder does, but each short outage would close every board |
| 2 | Which databases? | PostgreSQL, already used for storage and tested in CI. Others when someone asks |
| 3 | A signature, so that writing to the storage is not enough? | No: a key to keep on both sides, and the storage's own rights do that job |
| 4 | An older commit is refused: is the job red? | Yes. Green would let someone believe they went back |
| 5 | Authors' names in the history? | Yes: the roadmap promises who, when and why. Never their email |
| 6 | A new version changes `theme.yml` or `board.yml` | Take the reports and rights now, and those files at the restart. Until then, a report may count its days in the old time zone |
