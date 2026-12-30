"""The promise of docs/reference/compatibility.md: what a released version accepted, this one accepts, and offers a
reader the same. ``tests/compat/`` holds the examples of the released versions and what each of them made of these files,
written by its own code (``tests/compat/freeze.py``)."""

import json
import shutil

import pytest

from tests.compat import freeze
from yamlboard import alerts, cli, dashboards, export_cmd
from yamlboard.engine import Workspace
from yamlboard.schema import Aggregation, Report

VERSIONS = freeze.versions()
CONTRACT = json.loads((freeze.HERE / "contract.json").read_text(encoding="utf-8"))


@pytest.fixture
def variables(monkeypatch):
    """The ``${VAR}`` of the frozen datasources.yml and channels.yml."""
    for name in ("YAMLBOARD_DUCKDB", "TRACKER_TOKEN", "TIMELOG_USER", "TIMELOG_PASSWORD", "SMTP_PASSWORD"):
        monkeypatch.setenv(name, "x")


@pytest.mark.parametrize("version", VERSIONS)
def test_the_reports_of_a_released_version_load_and_offer_the_same(version, tmp_path, variables):
    root = freeze.overlay(version, tmp_path)
    frozen = json.loads((freeze.HERE / version / "offers.json").read_text(encoding="utf-8"))
    assert frozen
    for folder in sorted({name.rsplit("/", 1)[0] for name in frozen}):
        ws = Workspace.open(root / folder)
        assert ws.errors == {}
        for name, then in frozen.items():
            if name.rsplit("/", 1)[0] != folder:
                continue
            report = ws.reports[name.rsplit("/", 1)[1]]
            now = freeze.offer(report, ws.url(report))
            if version in ("1.0.0", "1.1.0", "1.4.0", "1.7.0"):  # 1.8.0's change, in the page's list: a field with no
                for field, f in then["fields"].items():          # `measures` offers those of its type
                    if not f["measures"]:
                        f["measures"] = now["fields"][field]["measures"]
            assert now == then, name


@pytest.mark.parametrize("version", VERSIONS)
def test_the_folders_of_a_released_version_validate_and_their_dashboards_open(version, tmp_path, variables, capsys):
    root = freeze.overlay(version, tmp_path)
    cells = 0
    for folder in (root / name for name in freeze.ROOTS if (root / name).is_dir()):
        assert cli.main(["validate", str(folder)]) == 0, capsys.readouterr().err
        found, errors = dashboards.load_dir(folder / "dashboards")
        assert errors == {}
        reports = Workspace.open(folder).reports
        for cell in (c for d in found for c in d.cells):
            assert dashboards.plan(cell, reports[cell.report]).skipped == []  # nothing of the saved view is dropped
            cells += 1
    assert cells >= 3


@pytest.mark.parametrize("version", [VERSIONS[0], VERSIONS[-1]])
def test_the_board_opens_the_folder_of_a_released_version(version, tmp_path, variables, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from tests.test_dashboards import APP

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(freeze.overlay(version, tmp_path) / "reports"))
    monkeypatch.delenv("YAMLBOARD_DATASOURCES", raising=False)
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.query_params["report"] = "Sales"
    at.run()
    assert not at.exception and not at.error
    at.switch_page("board_pages/dashboard.py").run()
    assert not at.exception and not at.error


# --- the keys of the files, the options, the exit codes -------------------------------------------------------------------

# Limits of an alternative added beside what a key took, which `freeze` reads as limits of the whole key: the name of one
# of the report's own `aggregations`, beside the standard ones.
WIDER = {f"Report: {key} has a new limit, pattern=^[a-z][a-z0-9_]{{0,29}}$" for key in ("FieldDef.measures", "MeasureDef.aggregation")}


