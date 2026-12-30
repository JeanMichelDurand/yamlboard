"""``yamlboard init``: a new project that runs at once. One report on sample data, ``datasources.yml``, sign-in
examples that are off until filled in, a CI workflow, a Dockerfile and a compose file.

The project folder is the reports folder, so ``yamlboard run FOLDER`` shows it. Every ``*.yml`` of a reports folder
is read as a report: what is not one is in a hidden folder (``.github/``, ``.docker/``, ``.streamlit/``) or ends in
``.example``.

Standard library only.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path

from yamlboard import __version__, assistant

SAMPLE = """\
# A report: a SQL query and, per column of its result, what a reader may do with it. This one makes its rows up, so
# that it runs with no database. Put your own query in `sql`, and your database in datasources.yml.
id: orders
title: Orders
description: Sample orders of the last 90 days, made up by the query itself
parameters:
  - {name: start, label: From, type: date}
  - {name: end, label: To, type: date}
ranges:
  - {start: start, end: end, field: order_date}   # the period is applied to order_date
rules:                          # a period of 100 days at most: the board then opens on the last three months
  - {param: start, other: end, rule: max_days, value: 100}
sql: |
  select cast(i + 1 as integer) as order_id,
         current_date - cast(i % 90 as integer) as order_date,
         case i % 4 when 0 then 'North' when 1 then 'South' when 2 then 'East' else 'West' end as region,
         case i % 3 when 0 then 'Book' when 1 then 'Desk' else 'Lamp' end as product,
         cast(20 + (i * 37) % 180 as integer) as amount
  from range(0, 600) t(i)
result_columns:
  - {name: order_id, label: Order, type: integer}
  - {name: order_date, label: Date, type: date, filterable: true, groupable_rows: true, grains: [day, week, month]}
  - {name: region, label: Region, filterable: true, groupable: true}
  - {name: product, label: Product, filterable: true, groupable: true}
  - {name: amount, label: Amount, type: integer, measures: [sum, avg]}
tests:                          # `yamlboard test` runs them
  - not_null: [order_id, order_date, region, amount]
  - unique: [order_id]
view:
  chart: column-stacked
  rows: [order_date]
  columns: [region]
  measures: [{field: amount, aggregation: sum}]
  grains: {order_date: week}
"""

DATASOURCES = """\
# The databases the reports run on, by name; a report without `datasource` runs on `default`. Passwords come from the
# environment (${VAR}), never written here. Read-only logins are enough.
default: "duckdb:///:memory:"
# default: "postgresql+psycopg://reporting:${PGPASSWORD}@db.internal/shop"   # pip install "yamlboard[postgres]"
"""

ACCESS = """\
# Sign-in, off while this file is named access.yml.example. To turn it on:
#   1. copy it to access.yml and put your own domain and addresses;
#   2. copy .streamlit/secrets.toml.example to .streamlit/secrets.toml and fill it in (never commit that one);
#      start the board from this folder, `yamlboard run .`: secrets.toml is read from where `run` starts;
#   3. pip install "yamlboard[auth]", and give the Dockerfile's `run` the secrets (see .docker/compose.yaml).
# Every key: https://jeanmicheldurand.github.io/yamlboard/docs/concepts/sign-in/
providers:
  google: Google
allow:                       # who may open the board
  domains: [example.com]
rights:                      # a report with `rights: [finance]` is shown to these only
  finance:
    emails: [ana@example.com]
"""

SECRETS = """\
# Copy to .streamlit/secrets.toml, fill in, and start the board from the project folder (yamlboard run .). It holds secrets: .gitignore and .dockerignore leave it out.
[auth]
redirect_uri = "http://localhost:8501/oauth2callback"   # the board's address + /oauth2callback
cookie_secret = ""     # python -c "import secrets; print(secrets.token_hex(32))"

[auth.google]
client_id = ""
client_secret = ""
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
"""

WORKFLOW = """\
# Every report loads, runs on its database and passes its data tests, on each pull request. This folder must be the
# root of the repository. With your own database, give the job its password (env, from a secret) and add its driver
# to the install: https://jeanmicheldurand.github.io/yamlboard/docs/how-to/ci/
name: reports

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  reports:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: "3.13"
      # The version that wrote this file. A development version is not on PyPI: name a released one.
      - run: python -m pip install "yamlboard[auth]==__VERSION__"
      - run: yamlboard validate . --strict --format github
      - run: yamlboard check . --format github
      - run: yamlboard test . --format github
