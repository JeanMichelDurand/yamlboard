---
title: "Docker: run the board from an image"
description: "Run the yamlboard board from a container image for amd64 and arm64: mounts for reports, sign-in secrets and logs, a Compose file, health check and building the image."
---

# Run in Docker

An image of the board, for amd64 and arm64: `yamlboard run /reports` on port 8501, on every interface, as a user that
is not root (uid 10001), with the drivers of PostgreSQL, Snowflake, Oracle, MariaDB, ClickHouse and Trino, `auth`, `ssh` and `plotly`.
The Databricks, BigQuery, Redshift and SQL Server drivers are left out (SQL Server's also needs Microsoft's ODBC driver,
not in the image): add them with `--build-arg EXTRAS`. So is `mcp`, for a [server](mcp.md) that runs beside an author's assistant, not the board. Releases push it to
`ghcr.io/jeanmicheldurand/yamlboard` (tags: the version, and `latest`); until a release has, build it from a checkout
with `docker build -t yamlboard .`. The arm64 image is built in CI only (under QEMU): it has not run on an arm64
machine yet.

```bash
docker run -d --name yamlboard -p 8501:8501 \
  -v "$PWD/reports:/reports:ro" \
  -v "$PWD/.streamlit/secrets.toml:/app/.streamlit/secrets.toml:ro" \
  -v yamlboard-logs:/app/logs \
  -e PGPASSWORD \
  ghcr.io/jeanmicheldurand/yamlboard:1.18.0
```

| In the container | What goes there |
|---|---|
| `/reports` | The reports folder, with its `datasources.yml` (read-only is enough); `${VAR}` in it reads the container's environment (`-e`) |
| `/app/.streamlit/secrets.toml` | The sign-in providers, with `access.yml` in the reports (see [Sign-in and rights](../concepts/sign-in.md)); leave it out without sign-in |
| `/app/logs` | The [run log](run-log.md), which must be writable or the board does not start: a volume, or a folder uid 10001 can write to. Not needed with `-e YAMLBOARD_LOG_DIR=-`, which logs to [standard output only](run-log.md#in-a-container-standard-output-only) |

Without an `access.yml`, anyone who can reach the published port can open the board, and the board says so when it starts. To keep
it to this machine, publish the port on it alone: `-p 127.0.0.1:8501:8501`.

## Compose

```yaml
services:
  yamlboard:
    image: ghcr.io/jeanmicheldurand/yamlboard:1.18.0
    ports: ["8501:8501"]
    environment:
      PGPASSWORD: ${PGPASSWORD}
    volumes:
      - ./reports:/reports:ro
      - ./.streamlit/secrets.toml:/app/.streamlit/secrets.toml:ro
      - logs:/app/logs
    restart: unless-stopped
volumes:
  logs:
```

## Notes

- The image reports its health (`docker ps` shows `healthy`) from Streamlit's `/_stcore/health`. The board answers it once its libraries are loaded: 1.2 s
  after the start on 4 CPUs, more on a small machine.
- **Memory.** A board that nobody has opened takes about 240 to 260 MiB (Python 3.13 and 3.14, 2027-01-02): its libraries are loaded before the first reader
  comes. Set no limit near that: [the readers](../reference/load.md) come on top, and the results kept in the [cache](cache.md).
- Arguments after the image replace `run /reports --server.address=0.0.0.0`: `docker run … ghcr.io/jeanmicheldurand/yamlboard validate /reports`.
- A datasources file kept apart from the reports: mount it elsewhere, say `-v "$PWD/datasources.yml:/config/datasources.yml:ro"`,
  and end the command with `run /reports --datasources /config/datasources.yml --server.address=0.0.0.0`. A file
  mounted inside a read-only `/reports` fails to start when the folder has none.
- `dev`, or `run` without a folder, listens on the container's `localhost`, which `-p` cannot reach: they are not
  usable from the host. Adding `--server.address=0.0.0.0` makes them reachable, and whoever reaches them runs SQL.
- A password as a Docker secret, not a variable: write `${file:/run/secrets/pgpassword}` in `datasources.yml`
  ([Secrets from files](../concepts/datasources.md#secrets-from-files)). The user of the image, uid 10001, must be able to
  read it.
- Reports deployed from Git, with no folder to mount: end the command with `run s3://BUCKET/NAME --server.address=0.0.0.0`, or
  [another address](deploy.md).
- Other extras: `docker build --build-arg EXTRAS="postgres auth" -t yamlboard .`.
- A database on the host is `host.docker.internal` from the container (on Linux, add
  `--add-host=host.docker.internal:host-gateway`).
- How many readers one container holds: [Load of one replica](../reference/load.md).
- Several containers behind a load balancer: see [Run several replicas on Kubernetes](kubernetes.md).
- Put the board behind a TLS proxy for sign-in: the `redirect_uri` of `secrets.toml` is the public address plus
  `/oauth2callback`.
- That proxy need not compress Streamlit's JavaScript and CSS: the board does ([A first visit](../reference/load.md#a-first-visit)).
