---
title: "Answers in JSON: validate, check and test"
description: "What yamlboard validate, check and test print with --format json: each problem with its file, its line, the key it is about and what that key takes."
---

# Answers in JSON

`validate`, `check` and `test` can answer in JSON, for a program or an [AI assistant](../how-to/ai-assistants.md) that corrects the file:

```bash
yamlboard validate reports --strict --format json
```

```json
{
  "version": 1,
  "command": "validate",
  "ok": false,
  "problems": [
    {
      "level": "error",
      "file": "reports/sales.yml",
      "line": 12,
      "key": "result_columns.2.grains.1",
      "report": "sales",
      "message": "Input should be 'minute', 'hour', 'day', 'week', 'month', 'quarter' or 'year'",
      "allowed": ["minute", "hour", "day", "week", "month", "quarter", "year"]
    }
  ],
  "passed": [
    {"file": "reports/orders.yml", "report": "orders", "key": null, "test": null}
  ]
}
```

Standard output holds this document and nothing else. The checks and the exit codes are those of the usual output: 0 when `ok` is true, else 1.
A mistake in the command itself, such as an unknown option, is still said in words, with the exit code 2.

## A problem

| Key | What it holds |
|---|---|
| `level` | `error`, or `warning`, which leaves the exit code at 0 |
| `file` | The file to correct |
| `line` | The line of `key`. When the key is not in the file, because it is missing, the line of the closest one that holds it |
| `key` | The path of the key from the top of the file. Positions in a list start at 0: `result_columns.2` is the third column |
| `report` | The `id` of the report in that file |
| `message` | What is wrong. The words may change from one version to the next: do not compare them |
| `allowed` | What may stand there: the values, the names of the report's fields, the keys. `null` when it is not a choice among a few |

`line`, `key`, `report`, `file` and `allowed` are `null` when they are not known. An error of the SQL has the line of the `sql` key, not the
line inside the query.

`passed` lists what was found right: the reports, with `validate` also the dashboards and `access.yml`, and with `test` each data test, whose
place in the file is in `key`.

## No data, no secret

The document goes to CI logs and to assistants, so it holds less than the usual output:

- **A database's error** is given as its kind and its code, as in `42703: a column that the SQL names does not exist`. Its text is left out: it can
  quote a cell, as in `invalid input syntax for type integer: "Alice"`, or a name made from one. Run the command without `--format json` to read it.
  An error of the connection keeps its text, without what it quotes.
- **The columns of the result** are not listed: a pivot makes columns of cells. A field of the report that is not among them is named, but
  not for a pivot, DuckDB's `COLUMNS(…)` and `query(…)`, nor an API's answer without `fields`. In other cases too the data can make the
  names, as when DuckDB reads a file whose first line holds data: which fields are missing then says something of that data. The
  [MCP server](../how-to/mcp.md) never names them.
- **The numbers of an API's answer**, such as a total that does not match, are replaced by `…`.
- **Values written in your files** are not quoted either: those of a filter, a colour, a parameter or a test. The line says where they are.
- **A failed data test** gives the number of rows that break it, as the usual output does.
- Passwords that come from `${VAR}` or `${file:…}` are replaced by their name. An error in `datasources.yml` never quotes its line.

## What stays the same

`version` is 1. It changes when a key of the document changes or goes away. A new key can come without a new version: ignore those you do not know.
The [JSON Schema](https://jeanmicheldurand.github.io/yamlboard/docs/schema/answer.json) of the document is published with each version of these pages.
