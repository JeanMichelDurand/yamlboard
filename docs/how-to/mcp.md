---
title: "MCP server: let an AI assistant check your reports"
description: "yamlboard mcp gives an AI assistant tools to list your reports, read the keys of a report file and check a draft, with no rows of data and no port, and without your database unless you say so."
---

# An MCP server for whoever writes the reports

`yamlboard mcp` gives your AI assistant tools for a folder of reports: list them, read the keys a file may have, check a draft. It speaks the
[Model Context Protocol](https://modelcontextprotocol.io), which many assistants support. The assistant then needs no command line to know
whether its file is right.

```bash
pip install "yamlboard[mcp]"
```

Your assistant starts the server itself, on your machine. With Claude Code, in the folder of your project:

```bash
claude mcp add yamlboard -- yamlboard mcp reports
```

Most other assistants read a JSON file. Its place and its first key differ: look for *MCP servers* in the documentation of yours. This is the one that
Claude Code reads, `.mcp.json` at the root of the project:

```json
{
  "mcpServers": {
    "yamlboard": {"command": "yamlboard", "args": ["mcp", "reports"]}
  }
}
```

`reports` is the folder that holds `datasources.yml`, from the folder where the assistant starts. If yamlboard is in a virtual environment, give the
whole path of its command. A password that `datasources.yml` reads from a `${VAR}` must be in the environment of the assistant.

We tried it with Claude Code, which connects to it, and with the client of the protocol's Python library. Not with other assistants.

## The tools

| Tool | What it answers |
|---|---|
| `list_reports` | The reports: id, title, file, datasources. Those that do not load, and why. The names of the datasources, with the kind of database |
| `report_schema` | The keys of a report file, a section at a time, each with its description and what it takes |
| `read_report` | The fields and the parameters of one report: names, types, and what a reader may do with them |
| `check_draft` | What is wrong in the text of a report that is not saved, as `yamlboard validate --strict` does. It never runs it |
| `check_report` | The same for a file of the folder. With `--database`, it then runs the report, as `yamlboard check` does |

The two checks answer with [the JSON of `validate` and `check`](../reference/answer-json.md): each problem has its line, its key and what is allowed there.
The dashboards and the data tests are not checked here: run `yamlboard validate --strict` and `yamlboard test`.

## What it does not do

- **It does not use your database**, unless you start it with `--database`. Read [what that changes](#let-it-run-the-reports) first.
- **No rows.** With `--database` it says whether a report runs, never its rows nor a value of them. An error of the database is given as its kind and
  its code, without its text. The columns that the query returns are not listed. But **how a query fails is itself an answer**: an assistant that
  writes the query can learn something of the data from it, a little with each run. [Read how much](#let-it-run-the-reports).
- **No secret.** The address and the password of a database are not given, nor are the values written in a report: its SQL, filters, colours and default values.
- **It saves no file.** The assistant does it with its own tools, which ask you as usual.
- **It stays in the folder.** A path that leads elsewhere is refused. If a file that yamlboard reads there is a link to another place, the tools
  that read the folder refuse to answer, and name it. Only `--datasources FILE` can be elsewhere, since you choose it.
- **No port.** It talks with the assistant that started it, on standard input and output. Nobody else can reach it.
- **No AI model.** yamlboard calls none. The assistant sends what it reads to its own provider: follow your company's rules on that.

## Let it run the reports

Without your database, the assistant knows that its file is well written, not that its SQL is right. To let `check_report` run a saved report:

```bash
yamlboard mcp reports --database
```

It then runs what `yamlboard check` runs: the report's SQL with no row, then its opening view. A report must be one query: another is refused before
anything runs. The tools say so without a database too.

SQL that yamlboard cannot read with certainty does not run either, even if it is valid: how a backslash is read depends on the settings of the
database. Write it in a way that has one meaning:

| Database | Not run | Write |
|---|---|---|
| MariaDB, MySQL | `'it\'s'` | `'it''s'` |
| PostgreSQL | `like '10\%' escape '\'` | `like '10!%' escape '!'` |
| PostgreSQL | `'C:\dir\'` | `E'C:\\dir\\'` |

When a field of the report is not in the result, `check_report` does not say which one. `yamlboard check` says it.

An assistant that can save files and run them can send any query it likes. Know what that means before you turn it on:

- **It can ask questions of the data.** A query can be written to fail when a customer exists, and the assistant sees that it failed. In one run
  it learns whether the query ran, how long it took, and, if something is wrong, one problem that depends on the rows: which error, by its
  class and its code, and which part of the report it is about. That is more than a yes or a no, and many runs add up. For data that must not leave your company, do not use `--database`.
- **On DuckDB, a query can read the files of your machine** that your own account can read, with `read_csv` or `read_text`. Their text is not
  returned, but the same questions can be asked of it.
- **A single query can write.** On some databases a `select` can call a function that changes data. The transaction that yamlboard rolls back does
  not undo all of it, and ClickHouse and Trino undo nothing. Use a **read-only account**, as for the board.
- **A request to an API is sent as it is written**, in a report that reads one: a `POST` does there what it does.

Your assistant may ask you before each call of a tool. Keep that question for `check_report` when the database is on: the server does not declare it
as a tool that only reads.
