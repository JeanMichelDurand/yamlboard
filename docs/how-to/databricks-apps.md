---
title: "Databricks Apps: run the board there"
description: "Host the yamlboard board in Databricks Apps: app.yaml, requirements.txt, the SQL warehouse's token, who can open it, and what does not work there."
---

# Run as a Databricks App

!!! warning "Everyone who can open the app sees every report"
    yamlboard does not read who they are there: `rights` hide nothing. Restrict who may open the app, on Databricks
    ([Sign-in and rights](#sign-in-and-rights)).

!!! warning "Never run on Databricks"
    This page is written from Databricks' documentation, read in December 2026. The start command, the port and the
    headers were tried on a Linux machine with made-up values, never in a workspace. Report what you find on
    [GitHub](https://github.com/JeanMichelDurand/yamlboard/issues).

[Databricks Apps](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/key-concepts) runs a Python web app in your
workspace, behind Databricks' own sign-in.

## The files

```
my-board/
  app.yaml
  requirements.txt
  reports/
    datasources.yml
    sales.yml
```

`app.yaml`, with your app's address in the last option:

```yaml
command:
  - yamlboard
  - run
  - reports
  - --server.address=0.0.0.0
  - --server.port=$DATABRICKS_APP_PORT
  - --server.headless=true
  - --browser.serverAddress=my-board-1234567890123456.aws.databricksapps.com
env:
  - name: YAMLBOARD_LOG_DIR
    value: "-"
  - name: DATABRICKS_TOKEN
    valueFrom: warehouse-token
```

- The app must listen on `0.0.0.0`, on the port of `DATABRICKS_APP_PORT`
  ([best practices](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/best-practices)). It is the one variable that
  Databricks replaces in `command`, which no shell reads
  ([app.yaml](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/app-runtime)).
- `--browser.serverAddress` is the app's host name, without `https://`. Streamlit refuses a browser whose address is not the
  one it is called by, and the page stays empty. You need the option if Databricks' proxy changes the `Host` header; it
  does no harm otherwise. You know the address once the app is created: deploy again with it.
- `YAMLBOARD_LOG_DIR: "-"` sends the [run log](run-log.md#in-a-container-standard-output-only) to the app's own logs.

`requirements.txt`, better with the version you tested (`yamlboard[databricks]==…`):

```
yamlboard[databricks]
```

Databricks installs it on [Python 3.11](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/system-env), which
yamlboard supports. It must also replace the older Streamlit that is
[already there](https://learn.microsoft.com/en-us/azure/databricks/dev-tools/databricks-apps/dependencies).

## The connection to the warehouse

```yaml
# reports/datasources.yml
dbx: "databricks://token:${DATABRICKS_TOKEN}@adb-1234567890123456.7.azuredatabricks.net?http_path=/sql/1.0/warehouses/abcdef1234567890&catalog=sales&schema=reporting"
```

Keep the token in a Databricks secret, add it to the app as a
[secret resource](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/secrets) with the key `warehouse-token`, and
`valueFrom` puts it in the variable. Use the token of a service principal that can only read the reports' tables
([Databricks SQL](databricks.md)): every reader's query runs as that one account.

Databricks also gives the app a service principal of its own, through `DATABRICKS_CLIENT_ID` and a secret
([authorization](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/auth)). yamlboard cannot use it: a datasource's
URL takes a token, not that pair.

## Sign-in and rights

Databricks signs people in before they reach the app. Who may open it is the app's
[permission](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/permissions) *Can use*: give it to the people who may see
**all** the reports. For two audiences, make two apps, each with its own folder.

Databricks sends the reader's email and name in
[headers](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/http-headers) (`X-Forwarded-Email` and others). **yamlboard
ignores them**: a header is only text, which anyone who reaches the port without going through the proxy can write. What could replace it is
[designed, not built](https://github.com/JeanMichelDurand/yamlboard/blob/main/docs/design/platform-identity.md).
So, without `access.yml`:

- `rights` in a report hide nothing, and the sidebar says so;
- a report with [row-level security](../concepts/row-level-security.md) is not offered;
- the run log names no reader.

With `access.yml`, readers would sign in a second time with [your provider](../concepts/sign-in.md), whose redirect address is the
app's. It needs `yamlboard[databricks,auth]` and a `.streamlit/secrets.toml` that holds secrets among the app's files. Nobody has
tried it behind Databricks' proxy.

## What does not work there

- **Queries as the reader.** Databricks can pass the reader's own token to an app; yamlboard does not use it.
- **Dashboards saved on the board.** The command above has no storage and no `--edit`, so there is no *Save*: readers download the
  dashboard's file, and you put it in your repository with the reports.
- **System packages.** An app [cannot install any](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/best-practices), so no
  SQL Server datasource, which needs Microsoft's ODBC driver.
- **Much memory.** An app has [2 CPUs and 6 GB](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/system-env) by default.
  Queries run in the warehouse, but the reports that [join datasources](join-datasources.md) load their rows in the app.

## Try the command first

On your machine, from `my-board/`, with the token in the environment. Keep `127.0.0.1` here: with `0.0.0.0`, which is for behind
Databricks' proxy, anyone on your network could read every report without signing in.

```bash
YAMLBOARD_LOG_DIR=- yamlboard run reports --server.address=127.0.0.1 --server.port=8000 --server.headless=true
curl http://localhost:8000/_stcore/health      # ok
```
