from pathlib import Path

import duckdb
import pandas as pd
import pytest

from yamlboard import graphs, settings
from yamlboard import query as q
from yamlboard.dialects import DIALECTS
from yamlboard.schema import Aggregation as A
from yamlboard.schema import ReportError, parse_report

EXAMPLES = Path(__file__).parents[1] / "examples" / "reports"

DUCK = DIALECTS["duckdb"]

GRAPH_YAML = """
id: g
title: G
sql: |
  select * from (values ('a', 'b', 'role', 'kpi', 2.0, 'x'), ('a', 'b', 'role', 'kpi', 3.0, 'y'),
                        ('b', 'c', 'kpi', 'kpi', 1.0, 'z'), ('d', null, 'role', null, 9.0, 'w'))
                t(src, tgt, src_kind, tgt_kind, amount, note)
result_columns:
  - {name: src, filterable: true}
  - {name: tgt}
  - {name: src_kind, colors: {role: "#174D98"}}
  - {name: tgt_kind}
  - {name: amount, type: number, measures: [sum]}
  - {name: note}
"""
GRAPH = "graph: {source: src, target: tgt, source_kind: src_kind, target_kind: tgt_kind, label: note}"


@pytest.mark.parametrize("section, problem", [
    ("graph: {source: src, target: nowhere}", "graph.target: 'nowhere' is not a field"),
    ("graph: {source: src, target: tgt, label: nowhere}", "graph.label: 'nowhere' is not a field"),
    ("graph: {source: src, target: tgt, direction: RL}", "direction: LR or TB"),
    ("graph: {source: src, target: tgt, wrap: 1}", "wrap"),
    ("graph: {source: src, target: tgt, wrap: often}", "wrap"),
])
def test_a_graph_names_fields_and_a_direction(section, problem):
    with pytest.raises(ReportError, match=problem):
        parse_report(GRAPH_YAML + section)


def test_a_report_without_graph_has_no_graph_sql():
    with pytest.raises(q.NotAllowed, match="has no graph"):
        q.graph_edges(parse_report(GRAPH_YAML), DUCK, {})


def _edges(report, measure=None, filters=()):
    stmt = q.graph_edges(report, DUCK, {}, filters, measure)
    sql = stmt.sql
    for k, v in stmt.binds.items():
        sql = sql.replace(f":{k}", f"'{v}'")
    return duckdb.sql(sql).df()


def test_edges_group_the_rows_of_a_pair_heaviest_first_and_drop_unlinked_rows():
    report = parse_report(GRAPH_YAML + GRAPH)
    edges = _edges(report, q.Measure("amount", A.SUM))
    assert edges[["yb_source", "yb_target", "yb_n", "yb_m"]].values.tolist() == [["a", "b", 2, 5.0], ["b", "c", 1, 1.0]]
    assert edges["yb_source_kind"].tolist() == ["role", "kpi"]
    only_b = _edges(report, filters=[q.Filter("src", "in", ("b",))])
    assert only_b["yb_source"].tolist() == ["b"]


def test_the_dot_colours_kinds_labels_single_rows_and_weighs_the_others():
    report = parse_report(GRAPH_YAML + GRAPH)
    edges = _edges(report, q.Measure("amount", A.SUM))
    kinds = graphs.kind_colors(edges, {"role": "#174D98"}, ["#174D98", "#EB6834"])
    assert kinds == {"role": "#174D98", "kpi": "#EB6834"}
    text = graphs.dot(edges, report.graph, kinds, show_weight=True)
    assert text.startswith("digraph {") and "rankdir=LR" in text
    assert '"a" -> "b" [penwidth=4.00, label="5"]' in text     # two rows: the measure
    assert '"b" -> "c"' in text and 'label="z"' in text          # one row: its label
    assert '"a" [fillcolor="#174D9833"' in text


def test_dot_escapes_quotes():
    edges = pd.DataFrame({"yb_source": ['say "hi"'], "yb_target": ["b\\c"], "yb_n": [1], "yb_m": [1]})
    text = graphs.dot(edges, parse_report(GRAPH_YAML + "graph: {source: src, target: tgt}").graph, {}, False)
    assert '"say \\"hi\\"" -> "b\\\\c"' in text


def test_edges_read_their_measure_in_the_number_format():
    from yamlboard.sort_table import NumberFormat
    edges = pd.DataFrame({"yb_source": ["a", "b"], "yb_target": ["b", "c"], "yb_n": [2, 2], "yb_m": [1234567, 2.5]})
    graph = parse_report(GRAPH_YAML + "graph: {source: src, target: tgt}").graph
    text = graphs.dot(edges, graph, {}, True, NumberFormat(1, "1 234,56"))
    assert 'label="1\u202f234\u202f567"' in text and 'label="2,5"' in text
    assert 'label="1,234,567"' in graphs.dot(edges, graph, {}, True)    # no format: Python's own


