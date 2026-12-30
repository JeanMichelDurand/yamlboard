---
title: "Start a project with yamlboard init"
description: "yamlboard init writes a ready project: a report on sample data, datasources.yml, a sign-in example, a CI workflow, a Dockerfile and a compose file."
---

# Start a project

```bash
yamlboard init reports        # or no folder: here
yamlboard check reports
yamlboard run reports
```

`init` asks nothing. The folder it writes is the reports folder, and runs at once on made-up rows:

| File | What it is |
|---|---|
| `orders.yml` | A report on sample data, with data tests: the model for yours |
| `datasources.yml` | The databases; the sample needs none (in-memory DuckDB) |
| `access.yml.example` | [Sign-in and rights](../concepts/sign-in.md), off under this name |
| `.streamlit/secrets.toml.example` | The sign-in provider's keys, empty |
| `.github/workflows/reports.yml` | CI: `validate`, `check` and `test` on each pull request |
| `Dockerfile`, `.dockerignore` | The board and the reports in one image |
| `.docker/compose.yaml` | Runs that image on port 8501 of this machine only |
| `.gitignore`, `README.md` | |

It never overwrites a file, nor writes through a link that leads out of the folder: it names what is in the way, writes nothing and exits 1. There is no `--force`.
What a new repository already holds (`README.md`, `.gitignore`, `LICENSE`, `.git`) is kept as it is and listed, with
the lines to add to your `.gitignore`. If writing fails partway, what `init` had made is removed.
It writes no password or key.

Every `*.yml` of a reports folder is read as a report, so the compose and CI files are in hidden folders. For the same
reason, do not put another YAML file at the top of the folder.

## The next steps

- **An AI assistant.** `yamlboard init reports --for claude`, or later `yamlboard assistant reports --for claude`, adds the instructions
  your assistant needs to write reports. Start it in that folder: see [Write reports with an AI assistant](ai-assistants.md).
- **Your database.** Set `default` in `datasources.yml`, with the password as `${VAR}`, and install its driver (such
  as `yamlboard[postgres]`), in the Dockerfile and the CI file too. In the CI job, give the variable from a secret, and
  use a read-only login: see [reports in CI](ci.md) before you give a job a password.
- **CI.** The folder must be the root of its repository: GitHub reads workflows there only.
- **Docker.** From the folder, `docker compose --project-directory . -f .docker/compose.yaml up --build`: the flag
  names the Compose project after the folder and reads its `.env`. The reports are copied into the image: build again
  after a change. Without Compose, `docker run -p 127.0.0.1:8501:8501` keeps the board on this machine;
  `-p 8501:8501` opens it to the network, without sign-in. See [Run in Docker](docker.md).
- **Sign-in.** Copy the two examples without `.example`, fill them in, uncomment the secrets' line of
  `.docker/compose.yaml`, and only then open the port to other machines. Without Docker, start the board from the
  project folder (`yamlboard run .`): `secrets.toml` is read from where `run` starts. The image installs `yamlboard[auth]`.

The CI file and the Dockerfile install the version of yamlboard that wrote them, from PyPI; a development version is not there: name a released one.
