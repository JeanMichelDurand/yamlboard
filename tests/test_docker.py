"""The Dockerfile, release.yml's `docker` job and the docs' Docker page agree with each other and with pyproject.toml.

No image is built here (no Docker in CI's test job): release.yml builds it and smoke-tests it before pushing.
"""

import re
import shlex
from importlib.metadata import metadata
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
RELEASE = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
README = (ROOT / "README.md").read_text(encoding="utf-8")
PAGE = (ROOT / "docs" / "how-to" / "docker.md").read_text(encoding="utf-8")
IMAGE = "ghcr.io/jeanmicheldurand/yamlboard"


def arg(name: str) -> str:
    """The default of ``ARG name=...`` in the Dockerfile."""
    m = re.search(rf"^ARG {name}=(.+)$", DOCKERFILE, re.MULTILINE)
    assert m, f"no ARG {name}= in the Dockerfile"
    return shlex.split(m.group(1))[0]


def instruction(keyword: str) -> list[str]:
    """Every ``keyword ...`` line of the Dockerfile, continuation lines joined."""
    joined = re.sub(r"\\\n\s*", " ", DOCKERFILE)
    return [line[len(keyword):].strip() for line in joined.splitlines() if line.startswith(keyword + " ")]


def image_extras() -> set[str]:
    return set(arg("EXTRAS").split())


def executable_extras() -> set[str]:
    steps = RELEASE["jobs"]["executable"]["steps"]
    run = next(s["run"] for s in steps if "pyinstaller==" in s.get("run", ""))
    return set(re.search(r'"\.\[([^\]]+)\]"', run).group(1).split(","))


# Left out of the image, as the Docker page says: pyodbc is useless without Microsoft's ODBC driver (not in the
# image), the Databricks and BigQuery drivers' size was not measured yet, and Redshift's brings 45 MB (AWS's
# library for the most part). Added with --build-arg EXTRAS. `yamlboard mcp` runs on an author's machine, not in the board's image.
NOT_IN_IMAGE = {"mcp", "databricks", "bigquery", "mssql", "redshift"}


def test_the_image_has_every_extra():
    """A new extra in pyproject.toml must be decided for the image too: the Docker page lists the ones left out."""
    assert image_extras() == set(metadata("yamlboard").get_all("Provides-Extra")) - NOT_IN_IMAGE


def test_the_image_has_what_the_executables_have_plus_six():
    # Snowflake: 21 MB on 230 in the image (Dockerfile comment), double the file in an executable. ClickHouse
    # and Trino, and the storages of a deployed copy: their drivers were not tried in an executable.
    assert image_extras() - executable_extras() == {"snowflake", "clickhouse", "trino", "s3", "azure", "gcs"}
    assert executable_extras() <= image_extras()


def test_python_and_uv_are_pinned_to_supported_versions():
    python = arg("PYTHON_VERSION")
    assert f"Programming Language :: Python :: {python}" in metadata("yamlboard").get_all("Classifier")
    uv = re.search(r"COPY --from=ghcr\.io/astral-sh/uv:(\S+) ", DOCKERFILE)
    assert uv and re.fullmatch(r"\d+\.\d+\.\d+", uv.group(1)), "uv's image is pinned to a version, not latest"


def test_runs_the_board_as_a_user_that_is_not_root_with_a_health_check():
    users = instruction("USER")
    assert users and users[-1] not in ("root", "0")
    (health,) = instruction("HEALTHCHECK")
    assert "/_stcore/health" in health
    port = re.search(r"STREAMLIT_SERVER_PORT=(\d+)", DOCKERFILE).group(1)
    assert instruction("EXPOSE") == [port]
    assert instruction("ENTRYPOINT") == ['["yamlboard"]']
    assert instruction("CMD")[-1] == '["run", "/reports", "--server.address=0.0.0.0"]'


def test_only_the_default_command_listens_on_every_interface():
    # An image-wide STREAMLIT_SERVER_ADDRESS would publish `dev` too: cli._loopback_or_warn keeps an address given.
    assert "STREAMLIT_SERVER_ADDRESS" not in DOCKERFILE


def test_every_mount_the_readme_names_is_prepared_in_the_image():
    for path in ("/reports", "/app/.streamlit", "/app/logs"):
        assert path in PAGE and path in DOCKERFILE
    assert "chown yamlboard:yamlboard /app/logs" in DOCKERFILE      # the run log must be writable


def test_the_build_context_holds_what_the_dockerfile_copies():
    allowed = {line[1:].rstrip("/") for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
               if line.startswith("!")}
    for copy in instruction("COPY"):
        if copy.startswith("--from="):
            continue
        *sources, _ = copy.split()
        assert set(sources) <= allowed, f"COPY {copy}: .dockerignore leaves some of it out"


def test_the_release_job_is_off_until_enabled_and_pushes_after_a_smoke_test():
    job = RELEASE["jobs"]["docker"]
    assert "vars.DOCKER_PUBLISH == 'true'" in job["if"]
    assert job["needs"] == "release"
    # the last two sign the image's provenance; not "contents: write": this job cannot change the release
    assert job["permissions"] == {"contents": "read", "packages": "write", "id-token": "write", "attestations": "write"}
    assert job["env"]["IMAGE"] == IMAGE == IMAGE.lower()
    steps = job["steps"]
    builds = [s for s in steps if s.get("uses", "").startswith("docker/build-push-action@")]
    smoke = next(i for i, s in enumerate(steps) if "docker run" in s.get("run", ""))
    load, push = (steps.index(s) for s in builds)
    assert builds[0]["with"]["load"] is True and builds[1]["with"]["push"] is True
    assert load < smoke < push, "the image is tested before it is pushed"
    assert "!steps.published.outputs.yes" in builds[1]["if"], "a rerun leaves a published version as it is"
    assert builds[1]["with"]["platforms"] == "linux/amd64,linux/arm64"
    tags = next(s["run"] for s in steps if s.get("id") == "tags")
    assert '$IMAGE:$version' in tags and '$IMAGE:latest' in tags


def test_the_readme_names_the_published_image():
    assert f"{IMAGE}:" in README and f"{IMAGE}:" in PAGE


def test_every_job_of_ci_blocks_a_merge():
    """``ci-ok`` is the one check a merge waits for: a job it does not need can fail unseen."""
    assert set(CI["jobs"]["ci-ok"]["needs"]) == set(CI["jobs"]) - {"ci-ok"}