def broken_keys(then: dict, now: dict) -> list[str]:
    """What a file written for ``then`` may hold that ``now`` refuses or reads otherwise."""
    out = []
    for model, definitions in then.items():
        for title, old in definitions.items():
            new = now.get(model, {}).get(title)
            where = f"{model}: {title}"
            if new is None:
                out.append(f"{where} is gone")
            elif isinstance(old, list):
                out += [f"{where} no longer takes {v}" for v in old if v not in new]
            else:
                for key, k in old.items():
                    if key not in new:
                        out.append(f"{where}.{key} is gone")
                        continue
                    n = new[key]
                    out += [f"{where}.{key} no longer takes {t}" for t in k["types"] if t not in n["types"]]
                    out += [f"{where}.{key} has a new limit, {x}" for x in n.get("limits", ()) if x not in k.get("limits", ())]
                    if n.get("required") and not k.get("required"):
                        out.append(f"{where}.{key} is now required")
                    if "default" in k and "default" in n and not _same_default(k["default"], n["default"]):
                        out.append(f"{where}.{key} has another default, {n['default']}")
                out += [f"{where}.{key} is new and required" for key, n in new.items() if key not in old and n.get("required")]
    return out


def _same_default(then, now) -> bool:
    """A default that is a mapping may gain keys: a new key's own default says what it does."""
    if isinstance(then, dict) and isinstance(now, dict):
        return all(k in now and _same_default(v, now[k]) for k, v in then.items())
    if isinstance(then, list) and isinstance(now, list):
        return len(then) == len(now) and all(map(_same_default, then, now))
    return then == now


def broken_options(then: dict, now: dict) -> list[str]:
    """What a command line written for ``then`` may hold that ``now`` refuses or reads otherwise."""
    out = []
    for command, options in then.items():
        if command not in now:
            out.append(f"{command} is gone")
            continue
        for name, old in options.items():
            new = now[command].get(name)
            if new is None:
                out.append(f"{command} {name} is gone")
                continue
            out += [f"{command} {name}: {k} is now {new[k]!r}" for k in ("nargs", "default")
                    if new[k] != old[k] and not (k == "nargs" and old[k] is None and new[k] == "?")]  # may now be left out
            if new["required"] and not old["required"]:
                out.append(f"{command} {name} is now required")
            if new["choices"] is not None and not set(old["choices"] or [None]) <= set(new["choices"]):
                out.append(f"{command} {name} takes fewer values")
        out += [f"{command} {name} is new and required" for name, new in now[command].items()
                if name not in options and new["required"]]
    return out


def test_the_files_keep_their_keys():
    broken = broken_keys(CONTRACT["keys"], json.loads(json.dumps(freeze.keys())))
    assert [b for b in broken if b not in WIDER] == []


def test_every_standard_aggregation_is_still_taken_where_a_report_may_name_its_own():
    field = {"name": "n", "type": "number", "measures": CONTRACT["keys"]["Report"]["Aggregation"]}
    for name in field["measures"]:
        report = Report.model_validate({"id": "r", "title": "R", "sql": "select 1 as n", "fields": [field],
                                        "view": {"measures": [{"field": "n", "aggregation": name}]}})
        assert report.fields[0].measures == tuple(map(Aggregation, field["measures"]))
        assert report.view.measures[0].aggregation is Aggregation(name)


def test_a_report_keeps_the_older_names_of_its_keys_and_values():
    now = freeze.older_names()
    for kind, names in CONTRACT["older_names"].items():
        for name, meant in names.items():
            if kind == "keys":
                assert set(meant) <= set(now["keys"][name]), name
            else:
                assert now[kind][name] == meant, name


def test_the_commands_keep_their_options():
    assert broken_options(CONTRACT["options"], json.loads(json.dumps(freeze.options()))) == []


def test_a_break_is_seen():
    """The two comparisons above report each kind of break: they do not pass because they look at nothing."""
    then = CONTRACT["keys"]
    now = json.loads(json.dumps(then))
    report = now["Report"]["Report"]
    del report["readme"]
    report["sql"]["types"] = []
    report["title"]["limits"] = ["maxLength=10"]
    report["datasource"]["default"] = "main"
    report["never_a_key"] = {"types": ["string"], "required": True}
    now["Report"]["ChartType"].remove("pie")
    del now["Slack"]
    said = broken_keys(then, now)
    for part in ("readme is gone", "sql no longer takes", "title has a new limit", "datasource has another default",
                 "never_a_key is new and required", "no longer takes pie", "Slack: Slack is gone"):
        assert [s for s in said if part in s], part
    then = CONTRACT["options"]
    now = json.loads(json.dumps(then))
    del now["cases"], now["run"]["--today"]
    now["sql"]["--dialect"]["choices"].remove("oracle")
    now["log"]["--since"]["required"] = True
    now["run"]["--cache-ttl"]["default"] = 5
    assert len(broken_options(then, now)) == 5