"""

DOCKERFILE = """\
# The board and these reports in one image. Build and run, from this folder:
#   docker compose --project-directory . -f .docker/compose.yaml up --build
# Or without Compose, for this machine only:
#   docker build -t reports . && docker run -p 127.0.0.1:8501:8501 reports
# `-p 8501:8501` opens the board to the network, without sign-in until access.yml turns it on.
FROM python:3.13-slim

# The version that wrote this file. A development version is not on PyPI: name a released one.
# Add your database's driver, for instance "yamlboard[auth,postgres]==__VERSION__".
RUN pip install --no-cache-dir "yamlboard[auth]==__VERSION__"

# Not root. The run log goes to /app/logs, and sign-in reads /app/.streamlit/secrets.toml.
RUN useradd --uid 10001 --create-home yamlboard && mkdir -p /app/logs /app/.streamlit && chown yamlboard /app/logs
COPY . /reports
WORKDIR /app
USER yamlboard
ENV STREAMLIT_SERVER_HEADLESS=true STREAMLIT_SERVER_FILE_WATCHER_TYPE=none
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \\
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)"
CMD ["yamlboard", "run", "/reports", "--server.address=0.0.0.0", "--server.port=8501"]
"""

COMPOSE = """\
# From the project folder: docker compose --project-directory . -f .docker/compose.yaml up --build
# `--project-directory .` makes paths start there, reads its .env and names the Compose project after the folder.
# A changed report needs --build again: the reports are copied into the image.
services:
  yamlboard:
    build: .
    ports:
      - "127.0.0.1:8501:8501"   # this machine only. Turn sign-in on (access.yml) before opening it to others
    # environment:
    #   PGPASSWORD: ${PGPASSWORD}
    volumes:
      - logs:/app/logs
      # - ./.streamlit/secrets.toml:/app/.streamlit/secrets.toml:ro    # with access.yml
    restart: unless-stopped
volumes:
  logs:
"""

GITIGNORE = """\
.streamlit/secrets.toml
.env
logs/
"""

DOCKERIGNORE = """\
# Nothing hidden goes into the image (.git, .env, .streamlit/secrets.toml), nor the logs.
.*
**/.*
logs
Dockerfile
"""

README = """\
# Reports

