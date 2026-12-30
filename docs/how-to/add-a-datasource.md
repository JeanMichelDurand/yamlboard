---
title: "Add a datasource"
description: "Add a database to a yamlboard folder from the screen, field by field, and test the connection. The password stays in a variable or a file."
---

# Add a datasource

A datasource is a database that reports read. Its address is a line of `datasources.yml`, in the reports folder. You can
write that line by hand, or fill in a form.

```bash
yamlboard run reports --edit
```

1. Press *Datasources*, in the sidebar of the Reports page. The databases of the folder are listed, each with a test.
2. Under *Add a datasource*, choose the database and give it a name. A report uses that name after `datasource:`.
3. Fill in the fields. Those with a `*` are needed.
4. Say where the password is: see below.
5. Press *Test the connection*, then *Save*. The line is added at the end of `datasources.yml`, or the file is made.

*Save* never changes a datasource that is there. A name in use is refused, and if the same connection is there under
another name, the form says which.

In `yamlboard dev`, *Fill in the fields*, in the sidebar, opens the same form. The connection is then opened.

## The password

The form does not ask for the password. It asks where it is, and says whether it finds one, never what it is.

| Where | What to do |
|---|---|
| In an environment variable | Give the variable's name. If it is not set, the form shows the line to type. Stop yamlboard, type the line, and start it again from the same window. In the password, write `%40` for `@`, `%2F` for `/`, `%3A` for `:` and `%25` for `%` |
| In a file | Give the whole path of a file that holds the password and nothing else, written as it is. No restart is needed. Keep it out of the reports folder, and let only your account read it |
| There is none | The database asks for none |

A line typed in a terminal can stay in its history. A file avoids that.

If a field looks like it holds a password, the form refuses it. It does not repeat what you typed.

## The test

The test opens one connection, runs a query that reads no table, and closes the connection. The form waits 10
seconds at most. When it fails, you see the driver's own reason, with the password taken out.

A database whose driver is not installed is named with the command that installs it. You can save it, and test it once
the driver is there.

## Who can use it

Only whoever runs `yamlboard run --edit` or `yamlboard dev`: both listen on this machine only by default, and `--edit`
does not start on a folder with `access.yml`. The readers of a board have no form and no test.

## What is written by hand

- REST, GraphQL and the other APIs: see [Read a REST API](rest-api.md).
- Another way to sign in than a user and a password, and the options of a driver: see the page of your database.
- `cache` and `timeout`: see [Cache](cache.md) and [Limit how long a query runs](query-timeout.md).
- With `--datasources FILE` outside the reports folder, the board writes nothing: the form shows the line to add.
