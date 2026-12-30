import pandas as pd
import pytest

from yamlboard import maps
from yamlboard import query as q
from yamlboard.dialects import DIALECTS
from yamlboard.engine import engine_for, run
from yamlboard.schema import Aggregation as A
from yamlboard.schema import MapMode, ReportError, parse_report

DUCK, PG = DIALECTS["duckdb"], DIALECTS["postgresql"]


@pytest.fixture
def places(ws):
    return ws.reports["places"]


def _run(ws, report, stmt):
    return run(engine_for(ws.url(report)), stmt)


MAP_YAML = """
id: m
title: M
sql: select 1.0 as lat, 2.0 as lon, 'a' as name
result_columns: [{name: lat, type: number}, {name: lon, type: number}, {name: name}]
"""


@pytest.mark.parametrize("section, problem", [
    ("map: {lat: name, lon: lon}", "map.lat: 'name' is not a number field"),
    ("map: {lat: lat, lon: nowhere}", "map.lon: 'nowhere' is not a number field"),
    ("map: {lat: lat, lon: lon, label: nowhere}", "map.label: 'nowhere' is not a field"),
    ("map: {lat: lat, lon: lon, tiles: 'ftp://x/{z}/{x}/{y}'}", "tiles: an http(s) URL"),
    ("map: {lat: lat, lon: lon, tiles: 'https://x/tile.png'}", "tiles: an http(s) URL"),
])
def test_a_map_needs_number_fields_and_a_tile_url(section, problem):
    with pytest.raises(ReportError, match=problem.replace("(", r"\(").replace(")", r"\)")):
        parse_report(MAP_YAML + section)


def test_a_report_without_map_has_no_map_sql(ws):
    with pytest.raises(q.NotAllowed, match="has no map"):
        q.map_levels(ws.reports["sales"], DUCK, {})


def test_levels_count_fewer_cells_on_coarser_grids(ws, places):
    levels = _run(ws, places, q.map_levels(places, DUCK, {})).iloc[0]
    counts = [int(levels[f"yb_{i}"]) for i in range(len(q.GRID))]
    assert counts == sorted(counts, reverse=True)
    assert counts[0] > 19_900 and counts[-1] < 10    # nearly every site has a place of its own; 5° cells: a few
    assert q.map_grid(levels.to_dict()) == q.GRID[0]           # 20,000 places fit: no grid needed


def test_the_grid_is_the_finest_under_the_cap(monkeypatch):
    monkeypatch.setattr(q, "MAX_CELLS", 100)
    levels = {f"yb_{i}": n for i, n in enumerate([5000, 900, 300, 100, 40] + [1] * (len(q.GRID) - 5))}
    assert q.map_grid(levels) == q.GRID[3]
    assert q.map_grid({f"yb_{i}": 10**6 for i in range(len(q.GRID))}) == q.GRID[-1]


@pytest.mark.parametrize("agg", [A.SUM, A.AVG, A.MAX])
def test_cells_add_up_to_the_whole(ws, places, agg):
    m = q.Measure("power_kw", agg)
    cells = _run(ws, places, q.map_cells(places, DUCK, {}, 0.5, measure=m))
    whole = _run(ws, places, q.aggregate(places, DUCK, {}, measures=[m]))[m.alias].iloc[0]
    assert cells["yb_n"].sum() == 20_000
    value = {A.SUM: cells.get("yb_s", pd.Series(dtype=float)).sum(),
             A.AVG: cells.get("yb_s", pd.Series(dtype=float)).sum() / cells.get("yb_c", pd.Series([1])).sum(),
             A.MAX: cells.get("yb_max", pd.Series(dtype=float)).max()}[agg]
    assert value == pytest.approx(float(whole))


def test_cells_keep_the_filters_and_the_label(ws, places):
    flt = [q.Filter("city", "in", ("Lille",))]
    cells = _run(ws, places, q.map_cells(places, DUCK, {}, q.GRID[0], flt))
    assert (cells["yb_lat"] > 49).all() and cells["yb_label"].str.startswith("S").all()


@pytest.mark.parametrize("agg", [A.MEDIAN])
def test_a_map_refuses_what_clusters_cannot_combine(places, agg):
    with pytest.raises(q.NotAllowed, match="cannot show a median"):
        q.map_cells(places, DUCK, {}, 0.5, measure=q.Measure("power_kw", agg))


