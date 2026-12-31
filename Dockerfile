# yamlboard's board as a container image: `yamlboard run /reports` on port 8501, as a non-root user.
# docs/how-to/docker.md says how to run it; release.yml builds and pushes it on a release (job `docker`).
#
# Extras: those of the standalone executables (release.yml, job `executable`) plus snowflake, clickhouse, trino, s3, azure and gcs; tests/test_docker.py
# keeps them in step. The executables leave snowflake out because it roughly doubles the file; here it adds 21 MB to
# 230 (+9%, measured with `docker image inspect` on 2026-12-23), as pyarrow, its big dependency, is already in for
# Streamlit. plotly adds 12 MB compressed to 251, 81 MB on disk to 1,077 (Docker 29.10, 2026-12-24). clickhouse adds
# 15 MB on disk, trino 25 more (their packages in a virtual environment, not an image; 2026-12-30).
# s3, azure and gcs, for a deployed copy of the reports, add 46 MB on disk (681 to 727, measured the same way, 2026-12-30).
# Another set: `docker build --build-arg EXTRAS="postgres auth" .`
#
# Plain `docker build` (no BuildKit-only syntax), so a machine without buildx builds it too.

ARG PYTHON_VERSION=3.13
ARG EXTRAS="postgres oracle mariadb snowflake clickhouse trino ssh auth plotly s3 azure gcs"

# ---- build: the locked dependencies and yamlboard into /opt/venv -----------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS build
ARG EXTRAS
COPY --from=ghcr.io/astral-sh/uv:0.12.8 /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1
WORKDIR /src
# The dependencies first, in their own layer: a code change alone does not reinstall them.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project $(printf -- '--extra %s ' $EXTRAS)
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable $(printf -- '--extra %s ' $EXTRAS)

# ---- runtime: Python, the venv, no build tools -----------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim
ARG VERSION=dev
LABEL org.opencontainers.image.title="yamlboard" \
      org.opencontainers.image.description="Declare a SQL report in YAML; get a chart and a table you can filter and aggregate." \
      org.opencontainers.image.source="https://github.com/JeanMichelDurand/yamlboard" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}"

# uid 10001: no user of the host is likely to have it. A bind-mounted logs folder must be writable by it.
RUN useradd --uid 10001 --user-group --create-home --home-dir /home/yamlboard yamlboard \
    && mkdir -p /app/logs /app/.streamlit /reports \
    && chown yamlboard:yamlboard /app/logs
COPY --from=build /opt/venv /opt/venv

# No file watcher: the code never changes in the image, and the board rereads a report's YAML on every run
# (board.py), so an edited report shows without it.
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none

# Streamlit reads .streamlit/secrets.toml (the sign-in providers, docs/concepts/sign-in.md) from the folder it starts in,
# and the run log goes to logs/ there: mount /app/.streamlit/secrets.toml and, to keep the log, /app/logs.
WORKDIR /app
USER yamlboard
EXPOSE 8501
# urllib, not curl: the slim image has no curl. Streamlit answers "ok" once it serves.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/_stcore/health' % os.environ.get('STREAMLIT_SERVER_PORT', '8501'), timeout=4)"

# The board listens on every interface, as a container must to be reached; set here, not as an ENV, so that
# `dev` or a `run` without a folder (the reader imports one) keep yamlboard's default, this machine only (cli.py):
# whoever reaches those runs SQL.
ENTRYPOINT ["yamlboard"]
CMD ["run", "/reports", "--server.address=0.0.0.0"]
