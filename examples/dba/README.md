# Reports for a DBA

A folder of reports and a dashboard per database, to point at a real server.

| Folder | For | Tested on |
|---|---|---|
| [`postgresql`](postgresql) | PostgreSQL 14 or later | PostgreSQL 14, 17 and 18 |

    psql -d mydb -v ON_ERROR_STOP=1 -f examples/dba/postgresql/setup.sql    # the account, as a superuser
    # write your server's address in examples/dba/postgresql/datasources.yml, then:
    export DBA_PG_PASSWORD=...
    yamlboard check examples/dba/postgresql -p table_name=pg_catalog.pg_class
    yamlboard run examples/dba/postgresql

**These reports show SQL text and user names.** SQL text can hold personal data: names, addresses, whatever a statement
was written with. Every report carries `rights: [dba]`, which restricts nothing until the folder has an `access.yml`: copy
`access.yml.example` and set your sign-in before anyone else can reach the board.

Most of these figures are the state now, or totals since the server's counters were last reset. They are not a history.
Which reports are heavy, what each finding means, and what was not tested: [the how-to](../../docs/how-to/dba.md).