def test_grid_sizes_are_constants_not_binds(places):
    stmt = q.map_cells(places, PG, {}, 0.01, measure=q.Measure("power_kw", A.SUM))
    assert "floor(lat / 0.01)" in stmt.sql and not stmt.binds
    with pytest.raises(q.NotAllowed):
        q.map_cells(places, PG, {}, 0.0123)


def test_payload_carries_columns_and_an_average_colour_scale():
    cells = pd.DataFrame({"yb_lat": [45.0, 46.0], "yb_lon": [1.0, 2.0], "yb_n": [1, 3], "yb_s": [10.0, 90.0],
                          "yb_c": [1, 3], "yb_label": ["a", None]})
    spec = parse_report(MAP_YAML + "map: {lat: lat, lon: lon}").map
    data = maps.payload(cells, spec, maps.map_measure("x", A.AVG, "Average of x"), "Rows", "#2a78d6", "sig")
    assert data["cells"]["n"] == [1, 3] and data["cells"]["label"] == ["a", None]
    assert data["range"] == [10.0, 30.0] and not data["additive"]
    assert data["bounds"] == [[1.0, 45.0], [2.0, 46.0]]
    assert maps.map_measure("*", A.COUNT, "Count").kind == "count"
    assert maps.map_measure("x", A.COUNT, "Count of x").kind == "count_field"


def test_maplibre_and_its_hashes_change_together():
    """A new version with the old hashes would draw no map. tests/test_maps_browser.py checks them on npm's files."""
    assert (maps.MAPLIBRE, maps.INTEGRITY) == ("https://unpkg.com/maplibre-gl@5.6.0/dist/maplibre-gl", {
        "js": "sha384-GfxBM9x46BaAFxtCq39Fxir8fNZ4VDnwgfi6Kzi5/F1tAFsm0amuuV8kd+Pxzuf/",
        "css": "sha384-Nq6PQ+9vJPvw7U/VfDELyrWoGQMsy0gi6QShhaSrGzkpF5KkM40csg2leky+YMTd"})


def test_the_map_draws_one_world():
    # Zoomed out on a wide box, MapLibre repeated the world three times side by side (seen in Chromium).
    assert "renderWorldCopies: false" in maps.JS


def test_the_earthquake_example_offers_measures_and_groups_beyond_a_few():
    from pathlib import Path

    path = Path(__file__).parent.parent / "examples" / "gallery" / "earthquakes" / "report.yml"
    report = parse_report(path.read_text(encoding="utf-8"))
    fields = report.field_map
    for name in ("mag", "depth_km"):
        assert {A.AVG, A.MEDIAN, A.MIN, A.MAX} <= set(fields[name].measures)
    assert fields["region"].groupable_rows and fields["region"].measures == (A.COUNT_DISTINCT,)
    assert sum(f.groupable_rows for f in fields.values()) >= 5


def _with_mode(report, mode):
    return report.model_copy(update={"map": report.map.model_copy(update={"mode": MapMode(mode)})})


@pytest.mark.parametrize("mode, rows, distinct, points", [
    ("auto", 6397, 6396, True), ("auto", 100, 90, True), ("auto", 100, 89, False), ("auto", 0, 0, False),
    ("points", 100, 1, True), ("aggregate", 100, 100, False),
    ("points", q.MAX_CELLS + 1, 10, False), ("auto", q.MAX_CELLS + 1, q.MAX_CELLS + 1, False),
])
def test_points_or_cells_by_mode_and_by_how_unique_the_places_are(places, mode, rows, distinct, points):
    assert q.map_points_fit(_with_mode(places, mode), {"yb_rows": rows, "yb_0": distinct}) is points


def test_an_unknown_map_mode_is_refused():
    with pytest.raises(ReportError, match="map.mode"):
        parse_report(MAP_YAML + "map: {lat: lat, lon: lon, mode: dots}")
    assert parse_report(MAP_YAML + "map: {lat: lat, lon: lon}").map.mode == "auto"


@pytest.mark.parametrize("agg, column", [(A.SUM, "yb_s"), (A.AVG, "yb_s"), (A.MAX, "yb_max")])
def test_points_are_the_filtered_rows_with_their_own_value(ws, places, agg, column):
    flt = [q.Filter("city", "in", ("Lille",))]
    m = q.Measure("power_kw", agg)
    points = _run(ws, places, q.map_points(places, DUCK, {}, flt, m))
    levels = _run(ws, places, q.map_levels(places, DUCK, {}, flt)).iloc[0]
    whole = _run(ws, places, q.aggregate(places, DUCK, {}, flt, measures=[q.Measure("power_kw", A.SUM)]))
    assert len(points) == levels["yb_rows"] and (points["yb_n"] == 1).all() and points["yb_label"].is_unique
    assert points[column].sum() == pytest.approx(float(whole.iloc[0, -1]))


