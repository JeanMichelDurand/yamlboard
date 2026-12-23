---
title: "yamlboard and Evidence"
description: "Evidence builds a static site from Markdown pages with SQL; yamlboard serves interactive SQL reports declared in YAML. How they differ and when to choose which."
---

# yamlboard and Evidence

[Evidence](https://docs.evidence.dev/) is, in its docs' words, "an MIT-licensed framework for building data apps from SQL
and Markdown" ([source](https://github.com/evidence-dev/evidence)). A page is Markdown with embedded SQL and components, and the project
[builds to a static site](https://docs.evidence.dev/) you can self-host. Its
[deployment guide](https://docs.evidence.dev/deployment/overview) names Docker and several hosting platforms.

| | yamlboard | Evidence |
|---|---|---|
| What you write | A YAML report: SQL, and a permission per column | Markdown pages with SQL and components |
| What readers get | A board where they choose the filters, groups, grain and measures, within what the YAML allows | Pages laid out by the author |
| Output | A running board over the database | A site built from the pages ([docs](https://docs.evidence.dev/)) |
| Licence | MIT | MIT for Evidence Core, per its [docs](https://docs.evidence.dev/) |

## Choose Evidence when

- You write the analysis as a narrative: text, charts and tables in a layout you control, published as a site.
- Readers need to read the result, not to explore it.

## Choose yamlboard when

- Readers need to slice the data themselves: pick a period, filter, group, split, switch between a chart, a pivot and
  a table, download the result.
- The set of things a reader may do must be written down and checked, per report and per column.
- Readers must sign in and see only their rows ([row-level security](../concepts/row-level-security.md)).

The two can sit side by side: an Evidence page for the monthly review, a yamlboard report to dig into it.