GOOD = """id: r
title: R
sql: select 1 as a
result_columns: [{name: a, type: integer}]
tests: [{row_count: {min: %s}}]
"""


@pytest.mark.parametrize("command, good, bad", [
    ("validate", GOOD % 1, "id: r\n"), ("check", GOOD % 1, GOOD.replace("select 1", "select nope") % 1),
    ("test", GOOD % 1, GOOD % 2)])
def test_the_commands_ci_runs_keep_their_exit_codes(tmp_path, command, good, bad):
    (tmp_path / "r.yml").write_text(good)
    assert cli.main([command, str(tmp_path)]) == 0
    (tmp_path / "r.yml").write_text(bad)
    assert cli.main([command, str(tmp_path)]) == 1
    with pytest.raises(SystemExit) as stop:
        cli.main([command, str(tmp_path), "--no-such-option"])
    assert stop.value.code == 2


def test_export_and_alert_keep_their_exit_codes():
    """Their own tests say when each is returned; the numbers are what a scheduler was given."""
    assert (export_cmd.OK, export_cmd.DB_FAILED, export_cmd.USAGE, export_cmd.TRUNCATED, export_cmd.REFUSED,
            export_cmd.WRITE_FAILED) == (0, 1, 2, 3, 4, 5)
    assert (alerts.CHECK_FAILED, alerts.DELIVERY_FAILED, alerts.BOTH_FAILED) == (1, 3, 4)


def test_the_alerts_state_of_1_8_is_read(tmp_path, monkeypatch, capsys):
    """Written by 1.8.0's own code for this alert: it is not sent again, and its end is told."""
    from yamlboard.senders.mail import Email

    said = []
    monkeypatch.setattr(Email, "send", lambda self, message, *a, **k: said.append(message.subject()))
    (tmp_path / "channels.yml").write_text("channels:\n  ops: {type: email, host: localhost, sender: a@example.com, "
                                           "to: [b@example.com]}\n")
    report = """id: a
title: A
sql: select 'y' as g, %s as n
result_columns: [{name: g, type: string, groupable: true}, {name: n, type: integer, measures: [sum]}]
alerts: [{name: high, measure: {field: n, aggregation: sum}, by: g, when: {above: 10}, notify: [ops]}]
"""
    told = {"since": "2026-12-29T19:50:00Z", "sent": "2026-12-29T19:50:00Z", "group": "y"}
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"alerts": {"a": {"high": {"ops": {'"y"': told}}}},
                                 "failures": {"a": {"high": {"ops": {}}}}}))
    for value, sent in ((50, []), (5, ["[yamlboard] high: 1 ended"])):
        (tmp_path / "a.yml").write_text(report % value)
        assert cli.main(["alert", str(tmp_path), "--state", str(state)]) == 0, capsys.readouterr().err
        assert said == sent


def test_the_freeze_tool_adds_a_version(tmp_path, monkeypatch, variables):
    """The next release's: only what changed since the last one, and never over a version already there."""
    here = tmp_path / "compat"
    shutil.copytree(freeze.HERE, here, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    monkeypatch.setattr(freeze, "HERE", here)
    monkeypatch.setattr("yamlboard.__version__", "1.99.0")
    examples = freeze.overlay(VERSIONS[-1], tmp_path / "examples")
    (examples / "reports" / "new.yml").write_text(GOOD % 1)
    freeze.freeze(examples)
    assert sorted(p.name for p in (here / "1.99.0").rglob("*") if p.is_file()) == ["new.yml", "offers.json"]
    assert list(json.loads((here / "1.99.0" / "offers.json").read_text())) == ["reports/r"]
    assert json.loads((here / "contract.json").read_text())["version"] == "1.99.0"
    with pytest.raises(SystemExit):
        freeze.freeze(examples)