A [yamlboard](https://jeanmicheldurand.github.io/yamlboard/docs/) project: this folder holds the reports.

    yamlboard check .     # each report runs on its database
    yamlboard run .       # the board, on http://localhost:8501
    yamlboard run . --edit    # the same, on this machine only, to edit reports and dashboards in the browser

| File | What it is |
|---|---|
| `orders.yml` | A report on made-up rows: a model for yours |
| `datasources.yml` | The databases |
| `access.yml.example`, `.streamlit/secrets.toml.example` | Sign-in, off until you fill them in |
| `.github/workflows/reports.yml` | CI: validate, check and test |
| `Dockerfile`, `.docker/compose.yaml` | The board as a container |
"""

FILES = {
    "orders.yml": SAMPLE,
    "datasources.yml": DATASOURCES,
    "access.yml.example": ACCESS,
    ".streamlit/secrets.toml.example": SECRETS,
    ".github/workflows/reports.yml": WORKFLOW,
    "Dockerfile": DOCKERFILE,
    ".docker/compose.yaml": COMPOSE,
    ".gitignore": GITIGNORE,
    ".dockerignore": DOCKERIGNORE,
    "README.md": README,
}


# What a new repository may already hold: left as it is, and listed. Any other file of the project stops ``init``.
KEPT = ("README.md", ".gitignore", "LICENSE", ".git")


def _compose(text: str, root: Path) -> str:
    """Compose names a project after its folder, from its a-z, 0-9, _ and - only; with none it refuses to start."""
    if re.sub(r"^[_-]+", "", re.sub(r"[^a-z0-9_-]", "", root.resolve().name.lower())):
        return text
    return text.replace("services:\n", "name: reports   # the folder's name has no letter or digit Compose keeps\nservices:\n")


def _quoted(folder: str) -> str:
    """``folder`` as typed after a command, in this platform's shell."""
    path = str(Path(folder))
    if path.startswith("-"):  # not an option
        path = f".{os.sep}{path}"
    if os.name != "nt":
        return shlex.quote(path)
    if all(c.isalnum() or c in "\\/:._-" for c in path):
        return path
    # PowerShell expands `$` and the backtick between double quotes; cmd knows no other quotes.
    return "'" + path.replace("'", "''") + "'" if "$" in path or "`" in path else f'"{path}"'


def _say(text: str, stream=None) -> None:
    """``print`` that cannot fail: a name the console cannot write is escaped, a closed pipe is let be."""
    stream = stream or sys.stdout
    try:
        try:
            print(text, file=stream)
        except UnicodeError:
            encoding = getattr(stream, "encoding", None) or "ascii"
            print(text.encode(encoding, "backslashreplace").decode(encoding), file=stream)
    except (OSError, ValueError):
        pass


def _write(root: Path, names: list[str]) -> None:
    """Every file, or none: on any failure, what this call made is removed, and only that."""
    made: list[Path] = []  # files and folders, in the order they were made
    try:
        for name in names:
            path = root / name
            for parent in reversed(path.parents):
                if not os.path.lexists(parent):
                    parent.mkdir()
                    made.append(parent)
            with open(path, "x", encoding="utf-8", newline="\n") as f:  # "x": never over a file made meanwhile
                made.append(path)
                text = FILES[name].replace("__VERSION__", __version__)
                f.write(_compose(text, root) if name == ".docker/compose.yaml" else text)
    except BaseException:  # Ctrl+C as well
        left = []
        for path in reversed(made):
            try:
                path.rmdir() if path.is_dir() else path.unlink()
            except OSError:
                left.append(path)
        _say("yamlboard init: failed; what it had made was removed"
             + (f", except {', '.join(map(str, left))}" if left else ""), sys.stderr)
        raise


def init(folder: str, tools: Sequence[str] = ()) -> int:
    """Write the project into ``folder``, made if need be, then the instructions of the AI assistants ``tools``
    (``assistant.py``). Nothing is written when one of its files exists, a ``KEPT`` one aside."""
    root = Path(folder)
    kept = [name for name in KEPT if os.path.lexists(root / name)]
    names = [name for name in FILES if name not in kept]
    taken = [name for name in names if os.path.lexists(root / name)]
    # A file where a folder goes: found before anything is written.
    blocked = sorted({str(p) for name in names for p in (root / name).parents if os.path.lexists(p) and not p.is_dir()})
    assistants = assistant.blocked(root, tools)
    if taken or blocked or assistants:
        for name in taken:
            _say(f"exists  {root / name}", sys.stderr)
        for path in blocked:
            _say(f"not a folder  {path}", sys.stderr)
        for said in assistants:
            _say(said, sys.stderr)
        _say("yamlboard init: nothing written: it never overwrites a file. Name an empty folder.", sys.stderr)
        return 1
    try:
        _write(root, names)
    except OSError as e:
        _say(f"yamlboard init: {e}", sys.stderr)
        return 1
    for name in names:
        _say(f"wrote   {root / name}")
    for name in kept:
        _say(f"kept    {root / name}")
    if ".gitignore" in kept:
        try:
            have = (root / ".gitignore").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            have = []
        lines = GITIGNORE.splitlines()
        if not any(line.startswith("!") for line in have):  # a `!` line can bring back a file a line above ignores
            lines = [line for line in lines if line not in have]
        if lines:
            _say("\nAdd at the end of your .gitignore, so that no secret is committed:\n"
                 + "\n".join(f"  {line}" for line in lines))
    if tools and assistant.write(root, tools):
        _say("\nyamlboard init: the project is written, the assistant's instructions are not all. Then run:\n"
             f"  yamlboard assistant {_quoted(folder)} {' '.join(f'--for {t}' for t in dict.fromkeys(tools))}", sys.stderr)
        return 1
    _say("\nTo write reports with an AI assistant, start it in this folder"
         + ("." if tools else f", after:\n  yamlboard assistant {_quoted(folder)} --for claude   # or another: --help"))
    _say(f"\nNext:\n  yamlboard check {_quoted(folder)}\n  yamlboard run {_quoted(folder)}")
    return 0
