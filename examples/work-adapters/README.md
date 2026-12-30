# Adapters of the project and support pack

[`examples/work`](../work) reads four standard tables. An adapter turns one tool's data into them: a `datasources.yml` and a
`snippets/` folder, to copy over those of the pack:

    cp -r examples/work my-reports
    cp -r examples/work-adapters/github/. my-reports

| Folder | For | Tried on |
|---|---|---|
| `sql` | A database of your own: a template to fill in | PostgreSQL 16 and DuckDB, with made-up tables |
| `github` | GitHub issues, through the REST API | GitHub's API, on the pull requests of this repository read as tickets; its issues on made-up answers |

`targets.sql` and `work.sql` are the pack's own and stay. [The how-to](../../docs/how-to/work-pack.md) has the details, and what
to do when your tool is not here.
