# Reports for a DBA

A folder of reports and a dashboard per database, to point at a real server.

| Folder | For | Tested on |
|---|---|---|
| [`oracle`](oracle) | Oracle Database 19c or later | 18c, 21c and 23. **Not run on a 19c server yet** |
| [`postgresql`](postgresql) | PostgreSQL 14 or later | PostgreSQL 14, 17 and 18 |

    psql -d mydb -v ON_ERROR_STOP=1 -f examples/dba/postgresql/setup.sql    # the account, as a superuser
    # write your server's address in examples/dba/postgresql/datasources.yml, then:
    export DBA_PG_PASSWORD=...
    yamlboard check examples/dba/postgresql -p table_name=pg_catalog.pg_class
    yamlboard run examples/dba/postgresql

    sqlplus sys@//db.internal:1521/ORCLPDB1 as sysdba @examples/dba/oracle/setup.sql    # it asks for the account's password
    # write your database's address in examples/dba/oracle/datasources.yml, then:
    export DBA_ORA_PASSWORD=...
    yamlboard run examples/dba/oracle

**Oracle licences.** The reports of `oracle` and its dashboard read nothing of the Diagnostics Pack. Two folders are apart:
`oracle/diagnostics_pack` needs that licence, and `oracle/licence_to_confirm` holds a report whose view we could not check. The
account of `setup.sql` cannot read either: delete the folders you do not use, so that their reports do not show.

**These reports show SQL text and user names.** SQL text can hold personal data: names, addresses, whatever a statement
was written with. Every report carries `rights: [dba]`, which restricts nothing until the folder has an `access.yml`: copy
`access.yml.example` and set your sign-in before anyone else can reach the board.

Most of these figures are the state now, or totals since the server's counters were last reset. They are not a history.
Which reports are heavy, what each finding means, and what was not tested: [the how-to](../../docs/how-to/dba.md).