def test_wrap_starts_a_new_line_every_n_steps():
    chain = pd.DataFrame({"yb_source": list("abcde"), "yb_target": list("bcdef"), "yb_n": 1, "yb_m": 1.0})
    report = parse_report(GRAPH_YAML + "graph: {source: src, target: tgt, wrap: 3}")
    text = graphs.dot(chain, report.graph, {}, show_weight=False)
    assert '"c" -> "d" [penwidth=4.00, constraint=false]' in text     # c ends line 0, d starts line 1
    assert text.count("constraint=false") == 1
    assert text.index('"d" [') > text.index('"c" [')                    # lines in order
    assert '{ rank=same; "a"; "d"; }' in text and '"a" -> "d" [style=invis];' in text
    assert "constraint" not in graphs.dot(chain, parse_report(GRAPH_YAML + GRAPH).graph, {}, show_weight=False)


def test_auto_wrap_fits_the_card():
    chain = {f"node {i:02d}": i for i in range(27)}             # one long chain, as a deep call graph
    n = graphs.auto_wrap(chain, "LR")
    assert n is not None and 2 < n < 27
    assert graphs.auto_wrap({"a": 0, "b": 1, "c": 2}, "LR") is None       # short: one line
    broad = {f"n{i}": i % 3 for i in range(30)}                  # 3 steps, 10 nodes each: already wide
    assert graphs.auto_wrap(broad, "TB") is None
    assert graphs.auto_wrap({}, "LR") is None


