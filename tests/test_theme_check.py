"""``yamlboard theme``: the page that shows a theme on every component."""

import pytest
from streamlit.testing.v1 import AppTest

from yamlboard import cli, i18n, theme

PAGE = cli.Path(cli.__file__).with_name("theme_check.py")


@pytest.fixture
def show(tmp_path, monkeypatch):
    def show(text=None, mode="light"):
        monkeypatch.delenv(theme.VAR, raising=False)
        if text:
            (tmp_path / "theme.yml").write_text(text)
            monkeypatch.setenv(theme.VAR, str(tmp_path / "theme.yml"))
        monkeypatch.setattr(theme, "_reader_mode", lambda: mode)
        theme._read.cache_clear()
        at = AppTest.from_file(str(PAGE), default_timeout=60).run()
        assert not at.exception
        return at

    yield show
    theme._read.cache_clear()


def test_yamlboards_own_colours(show):
    at = show()
    assert at.title[0].value == "Theme check: the light side"
    assert len(at.metric) == 3 and at.error and at.warning and at.success and at.info


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_a_theme_with_two_sides(show, mode):
    at = show('title: Northwind\nlight: {primary: "#ffd400", scale: ["#ffffff", "#000000"]}\ndark: {}\n', mode)
    assert at.title[0].value == f"Theme check: the {mode} side" and at.sidebar.header[0].value == "Northwind"
    said = at.warning[0].value
    # The primary on the background and on the panels, and the three light colours of yamlboard that `run` does not name.
    assert said.startswith("5 of ")
    table = next(h.proto.body for h in at.get("html") if "Contrasts of the theme" in h.proto.body)
    assert table.count(">too low<") == 5  # a word, not a colour alone
    assert table.rindex(">too low<") < table.index(">ok<")


def test_every_check_is_a_warning_when_it_is_low():
    found = theme.checks(theme.Theme(light={"primary": "#ffd400", "charts": ["#ffee00"]}, dark={}))
    said = theme.warnings(theme.Theme(light={"primary": "#ffd400", "charts": ["#ffee00"]}, dark={}))
    assert len(said) == 3 and {c.mode for c in found} == {"light", "dark"}
    assert all(any(c.what in w and c.shown in w for w in said) for c in found if c.low and ("primary" in c.what or c.color == "#ffee00"))


def test_the_page_is_in_english_whatever_the_board_s_language(started, tmp_path, monkeypatch):
    monkeypatch.setenv(i18n.VAR, "fr")
    cli.main(["theme", str(tmp_path)])
    assert i18n.VAR not in started[0][1]


@pytest.fixture
def started(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_call", lambda cmd, env: calls.append((cmd, env)) or 0)
    monkeypatch.delenv(theme.VAR, raising=False)
    monkeypatch.delenv("STREAMLIT_SERVER_ADDRESS", raising=False)
    return calls


def test_the_command_listens_on_this_machine_only(started, tmp_path, capsys):
    (tmp_path / "theme.yml").write_text("dark:\n")
    assert cli.main(["theme", str(tmp_path)]) == 0
    cmd, env = started[0]
    assert cmd[-1].endswith("theme_check.py") and env["STREAMLIT_SERVER_ADDRESS"] == "localhost"
    assert env["STREAMLIT_THEME_BASE"] == "dark" and env["YAMLBOARD_CHARTS"] == "vega"
    assert cli.main(["theme", str(tmp_path), "--server.address", "0.0.0.0"]) == 0
    assert "STREAMLIT_SERVER_ADDRESS" not in started[1][1]


def test_the_command_without_a_theme_and_with_a_wrong_one(started, tmp_path, capsys):
    assert cli.main(["theme", str(tmp_path)]) == 0
    assert "yamlboard's own colours" in capsys.readouterr().err
    (tmp_path / "theme.yml").write_text("css: x")
    with pytest.raises(SystemExit, match="css"):
        cli.main(["theme", str(tmp_path)])


def test_the_command_stops_on_a_folder_that_is_not_there(started, tmp_path, capsys):
    (tmp_path / "theme.yml").write_text("dark:\n")
    for wrong in ("nope", "theme.yml"):
        assert cli.main(["theme", str(tmp_path / wrong)]) == 1
        assert "is not a folder" in capsys.readouterr().err
    assert not started
