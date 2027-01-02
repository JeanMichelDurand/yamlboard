---
title: "Security guide"
description: "yamlboard's threat model: what the board protects, what it leaves to you, how to harden a deployment, and answers to the questions a company's security review asks."
---

# Security guide

For whoever deploys the board, or has to approve it. It covers the board, `yamlboard run DIR`. To report a
vulnerability, see [SECURITY.md](https://github.com/JeanMichelDurand/yamlboard/blob/main/SECURITY.md).

## Who is trusted with what

| Who | Trusted to | Not trusted to |
|---|---|---|
| A reader | use what each report's YAML allows, on the rows the report gives them | choose SQL, a column or an aggregate the report does not allow, or, with sign-in, see another reader's rows or a report outside their rights. In a report with [`explore`](../how-to/explore.md), every column that it shows is allowed, in any combination: open there only what its readers may see side by side |
| A report's author: whoever can write to the reports folder | run any SQL on every datasource, with the rights of the board's accounts; read and write files of the server through DuckDB | |
| Whoever can write a [deployed copy](../how-to/deploy.md#two-accounts) of that folder | the same: they decide what the board runs and who sees it | |
| Whoever administers the server | everything: the environment, `secrets.toml`, the log | |
| The sign-in provider | say who the reader is | |
| An application of `embed` | say who its reader is, by an email of its `domains` | give a right, a group or a role |

So **the reports folder is code**. Its reports, `datasources.yml`, `access.yml` and dashboards decide what runs and who
sees it: keep it in a repository, review its changes, and give the server a read-only copy, which
[`yamlboard deploy`](../how-to/deploy.md) can make after each merge.

## What the board does

- **Values are bound.** What a reader picks or types is a bound parameter: yamlboard never writes it into the SQL. A
  request the YAML does not allow is refused when the query is built, whether it comes from a control, the page
  address or a saved view.
- **It runs a report's query inside a transaction that it rolls back.** That undoes what the query itself changed, on the databases that
  have transactions (not ClickHouse or Trino). It does not undo what a function writes outside the transaction (a sequence, a file, a
  remote call), and it does not make the account read-only: **give the board an account that can only read**. A report must be one query:
  [`yamlboard check`](../how-to/ci.md) refuses, without running it, SQL that holds several statements or closes a parenthesis that it did
  not open. It only warns when the settings of the database decide how the SQL is read.
- **Sign-in fails closed.** With `access.yml`, a file that does not load or a provider that is not configured stops
  the board. Claims a reader could set themselves are not trusted
  ([What the board trusts](sign-in.md#what-the-board-trusts)).
- **Row-level security fails closed.** A reader no rule matches gets no rows, and a cached result is reused only for the
  same bound values ([Row-level security](row-level-security.md)).
- **Secrets stay on the server.** `${VAR}` in `datasources.yml` is read from the environment, `${file:}` from a mounted file. The run log hides the
  password of a connection, and error messages the values that came from either in its password or options.
- **Runs are logged**, with the reader on a board with sign-in ([Read the run log](../how-to/run-log.md)). A board that
  cannot write its log does not start.

## What it does not do

- **Without `access.yml` there is no access control.** Whoever reaches the port sees every report, except those that
  bind reader values.
- **No HTTPS by itself.** It serves HTTP, on every network interface unless you set `--server.address`.
- **No accounts, passwords or second factor of its own.** They are your identity provider's.
- **No limit on how many queries a reader runs**, and none on how long one lasts unless you set
  [`timeout`](../how-to/query-timeout.md) on the datasource. Only the page of a report with `explore` has one by itself, of 10 seconds. Calls to an [API](../how-to/rest-api.md) do have limits.
- **No way to show rows and forbid keeping them.** A report's `formats` limits the types of file offered, not
  copying.
- **The SQL is not hidden from readers.** *Advanced mode* shows any reader the SQL and binds of the reports they can open, and a
  failed query shows the database's message. Put no secret in a report's SQL, comments included.
- **`rights` and reader values apply on the board.** An [alert](../how-to/alerts.md) goes to whoever its channel
  reaches, and [`yamlboard export`](../how-to/export.md) writes a file for whoever can read it.
- **The run log is not tamper-proof.** Whoever administers the server can change it, and files are rotated (see
  below).
- **It cannot make a CSV file safe in every spreadsheet.** Text from the database is never a formula in an Excel
  download or export, and gets an apostrophe in front in CSV when it looks like one. How a CSV file is read is up to the
  program that opens it: for data you do not trust, offer Excel only (`formats: [XLSX]`). Details:
  [Schedule exports](../how-to/export.md).

Three modes are not for serving others. The [dev app](dev-app.md), and `yamlboard run` with no folder, run any SQL and read
the machine's files for whoever reaches them: they listen on `localhost` unless told otherwise, and must stay there.
[`yamlboard run DIR --edit`](../how-to/edit-reports.md) lets whoever opens it write the folder's reports and dashboards, and
run SQL: it does not start on another address than this machine's, nor on a folder with `access.yml`. Do not publish it
through a proxy or a tunnel, which would pass both checks. Edit on your own machine, and deploy the files after a review.

[`yamlboard run DIR --propose URL`](../how-to/propose.md) is for boards that others use. It gives the board an account that can write to
a Git repository: protect the main branch. Editors and admins then see the whole file of the reports they may open: its SQL, its `rights` and the
addresses its alerts go to.

## Harden a deployment

1. **Give each datasource a read-only account** that can select only what the reports read. This limits the damage of
   every other mistake. [PostgreSQL](../how-to/postgresql.md) has an example. DuckDB has no accounts: open a file with
   `access_mode=read_only`, and [close the other files](../how-to/duckdb.md#what-the-sql-can-reach) if no report reads one.
2. **Set limits**: [`timeout`](../how-to/query-timeout.md) on the datasource, then a statement timeout and a number of
   connections on the account, which hold whoever uses it. On PostgreSQL:
   `alter role reporting set statement_timeout = '60s'` and `alter role reporting connection limit 20`.
3. **Turn sign-in on** and name who may come in with `allow`; with Microsoft Entra ID, `tenants`
   ([Sign-in and rights](sign-in.md)).
4. **Put an HTTPS proxy in front**, and let only the proxy reach the board's port: `--server.address=127.0.0.1` when it
   runs on the same machine, a private network otherwise. The proxy must pass WebSockets. Redirect HTTP to HTTPS and
   send `Strict-Transport-Security`: Streamlit (1.64) does not mark its sign-in cookie `Secure`, so a browser would send it over
   plain HTTP too.
5. **Set the browser's other security headers at the proxy**, `Content-Security-Policy: frame-ancestors 'self'` to start
   with: yamlboard adds none, unless `access.yml` has [`embed`](../how-to/embed.md): the pages made for an application then
   name its sites, and the others `'self'`. A proxy's own policy counts as well: let it allow the same sites.
6. **Leave Streamlit's protections on**: do not turn off `server.enableCORS` or `server.enableXsrfProtection`.
   `server.allowedHosts` can name the board's address.
7. **Keep secrets out of the reports folder**: `${VAR}` or [`${file:}`](datasources.md#secrets-from-files) for datasources and channels, `.streamlit/secrets.toml` for sign-in,
   readable by the board's user only and never committed. Use a long random `cookie_secret`: whoever has it can forge
   a sign-in.
8. **Encrypt the connection to the database.** It is the driver's setting, in the URL: for PostgreSQL,
   `?sslmode=verify-full`.
9. **Run it as an unprivileged user.** The [Docker image](../how-to/docker.md) does (uid 10001); mount the reports and
   `secrets.toml` read-only, as its example does.
10. **Review and check changes to the reports** with the [GitHub Action](../how-to/github-action.md) or
    [your own CI](../how-to/ci.md), and [test what a reader sees](../how-to/data-tests.md#test-what-a-reader-sees) on
    reports with row-level security.
11. **Protect and keep the log.** It holds the SQL, the values readers filter on and their email. Restrict who reads
    it, and send it to your log platform if you must keep it.
12. **Upgrade.** Fixes go into the latest minor release only.

## Questions a security review asks

**Where does our data go?** From your database to the board's server, then to the reader's browser. yamlboard has no
hosted service and sends nothing to its authors. What does leave:

| From | To | When | To avoid it |
|---|---|---|---|
| The reader's browser | `unpkg.com` (the MapLibre library, checked against its hash) and the map's tile server, OpenStreetMap's by default, which sees the area looked at | a report's *Map* view | no `map` section; `tiles` changes the tile server only |
| The server | `checkip.amazonaws.com` | Streamlit starting headless looks up the public address it prints | set `--browser.serverAddress` to the board's host name |
| The server | DuckDB's extension repository | the first use of an extension, such as `excel` | install the extension beforehand |
| The server | your databases, APIs, sign-in provider and [alert channels](../how-to/alert-channels.md) | as you configure them | |

Streamlit's usage statistics are off unless you turn them on.

**What is stored?** Query results are cached in the server's memory, 10 minutes by default
([Cache](../how-to/cache.md)), not on disk. The disk holds the run log. The reader's browser keeps their choices in
each report (filters included) in its local storage, and the sign-in cookie.

**What personal data does the log hold?** On a board with sign-in, each run carries the reader's subject id, their
email when the provider vouches for it and, with Microsoft, their tenant. The binds include any value a reader filtered
on. Reader values of row-level security are masked.

**What does it keep of a sign-in?** Nothing in its [storage](../how-to/storage.md#personal-data) but who the person is, unless the board
[writes to people](../how-to/send-dashboards.md), or posts dashboards to Slack or Teams for them (`people` or `dashboards` in
`channels.yml`): it then keeps the domain, tenant, groups and roles of their last sign-in, to
compute what they are sent and check who may send. They are deleted with the person, after 365 days without a visit by default, or at once with *Delete my data*.

**How long are logs kept?** Files rotate at 10 MB and five old ones are kept: a size, not a duration. With
`--log-dir -` the log goes to standard output and your platform decides.

**Which sign-in protocols?** OpenID Connect, through Streamlit: Microsoft Entra ID, Google, Okta, Keycloak and others. Not
SAML or LDAP directly: use a provider that bridges them. MFA and conditional access are the provider's.

**How long does a session last, and how is someone removed?** The sign-in cookie lasts 30 days. Remove the
person through `access.yml`: disabling the account at the provider alone does not end a sign-in already made
([Sign-in and rights](sign-in.md#what-the-board-trusts)). The same goes for [emails](../how-to/send-dashboards.md#rights-can-be-out-of-date):
a group removed at the provider counts for up to 30 days more, unless they sign in again.

**Can an administrator change rights in the interface?** No. There is no administration page: rights are in
`access.yml`, so their history is your repository's.

**Can one reader see another's rows through the cache or a shared link?** No. A cached result is keyed by its bound values,
reader values included, and a link holds choices, not rows: whoever opens it gets their own rows, under their own
rights.

**Does it need write access to the database, or to the reports folder?** No. Only `--edit` writes to the folder.

**Does it run offline?** Yes, with a database it can reach, without maps, and with the DuckDB extensions installed.
Sign-in needs its provider.

**Which ports?** One, 8501 by default, HTTP and WebSocket. [`--metrics`](../how-to/metrics.md) opens another, without sign-in
and on the board's machine only unless you name an address. On the first, Streamlit, which serves the pages, answers some addresses under
`/_stcore/` without sign-in: `health` says only that the server is up; `metrics` gives usage counts, such as the open sessions
and the size of the caches, without a report's name, a reader's name or a row. If your board is on the internet, block
`/_stcore/metrics` at your proxy or load balancer. Leave the other addresses open: the pages need them.

**How are vulnerabilities handled?** Reported privately and fixed in the latest minor release, with a published advisory:
[SECURITY.md](https://github.com/JeanMichelDurand/yamlboard/blob/main/SECURITY.md). Dependencies are locked in `uv.lock`,
which the Docker image installs from, and Dependabot proposes updates monthly. `pip install` takes the newest versions
that `pyproject.toml` allows.

**Is it certified (SOC 2, ISO 27001), or has it had an external audit?** yamlboard is open source software (MIT) that you run,
not a service, and claims no certification or audit.
