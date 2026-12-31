---
title: "History of a report"
description: "See on a yamlboard report's page who changed it, when and why, from the Git history of its folder: yamlboard run --history."
---

# History of a report

```bash
yamlboard run reports --history
```

*History*, beside a report's title, lists the changes to the report: what was done, why, who did it and when. It answers "why
did this number change?" without opening Git.

It comes from the commits of the folder's Git repository, the newest first, 50 at most. So a good commit message helps your
readers too.

## Who sees it

- With `--history`, everyone who can open the report. **They read the names of the authors and the messages of the commits**, which
  were written for your team: look at a few before you turn it on. A message can name a report that this reader may not open. Email
  addresses are left out, and so is any word with an `@` inside.
- With [`--edit`](edit-reports.md), it is always there.
- A page inside [another application](embed.md) never shows it.

## What it shows

- The changes to the report's own file. A change to a [snippet](snippets.md) it uses, or to its data, is not listed.
- A report whose file was renamed keeps its history, as long as its `id` stays the same.
- A report that was copied from another starts its own history: the messages of the other one are not shown.
- A version whose `id` cannot be read, because of a mistake in the YAML, is listed when an older version has the report's `id`.
- A change that is not committed yet is mentioned, not described.

## What it needs

- The `git` command on the machine of the board. The Docker image does not have it.
- The folder inside a Git repository, with its history. A shallow copy (`git clone --depth 1`, the default of many CI and
  synchronising tools) holds the last commit only: the page then says that older changes are missing.

There is no button when the command or the repository is missing.

## On a deployed copy

A board on a [deployed copy](deploy.md) needs neither Git nor a repository: `yamlboard deploy` puts the history in the copy.
`yamlboard run ADDRESS --history` shows it, with some differences:

- 20 changes at most, those of the commit that was deployed;
- the first line of each message only, not the rest of it.

## When it cannot be read

If the page says that the history cannot be read, the board's log has Git's answer. The usual one is *dubious ownership*: the
folder belongs to another account than the board's. If you trust the folder, run this as the board's account:

```bash
git config --global --add safe.directory /path/to/the/repository
```
