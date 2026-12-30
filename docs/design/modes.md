# One product, three modes

Status: accepted, 2026-12-24. Nothing here is built yet, except where it says "today".

yamlboard began as a tool with nothing to install around it: files in, a board out, no storage. That stays, and it is
what makes it easy to try and to use for exploration. Some companies need more: reports that come back as each person
left them, dashboards of their own, sharing, many readers at once. They get it from the same package, by turning
storage on.

| | Lite | Light (default) | Full |
|---|---|---|---|
| Starts with | A web page | `yamlboard run DIR` | `yamlboard run DIR --store URL` |
| Runs on | The reader's browser | One process | One or more replicas |
| Storage | None | None | A PostgreSQL database ([design](storage.md)) |
| A report reopens as it was left | No | Today: in the same browser | On any machine, per user |
| Dashboards | None | Files, the same for everyone | Files, plus personal and shared ones |
| Who may do what | Whoever has the file | Rights per report (`access.yml`) | The same, plus profiles: admin, editor, reader |
| Alerts written in a report | No | Yes ([design](alerts.md)) | Yes |
| Alerts a reader sets, dashboards shared by email | No | No | Yes |

## Rules

1. **Storage is never required.** Lite and light keep working with no database, and no existing feature moves to full.
2. **Reports are files in Git by default, in every mode.** The store holds what people do with them: state, dashboards,
   subscriptions. It never holds credentials or results, nor, until 1.16, a report's SQL. From 1.16, a company can choose to
   keep its reports in a database it already has. Nothing requires it.
3. **One code base.** The pages ask a store for a reader's state; lite and light answer from the browser or the files.
   No fork, no paid edition.
4. **A stored view gives no right.** It is checked against the report and the reader's rights each time it opens, as a
   saved view file is today.
5. **Losing the store loses comfort, not reports.** The board still opens the reports without it. A board that keeps its
   reports in a database depends on that database: a command copies them to files.

## Chart engine

Charts are drawn with Vega-Lite (Altair) today, not Plotly. Companies that standardised on Plotly need to keep it, so
the board gets a second engine, chosen for the whole board: `charts: plotly`. A report's YAML does not change.

The Plotly engine is ready when every chart type, the combos, the reader's colours, the click to filter and the
dashboards work with it. A gap is listed in the documentation, never drawn with the other engine in silence.

## Embedding

| Where | How | What we know (checked 2026-12-24) |
|---|---|---|
| Angular, or any web application | An iframe without the board's own menus. The host application signs a short-lived token that says who the reader is; the board checks it and applies `access.yml` and row-level security | Streamlit's sign-in cookie is not sent in an iframe from another site ([Streamlit #15634](https://github.com/streamlit/streamlit/pull/15634)), so the board's own sign-in cannot be relied on there |
| Databricks Apps | The board as a Streamlit app, with the reader's identity passed on by Databricks | The reader's token comes in a request header ([docs](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/auth)) |
| Streamlit in Snowflake | The board on the container runtime | Our custom components work there, but not in the warehouse runtime; scripts from other sites are blocked, so the map's library must ship in the package ([docs](https://docs.snowflake.com/en/developer-guide/streamlit/limitations)) |
| Snowflake Native App | After Streamlit in Snowflake, with fewer features | Custom components are not supported ([docs](https://docs.snowflake.com/en/developer-guide/native-apps/adding-streamlit)): no map, sortable table, state kept in the browser or drag and drop as they are built today |

None of these has been tried with yamlboard yet.

## Still to decide

- Which profile may share a dashboard with everyone: editors, or admins only.
- Whether a shared dashboard can be exported to a file and reviewed in Git (proposed: yes).
- How long an unused state is kept.
