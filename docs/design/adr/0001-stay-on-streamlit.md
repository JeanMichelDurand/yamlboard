# 1. Stay on Streamlit

Date: 2026-12-30

| | Status |
|---|---|
| Stay on Streamlit now, with its memory collection after each click off by default | **Accepted**, in 1.12.0 |
| Try an Angular page over the Python core | **Proposed, not decided** |
| Go, if a compiled language is ever required | **Proposed, not decided** |

## Context

Should yamlboard move from Streamlit to a compiled backend with an Angular front end? The question was analysed on 1.11.0:
[Leaving Streamlit](../leaving-streamlit.md) has the figures, the drivers of each language, and the limits of the work.

- Most of the limit on readers was one Streamlit setting, `runner.postScriptGC`: a full memory collection after each click, while every
  other reader waits. It took 62% of the server's Python time.
- For one cached answer, the board takes 47 ms of CPU with the setting off, a bare HTTP API on the same Python core 1.4 ms, and one
  in Go 0.09 ms. When a query of 1 million rows really runs in DuckDB, Python takes 62 ms and Go 51. The two APIs were prototypes, without sign-in or rights.
- The query builder, the rights and the drivers do not import Streamlit. About 20% of the code is screens.

## Decision

Keep Streamlit, and turn that setting off by default. Whoever sets it keeps their choice. On 1.12.0, one replica on one CPU holds
[100 readers](../../reference/load.md) who each change the chart every 10 seconds, with results in the cache.

## Alternatives

| | Why not now |
|---|---|
| **Python core, HTTP API, Angular** | About 20 pieces of work, an API to secure, and two interfaces for a time. The next step if one is needed: the core and its security rules are kept |
| **Compiled backend and Angular, step by step** | About 37 pieces. Little gain over the line above, since the database's time stays; the rights and the SQL would be written twice and must give the same rows |
| **Full rewrite as 2.0** | The same work with nothing for users until the end, and a break of the 1.x promise |

## Consequences

- No migration for users: files, commands, links and storage stay as they are.
- The board takes a little more memory: 16 to 24 MiB in runs of an hour. It levels off: over five hours and 128,837
  clicks, the last three hours stayed within 14 MiB.
- What comes from Streamlit stays: the page is drawn again at each click, a reader is tied to one replica, and the look and some
  accessibility limits are Streamlit's.
- The setting belongs to Streamlit, which may rename it: a test holds it.

## What reopens it

- **Towards Angular over the Python core:** an application needs reports as a component, where the
  [frame](../embedding.md) is not enough; an accessibility fault inside Streamlit that a user cannot accept; or a replica that must hold
  more than about 15 clicks a second.
- **Towards a compiled backend:** a refusal of Python on the server, in writing; or the step above is live, and Python itself, not the
  database, takes more than half of the CPU.

The first step would be a trial, not a release: one report page, read-only, with sign-in, row-level security and one chart. It goes on
only if the API passes the existing row-level security cases, a click takes under 0.1 s plus the query, and a target user prefers it.