def test_points_skip_rows_without_a_place_and_keep_those_without_a_value(ws):
    report = parse_report("""
id: m
title: M
sql: >
  select * from (values (1.0, 2.0, 5.0), (1.0, 2.0, null), (null, 2.0, 7.0)) t(lat, lon, v)
result_columns: [{name: lat, type: number}, {name: lon, type: number}, {name: v, type: number, measures: [avg]}]
map: {lat: lat, lon: lon, mode: points}
""")
    m = q.Measure("v", A.AVG)
    points = run(engine_for("duckdb:///:memory:"), q.map_points(report, DUCK, {}, measure=m))
    data = maps.payload(points, report.map, maps.map_measure("v", A.AVG, "Average of v"), "Rows", "#2a78d6", "sig",
                        points=True, value_label="v")
    assert sorted(data["cells"]["s"], key=str) == [5.0, None] and sorted(data["cells"]["c"]) == [0, 1]
    assert data["points"] and data["value_label"] == "v" and data["range"] == [5.0, 6.0]


def test_points_refuse_what_the_map_refuses(places):
    with pytest.raises(q.NotAllowed, match="cannot show a median"):
        q.map_points(places, DUCK, {}, measure=q.Measure("power_kw", A.MEDIAN))


def test_the_earthquake_example_draws_each_earthquake(monkeypatch):
    from pathlib import Path

    folder = Path(__file__).parent.parent / "examples" / "gallery" / "earthquakes"
    monkeypatch.chdir(folder)
    report = parse_report((folder / "report.yml").read_text(encoding="utf-8"))
    engine = engine_for("duckdb:///:memory:")
    levels = run(engine, q.map_levels(report, DUCK, {})).iloc[0].to_dict()
    assert q.map_points_fit(report, levels)
    assert len(run(engine, q.map_points(report, DUCK, {}))) == levels["yb_rows"] == 6397


def test_points_held_as_text_are_placed_as_numbers():
    # SQLite and MySQL may hold a number field as text; compared as text, 9.5 is past 48.85.
    points = pd.DataFrame({"yb_lat": ["48.85", "9.5", "?"], "yb_lon": ["2.0", "10.0", "1"], "yb_n": [1, 1, 1],
                           "yb_max": ["5", None, "7"]})
    spec = parse_report(MAP_YAML + "map: {lat: lat, lon: lon}").map
    data = maps.payload(points, spec, maps.map_measure("x", A.MAX, "Max of x"), "Rows", "#2a78d6", "s", points=True)
    assert data["bounds"] == [[2.0, 9.5], [10.0, 48.85]]
    assert data["cells"]["lat"] == [48.85, 9.5] and data["cells"]["mx"] == [5.0, None]


def test_the_mode_reads_in_any_case_and_dumps_as_text():
    spec = parse_report(MAP_YAML + "map: {lat: lat, lon: lon, mode: Points}").map
    assert spec.mode is MapMode.POINTS
    assert spec.model_dump(mode="json", exclude_defaults=True) == {"lat": "lat", "lon": "lon", "mode": "points"}


def test_the_colour_below_zero_is_not_the_circles():
    assert maps.negative("#2A78D6") == maps.negative("#174D98") == maps.NEGATIVES[0]
    assert maps.negative("#EB6834")[1] == maps.negative("#e8590c")[1] == "purple"
    assert maps.negative("#6a3d9a")[1] == "orange"


def test_the_map_opens_on_the_places_that_exist():
    cells = pd.DataFrame({"yb_lat": [45.0, 950.0], "yb_lon": [1.0, 2.0], "yb_n": [1, 1]})
    spec = parse_report(MAP_YAML + "map: {lat: lat, lon: lon}").map
    rows = maps.map_measure("*", A.COUNT, "Row count")
    assert maps.payload(cells, spec, rows, "Rows", "#2a78d6", "s")["bounds"] == [[1.0, 45.0], [1.0, 45.0]]
    assert maps.payload(cells[1:], spec, rows, "Rows", "#2a78d6", "s")["bounds"] == [[-10.0, 35.0], [30.0, 60.0]]
