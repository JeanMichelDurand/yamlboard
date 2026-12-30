---
title: "MCP server: let an AI assistant check your reports"
description: "yamlboard mcp gives an AI assistant tools to list your reports, read the keys of a report file and check a draft, with no rows of data, no port and no file written."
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
| `check_report` | The same for a file of the folder. Then it runs the report on its database, as `yamlboard check` does |

The two checks answer with [the JSON of `validate` and `check`](../reference/answer-json.md): each problem has its line, its key and what is allowed there.
The dashboards and the data tests are not checked here: run `yamlboard validate --strict` and `yamlboard test`.

## What it does not do

- **No rows.** It says whether a report runs, never what it returns. An error of the database that can quote a cell is replaced by its kind and its code.
  The names of tables and columns are given.
- **No secret.** The address and the password of a database are not given, nor are the values written in a report: its SQL, filters, colours and default values.
- **It writes nothing.** The assistant saves the file with its own tools, which ask you as usual.
- **It stays in the folder.** A path that leads elsewhere is refused. If a file that yamlboard reads there is a link to another place, the tools
  that read the folder refuse to answer, and name it. Only `--datasources FILE` can be elsewhere, since you choose it.
- **No port.** It talks with the assistant that started it, on standard input and output. Nobody else can reach it.
- **No AI model.** yamlboard calls none. The assistant sends what it reads to its own provider: follow your company's rules on that.

## What it runs on your database

`check_report` runs what `yamlboard check` runs: the report's SQL with no row, then its opening view. It runs only a file that is in the folder, so
a draft has to be saved first. Every statement is rolled back, as on the board, except on ClickHouse and Trino, which commit each one.

An assistant that can save files and run them can send any query to your database. So use a **read-only account**, as for the board. To run nothing at
all, start the server with `--no-database`: `check_report` then reads the file only.

```bash
yamlboard mcp reports --no-database
```
