"""``yamlboard init``: a new project that runs at once. One report on sample data, ``datasources.yml``, sign-in
examples that are off until filled in, a CI workflow, a Dockerfile and a compose file.

The project folder is the reports folder, so ``yamlboard run FOLDER`` shows it. Every ``*.yml`` of a reports folder
is read as a report: what is not one is in a hidden folder (``.github/``, ``.docker/``, ``.streamlit/``) or ends in
``.example``.

Standard library only.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from yamlboard import __version__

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
# Copy to .streamlit/secrets.toml and fill in. It holds secrets: .gitignore and .dockerignore leave it out.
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
      - run: python -m pip install "yamlboard[auth]==__VERSION__"
      - run: yamlboard validate . --format github
      - run: yamlboard check . --format github
      - run: yamlboard test . --format github
"""

DOCKERFILE = """\
# The board and these reports in one image. Build and run: docker compose -f .docker/compose.yaml up --build
FROM python:3.13-slim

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
# docker compose -f .docker/compose.yaml up --build
# A changed report needs --build again: the reports are copied into the image.
services:
  yamlboard:
    build: ..
    ports:
      - "127.0.0.1:8501:8501"   # this machine only. Turn sign-in on (access.yml) before opening it to others
    # environment:
    #   PGPASSWORD: ${PGPASSWORD}
    volumes:
      - logs:/app/logs
      # - ../.streamlit/secrets.toml:/app/.streamlit/secrets.toml:ro    # with access.yml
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
logs
Dockerfile
"""

README = """\
# Reports

A [yamlboard](https://jeanmicheldurand.github.io/yamlboard/docs/) project: this folder holds the reports.

    yamlboard check .     # each report runs on its database
    yamlboard run .       # the board, on http://localhost:8501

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


def _quoted(path: str) -> str:
    """``path`` as typed after a command, in a Unix shell or in Windows's."""
    return f'"{path}"' if any(c in path for c in " &()'$;") else path


def init(folder: str) -> int:
    """Write the project into ``folder``, made if need be. Nothing is written when one of its files exists."""
    root = Path(folder)
    taken = [name for name in FILES if os.path.lexists(root / name)]
    # A file where a folder goes: found before anything is written.
    blocked = sorted({str(p) for name in FILES for p in (root / name).parents if os.path.lexists(p) and not p.is_dir()})
    if taken or blocked:
        for name in taken:
            print(f"exists  {root / name}", file=sys.stderr)
        for path in blocked:
            print(f"not a folder  {path}", file=sys.stderr)
        print("yamlboard init: nothing written: it never overwrites a file. Name an empty folder.", file=sys.stderr)
        return 1
    try:
        for name, text in FILES.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "x", encoding="utf-8", newline="\n") as f:  # "x": never over a file made meanwhile
                f.write(text.replace("__VERSION__", __version__))
            print(f"wrote   {path}")
    except OSError as e:
        print(f"yamlboard init: {e}", file=sys.stderr)
        return 1
    print(f"\nNext:\n  yamlboard check {_quoted(folder)}\n  yamlboard run {_quoted(folder)}")
    return 0
