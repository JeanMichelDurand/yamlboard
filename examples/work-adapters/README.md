# Adapters of the project and support pack

[`examples/work`](../work) reads four standard tables. An adapter turns one tool's data into them: a `datasources.yml` and a
`snippets/` folder, to copy over those of the pack:

    cp -r examples/work my-reports
    cp -r examples/work-adapters/github/. my-reports

| Folder | For | Tried on |
|---|---|---|
| `sql` | A database of your own: a template to fill in, in PostgreSQL's SQL | PostgreSQL 16 and DuckDB, with made-up tables |
| `sql-oracle` | The same queries in Oracle's SQL: copy `sql` first, then this one over it | Oracle 18c and 23, with made-up tables; never 19c |
| `sql-mysql` | The same in MySQL's and MariaDB's SQL, over `sql` too | MySQL 8.4 and MariaDB 11.4, with made-up tables |
| `github` | GitHub issues, through the REST API | GitHub's API, on the pull requests of this repository read as tickets; its issues on made-up answers |
| `servicenow` | ServiceNow incidents, through the Table API | Made-up answers only, **never a real ServiceNow** |
| `jira` | Jira Cloud or Data Center, through the REST API | Made-up answers only, **never a real Jira** |

`targets.sql` and `work.sql` are the pack's own and stay. [The how-to](../../docs/how-to/work-pack.md) has the details. Your tool
is not here, or your schema is another one: [which questions to ask, and how to check each step](../../docs/how-to/work-pack-adapter.md).
