"""The pages read ahead of their readers: ``prepare`` in ``board.yml`` (docs/design/fresh-data.md)."""

import json

import pytest
import yaml

from tests.test_fresh_data import Data
from yamlboard import cli

# --- the list -----------------------------------------------------------------------------------------------------------


@pytest.fixture
def folder(tmp_path):
    made = Data(tmp_path / "reports")
    (made.root / "dashboards").mkdir()
    return made


def board_yml(folder, **keys):
    (folder.root / "board.yml").write_text(yaml.safe_dump(keys))


def dashboard(folder, name, *reports, file="", **more):
    path = folder.root / "dashboards" / (file or f"{name}.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"yamlboard_dashboard": 1, "name": name, "cells": [
        r if isinstance(r, dict) else {"report": r} for r in reports], **more}))


def validate(folder, capsys):
    code = cli.main(["validate", str(folder.root)])
    said = capsys.readouterr()
    return code, said.out + said.err


def test_a_list_that_can_be_prepared(folder, capsys):
    dashboard(folder, "D", "sales")
    board_yml(folder, prepare={"dashboards": ["D"], "reports": ["sales"]})
    code, said = validate(folder, capsys)
    assert code == 0 and "prepare" not in said


@pytest.mark.parametrize(("asked", "said"), [
    ({"reports": ["sale"]}, "prepare: reports: 'sale': no such report"),
    ({"reports": ["old"]}, "prepare: reports: 'old': not active"),
    ({"dashboards": ["E"]}, "prepare: dashboards: 'E': no such dashboard"),
    ({"dashboards": ["Twin"]}, "prepare: dashboards: 'Twin': several dashboards have this name"),
    ({"pages": ["sales"]}, "prepare.pages"),
    ({"reports": ["plain"]}, "prepare: reports: 'plain': it has no `version`, nor has its datasource"),
    ({"dashboards": ["Plain"]}, "prepare: dashboards: 'Plain': none of its reports has a `version`")])
def test_validate_refuses_a_wrong_list(folder, capsys, asked, said):
    folder.report("old", active=False)
    folder.report("plain", version="off")
    dashboard(folder, "D", "sales")
    dashboard(folder, "Twin", "sales", file="a/t.json")
    dashboard(folder, "Twin", "sales", file="b/t.json")
    dashboard(folder, "Plain", "plain")
    board_yml(folder, prepare=asked)
    code, found = validate(folder, capsys)
    assert code == 1 and said in found, found


def test_the_folder_tells_two_dashboards_of_one_name(folder, capsys):
    for d in ("a", "b"):
        dashboard(folder, "Twin", "sales", file=f"{d}/t.json")
    board_yml(folder, prepare={"dashboards": ["a - Twin", "b/t.json"]})
    assert validate(folder, capsys)[0] == 0


@pytest.mark.parametrize(("more", "why"), [
    ({"cache": "off"}, "its `cache` is off"), ({"version": "off"}, "it has no `version`"),
    ({"sql": "select region, amount from sales where region in (:reader_regions)"}, "it binds a reader's values")])
def test_validate_warns_of_a_chart_that_is_not_prepared(folder, capsys, more, why):
    (folder.root / "access.yml").write_text("""
providers: [google]
allow: {domains: [example.com]}
reader:
  regions:
    - {values: [North], emails: [ana@example.com]}
""")
    folder.report("other", **more)
    dashboard(folder, "D", "sales", "other")
    board_yml(folder, prepare={"dashboards": ["D"]})
    code, found = validate(folder, capsys)
    assert code == 0, found
    assert f"prepare: dashboards: 'D': report 'other' is not prepared: {why}" in found, found
    assert "report 'sales' is not prepared" not in found


def test_a_joined_report_is_not_prepared_yet(folder, capsys):
    folder.report("joined", sql="select * from s", sources={"s": {"datasource": "default", "sql": "select region, amount from sales"}})
    board_yml(folder, prepare={"reports": ["joined"]})
    code, found = validate(folder, capsys)
    assert code == 0 and "prepare: reports: 'joined': not prepared: it joins several datasources" in found
