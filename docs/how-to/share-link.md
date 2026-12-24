---
title: "Share a report from yamlboard lite"
description: "The Share button of yamlboard lite writes a link that holds the report's YAML and its filters: no server, no data."
---

# Share a report from yamlboard lite

On the Report page of [yamlboard lite](../concepts/lite.md), **Share** shows a link that reopens the report you see:
its YAML and its filters, periods and parameters. Paste it in a message, a ticket or a README.

The link is the page address with `?share=...`: the YAML and the filters are compressed and written in base64url.
Nothing goes to a server, and nobody stores it.

## What is in the link, and what is not

- **In it:** the report's YAML text, and the filters, periods and parameters set on the page.
- **Not in it:** the data. A CSV, a workbook or a database you opened stays in your browser tab. Whoever opens the
  link sees the report and a prompt to open the same file in the sidebar; the report runs once they do.

## Opening a link

The report opens on the Report page with its filters set. A filter the report no longer allows is left out, with a
note. A link cut short when it was copied, or made by a later version, shows what is wrong and opens nothing.

Read the SQL before you open a file to run a report you were sent: it runs in your browser on that file.

## Length

A report with a long YAML makes a long link. Past about 8 KB the page warns: chat tools and mail clients may cut such a
link. Send the YAML file instead (**Download**); the other person opens it in the sidebar.
