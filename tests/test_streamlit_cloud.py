"""examples/streamlit-cloud: the board started by `streamlit run` on a file of ours, as Streamlit Community Cloud does."""

import os
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from yamlboard.names import OWN_THEME

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "examples" / "streamlit-cloud"
COPIED = ("sales.yml", "places.yml", "planning.yml", "files/app_log.yml")


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    """The entry file writes in the temporary folder and in the environment: a folder of its own, and all put back."""
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    for name in [n for n in os.environ if n.startswith("YAMLBOARD_")]:
        monkeypatch.delenv(name)
    kept = dict(os.environ)
    yield tmp_path
    os.environ.clear()
    os.environ.update(kept)


@pytest.mark.parametrize("report, field", [("Sales", "region"), ("files - Application log", "level")])
def test_the_entry_file_opens_the_reports_without_a_warning(cloud, report, field):
    at = AppTest.from_file(str(FOLDER / "streamlit_app.py"), default_timeout=60)
    at.query_params["report"] = report
    at.run()
    assert not at.exception and not at.error and not at.warning
    assert field in [s.value for s in at.selectbox]     # what the report's own view groups on


def test_its_reports_are_those_of_the_version_it_pins():
    """They move with the pin: a report of `main` may use a key that the released version does not know."""
    def version(text: str) -> tuple[int, ...]:
        return tuple(map(int, text.split(".")))

    pin = version(re.search(r"^yamlboard==([\d.]+)$", (FOLDER / "requirements.txt").read_text(encoding="utf-8"), re.MULTILINE).group(1))
    frozen = sorted((p for p in (ROOT / "tests" / "compat").glob("*.*.*") if version(p.name) <= pin), key=lambda p: version(p.name))
    for name in COPIED:
        released = [p / "reports" / name for p in frozen if (p / "reports" / name).is_file()][-1]     # frozen when it changed
        assert (FOLDER / "reports" / name).read_text(encoding="utf-8") == released.read_text(encoding="utf-8"), \
            f"examples/streamlit-cloud/reports/{name}: copy {released.relative_to(ROOT)} over it"


def test_its_colours_are_those_of_yamlboard_run():
    tomllib = pytest.importorskip("tomllib")     # Python 3.11
    theme = tomllib.loads((FOLDER / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]
    prefix = "STREAMLIT_THEME_"
    assert {k.lower() for k in theme} == {n.removeprefix(prefix).replace("_", "").lower() for n in OWN_THEME}
    assert sorted(theme.values()) == sorted(OWN_THEME.values())


def test_its_runner_is_that_of_yamlboard_run(monkeypatch):
    tomllib = pytest.importorskip("tomllib")     # Python 3.11
    from yamlboard import cli

    given = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: given.update(env) or 0)
    for name in [n for n in os.environ if n.startswith("STREAMLIT_RUNNER_")]:
        monkeypatch.delenv(name)
    assert cli.main(["run", str(FOLDER / "reports"), "--log-dir", "-"]) == 0
    runner = tomllib.loads((FOLDER / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["runner"]
    prefix = "STREAMLIT_RUNNER_"
    assert {k.lower(): str(v).lower() for k, v in runner.items()} == {
        k.removeprefix(prefix).replace("_", "").lower(): v for k, v in given.items() if k.startswith(prefix)}