def test_wrap_auto_in_the_dot_text():
    chain = pd.DataFrame({"yb_source": [f"n{i:02d}" for i in range(26)], "yb_target": [f"n{i:02d}" for i in range(1, 27)],
                          "yb_n": 1, "yb_m": 1.0})
    report = parse_report(GRAPH_YAML + "graph: {source: src, target: tgt, wrap: auto}")
    text = graphs.dot(chain, report.graph, {}, show_weight=False)
    lines = -(-27 // graphs.auto_wrap(graphs._steps(chain), "LR"))
    assert text.count("constraint=false") == lines - 1


def test_graph_settings_go_in_a_saved_view():
    report = parse_report(GRAPH_YAML + GRAPH)
    plain = parse_report(GRAPH_YAML.replace("id: g", "id: p"))     # no graph section
    state = {"g:graph_wrap": "auto", "g:graph_decimals": 2, "g:graph_number_style": "1,234.56", "p:graph_wrap": 5}
    doc = settings.export(state, {"g": report, "p": plain})
    assert doc["reports"]["g"] == {"graph_wrap": "auto", "graph_decimals": 2, "graph_number_style": "1,234.56"}
    keys, skipped = settings.restore(settings.dumps(doc), {"g": report, "p": plain})
    assert keys == {f"g:{k}": v for k, v in doc["reports"]["g"].items()}
    assert skipped == ["p: graph_wrap 5 is not allowed"]           # a report without a graph
    del doc["reports"]["p"]
    for bad in (1, "often", True):
        doc["reports"]["g"]["graph_wrap"] = bad
        assert settings.restore(settings.dumps(doc), {"g": report})[1] == [f"g: graph_wrap {bad!r} is not allowed"]
    for one_line in (None, graphs.ONE_LINE):                         # None: a file from before the option had a value
        doc["reports"]["g"]["graph_wrap"] = one_line
        assert settings.restore(settings.dumps(doc), {"g": report})[0]["g:graph_wrap"] == graphs.ONE_LINE


def test_whole_number_ids_stay_whole_beside_a_float_measure():
    edges = pd.DataFrame({"yb_source": [1, 2], "yb_target": [2, 3], "yb_n": [1, 1], "yb_m": [1.5, 2.5]})
    wrapped = parse_report(GRAPH_YAML + "graph: {source: src, target: tgt, wrap: 2}").graph
    text = graphs.dot(edges, wrapped, {}, show_weight=False)
    assert '"1" -> "2"' in text and '"1.0"' not in text


def test_a_cycle_stops_the_count_where_it_closes():
    chain = [(f"n{i}", f"n{i + 1}") for i in range(20)]
    links = [("a", "b"), ("b", "a"), ("x", "y"), ("y", "z"), ("z", "y"), *chain]
    edges = pd.DataFrame(links, columns=["yb_source", "yb_target"])
    step = graphs._steps(edges)
    assert {step["a"], step["b"]} == {0, 1}                         # not at the end of a 20-step path
    assert (step["x"], step["y"], step["z"]) == (0, 1, 2)           # entered from x: the cycle closes on y
    assert step["n20"] == 20


def test_a_longest_path_wins_over_a_shortcut():
    edges = pd.DataFrame([("a", "c"), ("a", "b"), ("b", "c")], columns=["yb_source", "yb_target"])
    assert graphs._steps(edges) == {"a": 0, "b": 1, "c": 2}


def test_a_kind_in_the_legend_reads_as_text():
    html = graphs.legend_html({"<img src=x>": "#174D98", "*bold* :red[x]": "#EB6834", "plain kind": "#000000"})
    assert "<img" not in html and "*bold*" not in html and ":red[" not in html
    assert "&#60;img src&#61;x&#62;" in html and "plain kind" in html


def test_edges_without_a_measure_value_come_last():
    assert "DESC NULLS LAST" in q.graph_edges(parse_report(GRAPH_YAML + GRAPH), DUCK, {}).sql


# --- in a dashboard's cell, as large as one can read ---------------------------------------------------------------

HALF = (430 / 96, 268 / 96)   # a half-width cell, in inches


def links(pairs):
    """Edges as ``graph_edges`` gives them, the heaviest first."""
    return pd.DataFrame([{"yb_source": s, "yb_target": t, "yb_n": 1, "yb_m": float(len(pairs) - i)} for i, (s, t) in enumerate(pairs)])


def graph_of(section=GRAPH):
    return parse_report(GRAPH_YAML + section).graph


def test_a_chain_of_four_blocked_sessions_is_whole_in_half_a_dashboard():
    edges = links([("pid 41201 app", "pid 40988 batch"), ("pid 41377 app", "pid 41201 app"), ("pid 41402 web", "pid 41377 app")])
    texts = ["relation orders", "tuple orders", "transactionid"]
    assert graphs.scale(graphs._steps(edges), "LR", None, HALF, 15) < graphs.READABLE   # on one line: too small
    shown, graph = graphs.readable(edges, graph_of(), HALF, texts)
    assert len(shown) == 3 and graph.wrap == 2
    assert graphs.scale(graphs._steps(edges), "LR", 2, HALF, 15) >= graphs.READABLE


def test_the_dba_pack_s_chain_is_whole_with_a_table_on_each_link():
    edges = links([(f"{n} postgres", f"{n + 1} postgres") for n in range(14215, 14218)])
    shown, graph = graphs.readable(edges, graph_of(), HALF, ["public.orders_demo"] * 3)
    assert len(shown) == 3 and graph.wrap == 2   # was the first link alone, a link too many counted on each line


def test_a_graph_that_fits_keeps_the_report_s_lines():
    edges = links([("a", "b"), ("b", "c")])
    assert graphs.readable(edges, graph_of(), HALF)[1].wrap is None
    assert graphs.readable(edges, graph_of(GRAPH[:-1] + ", wrap: 2}"), HALF)[1].wrap == 2


def test_too_many_links_leave_the_heaviest_large_enough_to_read():
    edges = links([(f"host {i}", f"service {i * 7 % 11}") for i in range(200)])
    shown, graph = graphs.readable(edges, graph_of(), HALF)
    assert 1 < len(shown) < 20 and shown.equals(edges.head(len(shown)))
    assert graphs.scale(graphs._steps(shown), "LR", graph.wrap, HALF) >= graphs.READABLE
    assert len(graphs.readable(edges, graph_of(), (0.1, 0.1))[0]) == 1   # one at least


def test_a_link_reads_its_only_row_s_label_else_its_measure():
    edges = pd.DataFrame({"yb_source": list("abc"), "yb_target": list("bcd"), "yb_n": [1, 2, 1], "yb_m": [5.0, 6.0, 7.0],
                          "yb_label": ["lock", "lock", None]})
    assert graphs.link_texts(edges, True) == ["lock", "6", "7"] and graphs.link_texts(edges, False) == ["lock", "", ""]


def test_the_hierarchy_example_draws_each_unit_once_under_its_parent():
    report = parse_report((EXAMPLES / "organization.yml").read_text(encoding="utf-8"))
    st = q.graph_edges(report, DUCK, {}, (), q.Measure("people_in_all", A.MAX))
    edges = duckdb.execute(st.sql, st.binds).df()
    rows = duckdb.sql(report.sql).df()
    assert len(edges) == len(rows) - 1 == 23 and set(edges["yb_n"]) == {1}      # a tree: one link per unit but the top
    assert rows["unit"].is_unique and sorted(rows["level"].unique()) == [1, 2, 3, 4]
    top = rows[rows["parent"].isna()]
    assert top["people_in_all"].tolist() == [rows["people"].sum()]              # nobody left out, nobody twice


def test_the_hierarchy_example_ends_on_a_loop_and_leaves_it_out():
    sql = parse_report((EXAMPLES / "organization.yml").read_text(encoding="utf-8")).sql
    looped = sql.replace("(39, 26, 'Germany', 7)", "(39, 26, 'Germany', 7), (50, 51, 'X', 1), (51, 50, 'Y', 1)")
    assert looped != sql and set(duckdb.sql(looped).fetchall()) == set(duckdb.sql(sql).fetchall())
