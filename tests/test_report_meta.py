"""A report's owner, tags and deprecation: the schema, the page, the list, a dashboard's chart."""

import json

import pytest

from tests.test_app import APP
from yamlboard import board, i18n
from yamlboard.schema import ReportError, parse_report

SQL = "sql: select 'a' as kind, 1 as n\nresult_columns:\n  - {name: kind, groupable: true}\n  - {name: n, type: integer, measures: [sum]}\nview: {rows: [kind]}\n"


def report(extra=""):
    return parse_report(f"id: r\ntitle: R\n{SQL}{extra}")


def test_the_keys():
    assert (report().owner, report().tags, report().deprecated, report().deprecation) == ("", (), False, "")
    assert report("tags: [Finance, ' monthly ', finance]\n").tags == ("Finance", "monthly")
    assert report("deprecated: true\n").deprecation == "This report is deprecated."
    assert report("deprecated: Use B instead.\n").deprecation == "This report is deprecated. Use B instead."
    with i18n.spoken("fr"):
        assert report("deprecated: Voir B.\n").deprecation == "Ce rapport est obsolète. Voir B."
    assert not report("deprecated: false\n").deprecated and not report("deprecated: ''\n").deprecated
    for wrong in ("tags: finance", "tags: ['']", "deprecated: 1", "deprecated:"):
        with pytest.raises(ReportError, match=wrong.partition(":")[0]):
            report(wrong + "\n")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    for rid, extra in (("alpha", "deprecated: Use Beta instead.\ntags: [finance]\n"),
                       ("beta", "owner: Finance data team\ntags: [Finance, monthly]\n"),
                       ("gamma", "tags: [ops]\n"), ("omega", "")):
        (tmp_path / f"{rid}.yml").write_text(f"id: {rid}\ntitle: {rid.title()}\n{SQL}{extra}", encoding="utf-8")
    (tmp_path / "datasources.yml").write_text('default: "duckdb:///:memory:"\n', encoding="utf-8")
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(tmp_path))
    board._workspace.clear()
    yield tmp_path
    board._workspace.clear()


@pytest.fixture
def app(folder):
    from streamlit.testing.v1 import AppTest

    return AppTest.from_file(str(APP), default_timeout=60)


def listed(app):
    assert not app.exception
    return list(app.selectbox(key="report").options)


def test_a_deprecated_report_is_last_and_says_what_to_use(app):
    app.run()
    assert listed(app) == ["Beta", "Gamma", "Omega", "Alpha"] and app.title[0].value == "Beta"   # not opened first
    assert "Owner: Finance data team · Tags: Finance, monthly" in [c.value for c in app.caption] and not app.warning
    app.selectbox(key="report").set_value("alpha").run()
    assert [w.value for w in app.warning] == ["This report is deprecated. Use Beta instead."]
    assert not app.error


def test_a_link_to_a_deprecated_report_still_opens_it(app):
    app.query_params["report"] = "Alpha"
    app.run()
    assert not app.exception and app.title[0].value == "Alpha" and app.warning


def test_the_tags_filter_the_list_and_keep_the_open_report(app):
    app.run()
    tags = app.multiselect(key="yb:tags")
    assert tags.options == ["Finance", "monthly", "ops"]
    tags.set_value(["ops"]).run()
    assert listed(app) == ["Beta", "Gamma"] and app.title[0].value == "Beta"   # Beta is open
    app.selectbox(key="report").set_value("gamma").run()
    assert app.title[0].value == "Gamma"
    app.multiselect(key="yb:tags").set_value(["finance", "ops"]).run()   # any of them, whatever the case
    assert listed(app) == ["Beta", "Gamma", "Alpha"] and app.title[0].value == "Gamma"
    app.multiselect(key="yb:tags").set_value([]).run()
    assert listed(app) == ["Beta", "Gamma", "Omega", "Alpha"]


def test_a_picked_tag_that_goes_filters_nothing(app, folder):
    app.run()
    app.multiselect(key="yb:tags").set_value(["ops"]).run()
    for path in folder.glob("*.yml"):
        path.write_text(path.read_text(encoding="utf-8").replace("tags: [ops]\n", ""), encoding="utf-8")
    board._workspace.clear()
    app.run()
    assert listed(app) == ["Beta", "Gamma", "Omega", "Alpha"]


def test_no_tag_no_filter(app, folder):
    for rid in ("alpha", "beta", "gamma"):
        (folder / f"{rid}.yml").unlink()
    app.run()
    assert listed(app) == ["Omega"] and "yb:tags" not in [m.key for m in app.multiselect]


def test_a_tag_of_a_report_the_reader_may_not_see_is_not_offered(app, folder, monkeypatch):
    for name in board.AUTH_PACKAGES:
        pytest.importorskip(name)
    (folder / "access.yml").write_text("providers: [google]\nrights: {ops: {emails: [o@example.com]}}\n", encoding="utf-8")
    with (folder / "gamma.yml").open("a", encoding="utf-8") as f:
        f.write("rights: [ops]\n")
    monkeypatch.setattr(board, "missing_providers", lambda names: [])
    monkeypatch.setattr(board, "claims", lambda: {"email": "ana@example.com", "email_verified": True})
    board._access.clear()
    app.run()
    assert "Gamma" not in listed(app) and app.multiselect(key="yb:tags").options == ["Finance", "monthly"]


def test_a_dashboard_marks_the_chart_of_a_deprecated_report(app, folder):
    (folder / "dashboards").mkdir()
    (folder / "dashboards" / "d.json").write_text(json.dumps({"yamlboard_dashboard": 1, "name": "D", "cells": [
        {"report": "alpha", "view": {"chart": "bar", "row": "kind"}}, {"report": "beta", "view": {"chart": "bar", "row": "kind"}}]}))
    app.switch_page("board_pages/dashboard.py").run()
    assert not app.exception and not app.error
    assert sum("deprecated" in m.value for m in app.markdown) == 1
