# Install yamlboard and start a project

It needs Python 3.10 or later. Install it in the project's own environment, not in the system's Python.

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install yamlboard
yamlboard --version
```

With uv: `uv add yamlboard` in a Python project (then put `uv run` before each command), or `uv tool install yamlboard` for
the command alone. If the project already lists yamlboard in its dependencies, use that version.

DuckDB, SQLite and data files need nothing more. Another database needs its driver, an extra of the package:

| Database | Install |
|---|---|
| PostgreSQL | `pip install "yamlboard[postgres]"` |
| Snowflake | `pip install "yamlboard[snowflake]"` |
| Databricks SQL | `pip install "yamlboard[databricks]"` |
| BigQuery | `pip install "yamlboard[bigquery]"` |
| SQL Server, Azure SQL | `pip install "yamlboard[mssql]"`, and Microsoft's ODBC driver on the machine |
| Oracle | `pip install "yamlboard[oracle]"` |
| MariaDB, MySQL | `pip install "yamlboard[mariadb]"` |
| ClickHouse | `pip install "yamlboard[clickhouse]"` |
| Trino | `pip install "yamlboard[trino]"` |
| Amazon Redshift | `pip install "yamlboard[redshift]"`; never run on Redshift itself: tell the person |

Sign-in needs the `auth` extra: `pip install "yamlboard[postgres,auth]"`. Without Python there is a
[Docker image](https://jeanmicheldurand.github.io/yamlboard/docs/how-to/docker/) and, for Linux and Windows,
[an executable](https://github.com/JeanMichelDurand/yamlboard/releases).

## Start a project

In a new or empty folder, which becomes the project's root and the reports folder at once:

```bash
yamlboard init .
yamlboard check .
```

In such a project, write `.` where these pages say `reports`.

`init` writes a report on made-up rows (`orders.yml`), `datasources.yml`, a CI workflow, Docker files and a sign-in example that
is off. It overwrites nothing: if one of its files exists, it writes nothing and exits 1. The CI workflow works only when that
folder is the root of its git repository.

In a project that already holds something, data files included, two files are enough, so do not run `init`: a folder `reports/` with a `datasources.yml`
([datasources.md](datasources.md)) and one report ([report.md](report.md)).

- Every `*.yml` file of the folder is read as a report, in its sub-folders too. `datasources.yml`, `access.yml`,
  `channels.yml`, `theme.yml` and `board.yml` at the top are not, nor is anything in a hidden folder. Do not put another YAML file there.
- Remove the sample `orders.yml` once the person has a report of their own, if they agree.

If the person only asks to install it and see that it works, write one report on their main table that needs no definition: the count of
rows over time, split by a status or a type. Show it on the board, and ask what they want next.

## Open the board

```bash
yamlboard run reports --server.address localhost
```

It serves <http://localhost:8501> and **does not return**: start it in the background, keep its process id, and stop it and the processes it started when you are done. In a
terminal without a browser, add `--server.headless true`; for another port, `--server.port 8502`. It answers
<http://localhost:8501/_stcore/health> with `ok` once it is up. No restart is needed after a
change: a changed report shows within a minute, once the page is reloaded.

Without `--server.address localhost` it listens on every network interface, and without an `access.yml` nobody signs in: whoever
reaches it sees every report. Do not open it to others on your own decision. Give the person
[the security guide](https://jeanmicheldurand.github.io/yamlboard/docs/concepts/security/).

`yamlboard run reports --edit` lets a person change reports in the browser, and `yamlboard dev --file data.csv` drafts a first
report from a file. Both are for people, on their own machine.
