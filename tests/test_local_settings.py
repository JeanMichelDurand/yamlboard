"""Settings kept in the browser: what a session takes back from them."""

import json

from yamlboard import local_settings, settings


def test_restored_keys_skip_the_page_address_and_a_bad_item(ws):
    doc = {"yamlboard_settings": settings.VERSION, "report": "sales",
           "reports": {"sales": {"chart": "bar", "page_size": 10}, "gone": {"chart": "pie"}}}
    keys, rids = local_settings.restored_keys(json.dumps(doc), ws.reports, set())
    assert keys["report"] == "sales" and keys["sales:page_size"] == 10 and rids == ["sales"]
    keys, rids = local_settings.restored_keys(json.dumps(doc), ws.reports, {"report", "sales:chart"})
    assert keys == {} and rids == []                                # a link's view is the whole view: nothing mixed in
    keys, rids = local_settings.restored_keys(json.dumps(doc), ws.reports, {"report"})
    assert "report" not in keys and keys["sales:page_size"] == 10   # the link names the report only: its choices stay
    assert local_settings.restored_keys("{not json", ws.reports, set()) == ({}, [])
    assert local_settings.restored_keys('{"yamlboard_settings": 99}', ws.reports, set()) == ({}, [])
