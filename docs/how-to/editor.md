---
title: "Editor completion for report files"
description: "Point your editor at the yamlboard JSON Schema: completion, hover text and errors while you write a report YAML file."
---

# Edit reports with completion

yamlboard publishes the JSON Schema of a report file. An editor that reads it completes keys and values, shows each
key's description on hover, and underlines a wrong value before you run `yamlboard validate`.

The schema is built from the same model `validate` reads, so it follows each release:

```
https://jeanmicheldurand.github.io/yamlboard/docs/schema/report.json
```

## In one file

Put this comment on the first line of the report. It works in any editor with the YAML Language Server (the Red Hat
YAML extension of VS Code, Neovim, Helix, Zed, JetBrains):

```yaml
# yaml-language-server: $schema=https://jeanmicheldurand.github.io/yamlboard/docs/schema/report.json
id: sales
title: Sales
```

## For a whole folder

In VS Code, map a folder to the schema in `.vscode/settings.json`. The second pattern leaves
out `datasources.yml` and `access.yml`, which sit in that folder and are not reports.

```json
{
  "yaml.schemas": {
    "https://jeanmicheldurand.github.io/yamlboard/docs/schema/report.json": [
      "reports/**/*.{yml,yaml}",
      "!reports/{datasources,access}.{yml,yaml}"
    ]
  }
}
```

## Offline, or the version you installed

`yamlboard schema` prints the schema of the installed version; `-o FILE` writes it:

```bash
yamlboard schema -o report.schema.json
```

## What it does not check

- The SQL, the datasource and the rights: `yamlboard validate` and `yamlboard check` do.
- What compares two keys: a sum on a text field, a view that names a field the report lacks.
- Unknown keys: the board ignores them, so the schema does not flag a typo in an optional key. A misspelt `title`
  or `sql` shows as missing. [`yamlboard validate --strict`](ci.md#strict-misspelt-keys-and-dashboards) refuses them all.
- An unquoted `yes`, `no`, `on`, `off` or date where a text is expected (`title: off`). Editors read YAML 1.2, where it
  is a text; yamlboard reads YAML 1.1, where it is not, and refuses it. Quote it.

The legacy French keys (`mapping`, `filtrage`, ...) load as before: their values are checked, and completion does not
offer them.
