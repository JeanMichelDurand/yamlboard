---
title: "Evidence and yamlboard compared"
description: "Evidence builds reports from Markdown pages with SQL, self-hosted or on its Studio; yamlboard serves interactive SQL reports declared in YAML. How they differ and when to choose which."
---

# yamlboard and Evidence

[Evidence](https://github.com/evidence-dev/evidence/blob/main/docs/index.mdx) builds reports from Markdown pages with SQL and components. It comes in two parts: **Evidence Core**, "an
MIT-licensed framework for building data apps from SQL and Markdown", and **Evidence Studio**, its hosted platform.

Read on 2026-12-30, in its public repository: each statement links the file it comes from. Tools change: check before you decide. Evidence has changed much: its docs now call the older version "Legacy". If you knew that one, read the [migration guide](https://github.com/evidence-dev/evidence/blob/main/docs/migration-guide.mdx).

| | yamlboard | Evidence |
|---|---|---|
| What you write | A YAML report: SQL, and a permission per column | [Markdown](https://github.com/evidence-dev/evidence/blob/main/docs/core-concepts/markdown.mdx) pages with SQL and [components](https://github.com/evidence-dev/evidence/blob/main/docs/core-concepts/components.mdx) |
| What a reader changes | Filters, groups, grain and measures, within what the YAML allows | The [inputs](https://github.com/evidence-dev/evidence/blob/main/docs/core-concepts/variables.mdx) the author puts on the page, such as a dropdown or a date grain |
| Hosting | Your own server, [Docker](../how-to/docker.md) or [Kubernetes](../how-to/kubernetes.md) | Evidence Studio, or [your own server](https://github.com/evidence-dev/evidence/blob/main/docs/self-host/index.mdx) with its Docker image |
| Sign-in on your own server | In the package: [Entra ID, Google or any OpenID Connect provider](../concepts/sign-in.md) | One shared password, or [a proxy that signs people in](https://github.com/evidence-dev/evidence/blob/main/docs/self-host/authentication.mdx) |
| Who sees what | [Rights per report](../concepts/sign-in.md) and [per row](../concepts/row-level-security.md) | [Per page](https://github.com/evidence-dev/evidence/blob/main/docs/features/page-level-access-control.mdx) and [per row](https://github.com/evidence-dev/evidence/blob/main/docs/features/row-level-security.mdx) in Studio only; on your own server, every reader sees [the same reports](https://github.com/evidence-dev/evidence/blob/main/docs/self-host/authentication.mdx) |
| Licence | MIT | MIT for Evidence Core; Studio is a hosted service |

## Choose Evidence when

- You write the analysis as a story: text, charts and tables in a layout you control.
- Readers need to read the result, not to explore it.
- You want a hosted service with an editor, scheduled reports and an AI agent.

## Choose yamlboard when

- Readers need to slice the data themselves: pick a period, filter, group, split, switch between a chart, a pivot and
  a table, download the result.
- What a reader may do must be written down and checked, per report and per column.
- Readers sign in and see only their rows, on your own server.

The two can sit side by side: an Evidence page for the monthly review, a yamlboard report to dig into it.
