# Roadmap

What comes next, in order. There are no dates: a version ships when its work is done and tested. Plans change
with what users ask for, so open an issue or a discussion if something here matters to you, or if something
is missing.

## 1.3: who reads, and more databases

- **Sign-in** with Microsoft Entra ID or Google (Streamlit's `st.login`), and per-report rights: a report can be
  limited to app roles, groups, emails or domains. A reader sees only the reports their identity allows.
- **More datasources**: Snowflake, Oracle, MariaDB/MySQL and SQLite, each a small dialect class next to DuckDB and
  PostgreSQL.

## 1.4: which rows, and who saw them

- **Reader identity in the run log**: each statement records the signed-in reader and the report and view they
  used, to answer "who ran what, when".
- **Row-level security**: the reader's identity (email, groups, roles, domain) bound as SQL parameters, such as
  `where region in (:reader_regions)`, with the mapping rules in `access.yml`. Never written into SQL text, and
  refused on a board without sign-in.
- **Docker image**, published with each release: a non-root user, a health check, and the reports, datasources
  and secrets mounted from outside.

## After that

- **CI on real databases**: PostgreSQL and MariaDB as CI services, Oracle in a container, and a tested matrix of
  DuckDB versions, so that every database the README lists is backed by a test that runs.
- **A docs site**: a quickstart, concepts, how-to guides and a reference generated from the report schema, with the
  README cut down to a landing page.
- **Dashboard parity**: graphs and maps in dashboard cells, a cell's filters shown on the cell, legends that fit,
  and a date picker shared by the cells.

## Not planned

- A drag-and-drop report editor: reports are files someone writes, reviews and versions. The dev app drafts them.
- Alerting on thresholds: other tools do it well.

Released versions and their notes: [Releases](https://github.com/JeanMichelDurand/yamlboard/releases).
