---
title: "AI assistants: have them write your reports"
description: "Give Claude Code, Codex, GitHub Copilot, Kiro, Snowflake CoCo or Databricks Genie Code the instructions to install yamlboard, write reports and dashboards, and move them from another BI tool."
---

# Write reports with an AI assistant

yamlboard comes with instructions for AI assistants: how to install it, connect a database, write a report and a dashboard, check
them, and move from another BI tool. One command puts them where your assistant looks:

```bash
pip install yamlboard
yamlboard assistant --for claude        # in the folder where you start your assistant
```

Commit the files, so that your team has them. Then ask, in your own words:

- *Install yamlboard here and make a report on my orders table.*
- *Add a dashboard with the sales of the month, by region and by product.*
- *Move this Metabase question to yamlboard, and check that the figures are the same.* The guides it follows are also
  [yours to read](migrate.md): Power BI, Tableau, Superset, Dash and Streamlit apps have a page each.

## The command

| `--for` | Assistant | Folder it writes |
|---|---|---|
| `claude` | Claude Code | `.claude/skills/yamlboard/` |
| `codex` | OpenAI Codex | `.agents/skills/yamlboard/` |
| `copilot` | GitHub Copilot | `.github/skills/yamlboard/` |
| `kiro` | Kiro | `.kiro/skills/yamlboard/` |
| `coco` | Snowflake CoCo (Cortex Code), command line | `.cortex/skills/yamlboard/` |
| `coco-workspace` | CoCo in a Snowsight workspace, CoCo Desktop | `.snowflake/cortex/skills/yamlboard/` |
| `genie` | Databricks Genie Code | `.assistant/skills/yamlboard/` |

- Repeat `--for` for several assistants. The text is the same for all, in the open
  [Agent Skills](https://agentskills.io/specification) format.
- `yamlboard init my-reports --for claude` writes a new project and the instructions together, in `my-reports`: start your assistant there.
- **A file you changed is kept**, and named. Run the command again after an upgrade of yamlboard: it updates the files you did not change.
  It knows them from `.yamlboard.json`, beside them: commit that file too.
- It never reads nor writes an `AGENTS.md` or a `CLAUDE.md`.

For another assistant, write any of these folders, and tell it to read `yamlboard/SKILL.md` in it.

## What we know of each tool

Assistants change their folders often. This is where each one was read, in December 2026:

| Tool | Where the folder comes from | Tried by us |
|---|---|---|
| Claude Code | Its documentation, read | The text, yes: Claude was told to read it, then installed yamlboard, wrote reports and a dashboard, and moved a small Metabase |
| GitHub Copilot | Its documentation, read | No |
| Codex | Its source code, and the documentation of VS Code, read | No |
| Kiro | Search results of its documentation: **not confirmed** | No |
| CoCo | Search results of Snowflake's documentation, which names several folders: **not confirmed** | No |
| Genie Code | Search results of Databricks' documentation: **not confirmed** | No |

If your assistant does not find the instructions, look for *skills* in its documentation, move the folder `yamlboard` there, and
[tell us](https://github.com/JeanMichelDurand/yamlboard/issues).

## Claude Code

```bash
yamlboard assistant --for claude
```

Ask for a report, or type `/yamlboard` and what you want. It runs the commands itself, and asks you before it does.

## Codex

```bash
yamlboard assistant --for codex
```

Start Codex in the project. If its sandbox has no network, install yamlboard yourself first, and let it reach your database only if you
decide so.

## GitHub Copilot

```bash
yamlboard assistant --for copilot
```

In agent mode in your editor, or in its command line, it can run the checks. Its cloud agent works on a copy of the repository on
GitHub: it does not reach a database inside your network. It can still run `yamlboard validate reports --strict`; let your
[CI](ci.md) run `yamlboard check` on a staging database.

## Kiro

```bash
yamlboard assistant --for kiro
```

According to its documentation, an agent that you define yourself reads skills only if its `resources` name them
(`skill://.kiro/skills/**/SKILL.md`).

## Snowflake CoCo

```bash
yamlboard assistant --for coco              # the command line, on your machine
yamlboard assistant --for coco-workspace    # a Snowsight workspace, or CoCo Desktop
```

- **On your machine**, it can run shell commands, so the checks too.
- **In Snowsight**, upload the folder `.snowflake` to the workspace. We do not know that CoCo can run yamlboard there: count on it for
  the SQL and the files, and [check them elsewhere](#check-files-written-in-a-data-platform).
- The board connects to Snowflake as a [datasource](snowflake.md), with a role that can only read.

## Databricks Genie Code

```bash
yamlboard assistant --for genie
```

- According to search results of its documentation, Genie Code reads the skills of the Databricks workspace, not those of a repository. Upload the folder `.assistant` to `/Workspace` for
  everyone, or to `/Users/<your name>` for you alone. According to the same search results, it uses them in *Agent mode* only.
- We do not know that it can run yamlboard in the workspace: [check the files elsewhere](#check-files-written-in-a-data-platform).
- Genie Code CLI, which runs on your machine, is said to read another folder, `.agents/skills`: try `--for codex`. Not confirmed either.
- The board connects to Databricks as a [datasource](databricks.md), with an account that can only read.

## Check files written in a data platform

An assistant that cannot run commands cannot know that its files load. Do not trust it when it says they do. Keep the files in git, and:

- on a machine that has yamlboard, run:

    ```bash
    yamlboard validate reports --strict
    yamlboard check reports
    yamlboard test reports
    ```

- or let [CI](ci.md) run them on each pull request: `yamlboard init` writes such a workflow for GitHub.

Give the errors back to the assistant: they say what to change.

## How the assistant corrects itself

- **In JSON.** With `--format json`, `validate`, `check` and `test` name the file, the line, the key and what is allowed there. The
  instructions tell the assistant to use it: it corrects its draft without guessing. [What the JSON holds](../reference/answer-json.md): no value
  of your data, no secret.
- **With tools.** `yamlboard mcp` gives the same checks as tools, to an assistant that supports MCP servers: it lists the reports, reads
  the keys of a report file and checks a draft before it saves it. It runs a report on your database only if you allow it. [Set it up](mcp.md).

```bash
pip install "yamlboard[mcp]"
claude mcp add yamlboard -- yamlboard mcp reports      # Claude Code; the page has the file that other assistants read
```

Neither is needed: with the instructions alone, an assistant that has a shell reads the usual output.

## What to look at yourself

The checks find a file that does not load. They do not find a wrong figure. Before you share a report:

1. Read the SQL and the `description`: is this what *revenue* means in your company?
2. Compare one total with a figure you trust, over the same days.
3. Look at who can see it: `rights` and [row-level security](../concepts/row-level-security.md) are yours to decide.
4. Look for personal data in the columns.

The instructions tell the assistant to ask you when a definition is unclear, to keep passwords out of files, not to widen access, and
to leave commits to you. They are instructions, not a barrier: what protects your data is a **read-only database account**, and what your
assistant is allowed to run.

An assistant sends what it reads to its provider: your SQL, and rows when it runs a query. The JSON and the MCP server hold no rows, but an
assistant with a shell can still run a query of its own, and one that can run its own queries through the MCP server learns whether they run. Follow your company's rules on that.
