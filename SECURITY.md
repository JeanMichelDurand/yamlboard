# Security policy

## Supported versions

Security fixes go into the latest minor release, published as a new patch version. Older ones get none: upgrade with
`pip install -U yamlboard`.

## Reporting a vulnerability

Please do not open a public issue. Report it privately through GitHub:
[Security, Report a vulnerability](https://github.com/JeanMichelDurand/yamlboard/security/advisories/new).

Say what an attacker can do, the version, and the steps or the report YAML that show it. Once a fix is released, the
advisory is published with credit to you, unless you prefer otherwise.

The same form takes [code of conduct](CODE_OF_CONDUCT.md) reports.

## What counts

yamlboard's promise is that a reader can do only what a report's YAML allows. These are in scope:

- SQL injection, or any reader input that ends up in SQL text instead of a bound parameter.
- A reader getting a filter, grouping, aggregate or column that the report does not allow, through the UI, the URL
  or a saved view.
- With sign-in (`access.yml`): a reader getting in without signing in, or seeing a report, a dashboard cell or rows
  that their rights or the report's row-level security do not give them.
- The board running a statement that is not rolled back.
- `yamlboard fetch` reading or writing outside the paths it was given.
- Credentials from `datasources.yml` or `${VAR}` substitution reaching a reader, a log or the browser.

Out of scope, by design:

- The **dev app** (`yamlboard dev`) runs any SQL typed into it and reads the machine's files: it is a tool for the
  report writer, listens on `localhost` by default, and is not meant to be exposed to readers.
- The report's own SQL runs as written: it comes from the YAML file, which the deployer controls. Connect with a
  read-only account ([Datasources](docs/concepts/datasources.md)).
- **yamlboard lite** runs entirely in the reader's browser, on files the reader opens.

How to deploy the board safely, and what it does and does not protect: the
[security guide](docs/concepts/security.md).
