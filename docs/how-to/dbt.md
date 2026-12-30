---
title: "dbt project: draft a report per model"
description: "Draft yamlboard report files from a dbt manifest.json: one per model, with its columns, types and descriptions."
---

# Reports from a dbt project

`yamlboard dbt` writes a report file per model of your dbt project. It reads the `manifest.json` dbt writes in
`target/` (after `dbt parse`, `compile` or `run`): dbt need not be installed where yamlboard runs, and nothing connects
to the database.

```bash
yamlboard dbt target/manifest.json reports/                     # every model
yamlboard dbt target/manifest.json reports/ --select orders     # only this one; repeat it
yamlboard validate reports/
```

Then name the database in `reports/datasources.yml`, under `default` or the name given with `--datasource`, and run
`yamlboard check reports/` before `yamlboard run reports/`:

```yaml
default: "postgresql+psycopg://reporting:${PGPASSWORD}@localhost:5432/warehouse"
```

To follow the runs themselves, what failed and what got slower, see [Follow your dbt runs](dbt-runs.md).

## What a report takes from its model

| dbt | Report |
|---|---|
| Model name | `id`, `title` and the file's name |
| The table or view dbt built (`relation_name`) | The `FROM` of its `sql`; the model's own SQL stays in the dbt project |
| Documented columns | The `SELECT` list and `result_columns`. A column the project does not list is not in the report |
| `data_type` of a column | The field's `type`, which sets what readers may do with it. Without one: a string |
| Model and column descriptions | `description` (the first paragraph) and *About this report* |

Declare `data_type` on the numbers and dates, or they are drafted as text, which the command says:

```yaml
models:
  - name: orders
    description: One row per order.
    columns:
      - name: ordered_on
        data_type: date
      - name: amount
        data_type: numeric
```

No report is drafted for an ephemeral model (it has no table) or a model with no documented column. Arrays and structs
are shown in the detail table only.

The files are a starting point: review what each field allows before publishing. A file or a report id already in the
folder is kept as it is, so running the command again adds the new models only; delete a file to draft it again.
