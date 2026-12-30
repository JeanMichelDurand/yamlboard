"""The Map view: a report's rows on a map, each a point or gathered by zoom.

When nearly every row has a place of its own (``query.map_points_fit``, or ``map: {mode: points}``), each row is a
point, sized or coloured by its own value of the measure, and nothing is gathered. Otherwise the
database groups the rows into the cells of a grid (``query.map_cells``), as fine as ``query.MAX_CELLS`` cells allow: every
distinct place when they are fewer. The browser then gathers the cells into clusters by zoom (MapLibre's own clustering): zoomed out, a circle per area; zoomed in, the cells, then the points. A cluster adds
its cells' parts up (rows, sums, counts, mins, maxes), so its measure is the one of its rows, an average included.

A count or a sum sizes the circles; an average, a min or a max colours them, sized by their rows. A click on a
cluster zooms into it. A custom component (Streamlit's v2), inline; MapLibre GL JS from a CDN, the background from
the report's raster tiles: the browser needs the internet, the server does not.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

import pandas as pd
import streamlit as st

from yamlboard import theme
from yamlboard.formats import NUMBER_STYLES, PLAIN, Formats
from yamlboard.i18n import SPEAK_JS, mark, tr, words
from yamlboard.schema import Aggregation, MapDef

MAPLIBRE = "https://unpkg.com/maplibre-gl@5.6.0/dist/maplibre-gl"  # .js and .css
# Their hashes in the npm package: the browser refuses any other file. A new version takes new ones: ``npm pack
# maplibre-gl@VERSION``, then ``openssl dgst -sha384 -binary FILE | base64`` on package/dist's two files.
INTEGRITY = {"js": "sha384-GfxBM9x46BaAFxtCq39Fxir8fNZ4VDnwgfi6Kzi5/F1tAFsm0amuuV8kd+Pxzuf/",
             "css": "sha384-Nq6PQ+9vJPvw7U/VfDELyrWoGQMsy0gi6QShhaSrGzkpF5KkM40csg2leky+YMTd"}
HEIGHT = 560  # pixels

HTML = """
<div class="map"></div>
"""

CSS = """
.map { width: 100%; height: 560px; border-radius: var(--st-base-radius, 0.5rem); overflow: hidden;
       font-family: var(--st-font); }
.maplibregl-popup-content { font-family: var(--st-font); font-size: 13px; color: #222; padding: 6px 10px; }
.maplibregl-popup-content b { font-weight: 600; }
"""

JS = SPEAK_JS + """
// MapLibre once per page: a script tag in the document, its stylesheet in each component's shadow root.
function loadMaplibre(base, integrity) {
  if (!window.__ybMaplibre) {
    window.__ybMaplibre = new Promise((resolve, reject) => {
      if (window.maplibregl) { resolve(window.maplibregl); return }
      const s = document.createElement("script")
      s.src = base + ".js"; s.integrity = integrity; s.crossOrigin = "anonymous"
      s.onload = () => resolve(window.maplibregl)
      s.onerror = () => { window.__ybMaplibre = null; reject(new Error("cannot load " + s.src + ", or it is not the file expected")) }
      document.head.appendChild(s)
    })
  }
  return window.__ybMaplibre
}

const maps = new WeakMap()  // parentElement -> { map, box, signature, data, popup, placed: it has shown rows }
const FIT = { padding: 40, maxZoom: 13 }

// A feature's measure, for a cell as for a cluster (whose parts its cells added up).
function valueExpr(kind) {
  if (kind === "count_field") return ["get", "c"]
  if (kind === "sum") return ["get", "s"]
  if (kind === "avg") return ["case", [">", ["get", "c"], 0], ["/", ["get", "s"], ["get", "c"]], 0]
  if (kind === "min") return ["get", "mn"]
  if (kind === "max") return ["get", "mx"]
  return ["get", "n"]
}

function geojson(d) {
  const features = d.lat.map((lat, i) => {
    const p = { n: d.n[i] }
    if (d.s) p.s = d.s[i] ?? 0
    if (d.c) p.c = d.c[i] ?? 0
    if (d.mn) p.mn = d.mn[i]
    if (d.mx) p.mx = d.mx[i]
    if (d.label && d.n[i] === 1 && d.label[i] !== null) p.label = String(d.label[i])
    return { type: "Feature", geometry: { type: "Point", coordinates: [d.lon[i], lat] }, properties: p }
  })
  return { type: "FeatureCollection", features }
}

function clusterProperties(kind) {
  const props = {}
  if (kind === "sum" || kind === "avg") props.s = ["+", ["get", "s"]]
  if (kind === "count_field" || kind === "avg") props.c = ["+", ["get", "c"]]
  if (kind === "min") props.mn = ["min", ["get", "mn"]]
  if (kind === "max") props.mx = ["max", ["get", "mx"]]
  props.n = ["+", ["get", "n"]]
  return props
}

let marks = [" ", "."]  // the board's thousands separator and decimal point
function fmt(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–"
  const a = Math.abs(v), short = (x) => x.toFixed(1).replace(".", marks[1])
  if (a >= 1e9) return short(v / 1e9) + " bn"
  if (a >= 1e6) return short(v / 1e6) + " M"
  if (a >= 1e4) return short(v / 1e3) + " k"
  return Number.isInteger(v) ? v.toLocaleString("en").replace(/,/g, marks[0]) : v.toFixed(2).replace(".", marks[1])
}

function featureValue(kind, p) {
  if (kind === "count_field") return p.c
  if (kind === "sum") return p.s
  if (kind === "avg") return p.c > 0 ? p.s / p.c : null
  if (kind === "min") return p.mn
  if (kind === "max") return p.mx
  return p.n
}

// Points mode: a point's own value, null when its row has none.
function pointValue(d, i) {
  const c = d.cells
  if (d.kind === "sum" || d.kind === "avg") return c.s[i]
  if (d.kind === "min") return c.mn[i]
  if (d.kind === "max") return c.mx[i]
  if (d.kind === "count_field") return c.c[i] || null
  return null
}

function pointsGeojson(d) {
  const data = geojson(d.cells)
  data.features.forEach((f, i) => {
    const v = pointValue(d, i)
    if (v !== null) f.properties.v = v
  })
  return data
}

// Points mode's colour and radius: a count of rows has nothing to tell two rows apart, a field's count greys the rows
// without it, a sum sizes (area; below zero, in a colour of its own), others do both.
function pointsPaint(d) {
  const has = ["has", "v"], v = ["get", "v"]
  if (d.kind === "count") return { color: d.color, radius: 5 }
  if (d.kind === "count_field") return { color: ["case", has, d.color, "#999999"], radius: ["case", has, 5, 3] }
  if (d.kind === "sum") {
    const top = d.cells.s.reduce((a, b) => Math.max(a, Math.abs(b ?? 0)), 0) || 1
    return { color: ["case", ["!", has], "#999999", ["<", v, 0], d.negative, d.color],
             radius: ["case", has, ["interpolate", ["linear"], ["sqrt", ["abs", v]], 0, 3, Math.sqrt(top), 16], 3] }
  }
  return { color: ["case", has, ["interpolate", ["linear"], v, d.range[0], d.ramp[0], d.range[1], d.ramp[1]], "#999999"],
           radius: ["case", has, ["interpolate", ["linear"], v, d.range[0], 3, d.range[1], 12], 3] }
}

// The values the reader looks for on top: high, or low for a min. Those without one at the bottom.
function pointsOrder(d) {
  const v = ["get", "v"]
  return ["case", ["has", "v"], d.kind === "min" ? ["-", 0, v] : d.kind === "sum" ? ["abs", v] : v, -1e300]
}

function sourceData(d) { return d.points ? pointsGeojson(d) : geojson(d.cells) }

function cellsColor(d) {
  return d.additive ? d.color
    : ["interpolate", ["linear"], valueExpr(d.kind), d.range[0], d.ramp[0], d.range[1], d.ramp[1]]
}

function addPoints(map, d) {
  map.addSource("cells", { type: "geojson", data: sourceData(d) })
  const { color, radius } = pointsPaint(d)
  map.addLayer({ id: "points", type: "circle", source: "cells",
    layout: { "circle-sort-key": pointsOrder(d) },
    paint: { "circle-color": color, "circle-radius": radius, "circle-opacity": 0.7,
             "circle-stroke-color": "#ffffff", "circle-stroke-width": 0.5 } })
}

function addLayers(map, d) {
  if (d.points) { addPoints(map, d); return }
  const size = d.additive ? valueExpr(d.kind) : ["get", "n"]
  map.addSource("cells", {
    type: "geojson", data: geojson(d.cells), cluster: true, clusterRadius: 48, clusterMaxZoom: 16,
    clusterProperties: clusterProperties(d.kind),
  })
  map.addLayer({ id: "points", type: "circle", source: "cells", paint: {
    "circle-color": cellsColor(d), "circle-opacity": 0.75, "circle-stroke-color": "#ffffff", "circle-stroke-width": 1,
    "circle-radius": ["interpolate", ["linear"], ["sqrt", ["max", size, 0]], 0, 4, 1, 6],
  } })
  rescale(map, d)
}

// New data on the same map, which keeps the reader's zoom and place: the layers are drawn again only when they differ.
function update(map, before, d) {
  if (before.kind !== d.kind || before.points !== d.points || before.color !== d.color) {
    map.removeLayer("points")
    map.removeSource("cells")
    addLayers(map, d)
    return
  }
  map.getSource("cells").setData(sourceData(d))
  if (d.points) {
    const { color, radius } = pointsPaint(d)
    map.setPaintProperty("points", "circle-color", color)
    map.setPaintProperty("points", "circle-radius", radius)
  } else map.setPaintProperty("points", "circle-color", cellsColor(d))
}

// Circles from 5 to 30 px, the largest one in view the largest: the scale follows the zoom.
function rescale(map, d) {
  if (d.points || !map.getLayer("points")) return
  const size = d.additive ? valueExpr(d.kind) : ["get", "n"]
  let top = 0
  for (const f of map.queryRenderedFeatures({ layers: ["points"] })) {
    const p = f.properties
    const v = d.additive ? featureValue(d.kind, p) : p.n
    if (v > top) top = v
  }
  if (top <= 0) return
  map.setPaintProperty("points", "circle-radius",
    ["interpolate", ["linear"], ["sqrt", ["max", size, 0]], 0, 5, Math.sqrt(top), 30])
}

function popupHtml(d, p, others) {
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c])
  const lines = []
  if (p.label !== undefined) lines.push("<b>" + esc(p.label) + "</b>")
  if (d.points) {
    if (d.kind === "count") {
      if (!lines.length) lines.push(t("1 row"))
    } else if (d.kind === "count_field") lines.push(esc(d.measure_label) + ": " + fmt(p.c))
    else lines.push(esc(d.value_label) + ": " + fmt(p.v))
    if (others > 0) lines.push("<i>" + esc(t("and {n} more here", { n: others })) + "</i>")
    return lines.join("<br>")
  }
  lines.push(esc(d.rows_label) + ": " + fmt(p.n))
  if (d.kind !== "count") lines.push(esc(d.measure_label) + ": " + fmt(featureValue(d.kind, p)))
  if (p.cluster) lines.push("<i>" + esc(t("Click to zoom in")) + "</i>")
  return lines.join("<br>")
}

export default function (component) {
  const { data, parentElement } = component
  marks = data.marks || marks
  const box = parentElement.querySelector(".map")
  if (!box || !data) return
  words = data.words
  if (box.style.height !== data.height) {  // full screen and back
    box.style.height = data.height
    maps.get(parentElement)?.map.resize()
  }
  if (!parentElement.querySelector("link[data-maplibre]")) {
    const link = document.createElement("link")
    link.rel = "stylesheet"; link.integrity = data.integrity.css; link.crossOrigin = "anonymous"
    link.href = data.maplibre + ".css"; link.dataset.maplibre = "1"
    parentElement.appendChild(link)
  }
  const signature = JSON.stringify([data.signature, data.points, data.kind, data.color, data.tiles])
  const known = maps.get(parentElement)
  if (known && known.box === box && known.signature === signature) return  // same cells: keep the user's view
  loadMaplibre(data.maplibre, data.integrity.js).then((maplibregl) => {
    let state = maps.get(parentElement)
    if (state && state.box !== box) { state.map.remove(); state = null }  // drawn again from scratch
    if (state && state.signature === signature) return
    if (state && state.data.tiles === data.tiles) {
      const before = state.data
      state.signature = signature
      state.data = data  // still loading: drawn on load
      state.popup.remove()
      if (state.map.getSource("cells")) update(state.map, before, data)
      if (!state.placed && data.cells.lat.length) state.map.fitBounds(data.bounds, { ...FIT, animate: false })
      state.placed ||= data.cells.lat.length > 0
      return
    }
    if (state) state.map.remove()
    const map = new maplibregl.Map({
      container: box,
      style: { version: 8, sources: { tiles: { type: "raster", tiles: [data.tiles], tileSize: 256,
                                                attribution: data.attribution } },
               layers: [{ id: "tiles", type: "raster", source: "tiles" }] },
      bounds: data.bounds, fitBoundsOptions: FIT, attributionControl: { compact: true },
      renderWorldCopies: false,  // one world, not three side by side on a wide box zoomed out
    })
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right")
    map.addControl(new maplibregl.ScaleControl(), "bottom-left")
    const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10 })
    state = { map, box, signature, data, popup, placed: data.cells.lat.length > 0 }
    maps.set(parentElement, state)
    map.on("load", () => addLayers(map, state.data))
    map.on("moveend", () => rescale(map, state.data))
    map.on("sourcedata", (e) => { if (e.sourceId === "cells" && e.isSourceLoaded) rescale(map, state.data) })
    map.on("mousemove", "points", (e) => {
      map.getCanvas().style.cursor = "pointer"
      const f = e.features[0]
      popup.setLngLat(f.geometry.coordinates).setHTML(popupHtml(state.data, f.properties, e.features.length - 1)).addTo(map)
    })
    map.on("mouseleave", "points", () => { map.getCanvas().style.cursor = ""; popup.remove() })
    map.on("click", "points", async (e) => {
      const f = e.features[0]
      if (!f.properties.cluster) return
      const zoom = await map.getSource("cells").getClusterExpansionZoom(f.properties.cluster_id)
      map.easeTo({ center: f.geometry.coordinates, zoom })
    })
  }).catch((err) => { box.textContent = t("The map library could not be loaded: {why}", { why: err.message }) })
}
"""

ADDITIVE = (Aggregation.COUNT, Aggregation.SUM)
RAMP = ("#c6dbef", "#08306b")  # a colour scale's low and high ends
# The columns of a map's places, as its table titles them.
TABLE = {"yb_lat": mark("Latitude"), "yb_lon": mark("Longitude"), "yb_label": mark("Label"), "yb_n": mark("Rows"),
         "yb_s": mark("Sum"), "yb_c": mark("Count"), "yb_min": mark("Min"), "yb_max": mark("Max")}
# A point's sum below zero, named in the caption: the first far enough from the circles' own colour.
NEGATIVES = (("#e8590c", mark("orange")), ("#6a3d9a", mark("purple")))
POINTS_RAMP = ("#fd8d3c", "#7f0000")  # for points, a few pixels wide: the blues' low end is lost on the tiles' water


@dataclass(frozen=True)
class MapMeasure:
    """What the circles show: ``kind`` (count: the rows; count_field, sum, avg, min, max: a field's) and its label."""
    kind: str
    label: str

    @property
    def additive(self) -> bool:
        return self.kind in ("count", "count_field", "sum")


def map_measure(field: str, aggregation: Aggregation, label: str) -> MapMeasure:
    if field == "*":
        return MapMeasure("count", label)
    if not isinstance(aggregation, Aggregation):  # a report's own, additive: the cells' values add up
        return MapMeasure("sum", label)
    return MapMeasure("count_field" if aggregation is Aggregation.COUNT else aggregation.value, label)


MEASURED = ("yb_s", "yb_min", "yb_max")  # the columns of ``q.map_cells`` that hold the measure


def _column(cells: pd.DataFrame, name: str) -> list[Any] | None:
    """A column as JSON-ready values (None for an empty one), or None if the result lacks it."""
    if name not in cells.columns:
        return None
    values = cells[name]
    if pd.api.types.is_numeric_dtype(values) or values.map(lambda v: v is None or isinstance(v, int | float)).all():
        values = pd.to_numeric(values, errors="coerce").astype(float)
    return [None if pd.isna(v) else (v.item() if hasattr(v, "item") else v) for v in values]


def payload(cells: pd.DataFrame, spec: MapDef, measure: MapMeasure, rows_label: str, color: str,
            signature: str, points: bool = False, value_label: str = "") -> dict[str, Any]:
    """The component's data: the cells (``points``: the rows) as columns, the measure, the colours, the bounds to
    open on. ``value_label``: what a single row's value is called."""
    if points:  # raw columns, that SQLite and MySQL may hold as text (the cells' avg() and sum() gave numbers)
        numbers = [c for c in ("yb_lat", "yb_lon", "yb_s", "yb_c", "yb_min", "yb_max") if c in cells.columns]
        cells = cells.assign(**{c: pd.to_numeric(cells[c], errors="coerce") for c in numbers})
        cells = cells.dropna(subset=["yb_lat", "yb_lon"])
    columns = {"lat": "yb_lat", "lon": "yb_lon", "n": "yb_n", "s": "yb_s", "c": "yb_c", "mn": "yb_min",
               "mx": "yb_max", "label": "yb_label"}
    data = {k: _column(cells, v) for k, v in columns.items()}
    data = {k: v for k, v in data.items() if v is not None}
    data["n"] = [int(n) for n in data.get("n", [])]
    # MapLibre refuses a latitude past 90: such a row is off the map, and out of what it opens on.
    lat, lon = cells["yb_lat"], cells["yb_lon"]
    placed = cells[lat.between(-90, 90) & lon.between(-180, 180)] if len(cells) else cells
    if placed.empty:
        bounds = [[-10.0, 35.0], [30.0, 60.0]]
    else:
        bounds = [[float(placed["yb_lon"].min()), float(placed["yb_lat"].min())],
                  [float(placed["yb_lon"].max()), float(placed["yb_lat"].max())]]
    values = value_range(cells, measure)
    return {"cells": data, "kind": measure.kind, "additive": measure.additive, "measure_label": measure.label,
            "rows_label": rows_label, "color": color, "ramp": list(theme.scale() or (POINTS_RAMP if points else RAMP)), "range": values, "bounds": bounds,
            "tiles": spec.tiles, "attribution": spec.attribution, "maplibre": MAPLIBRE, "integrity": INTEGRITY, "signature": signature,
            "points": points, "negative": negative(color)[0], "value_label": value_label or measure.label}


def negative(color: str) -> tuple[str, str]:
    """The colour of the points below zero, and its name, for circles drawn in ``color``."""
    def rgb(c: str) -> list[int]:
        return [int(c[i:i + 2], 16) for i in (1, 3, 5)]

    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        return NEGATIVES[0]
    return max(NEGATIVES, key=lambda n: (min(120.0, math.dist(rgb(n[0]), rgb(color))), n is NEGATIVES[0]))


def below_zero(cells: pd.DataFrame) -> bool:
    """Whether a point's sum is negative; a value that is no number (SQLite holds any text) has none."""
    return "yb_s" in cells and bool((pd.to_numeric(cells["yb_s"], errors="coerce") < 0).any())


def value_range(cells: pd.DataFrame, measure: MapMeasure) -> list[float]:
    """The colour scale's ends: the lowest and highest cell values (a cluster's average, min or max lies between)."""
    if measure.additive or cells.empty:
        return [0.0, 1.0]
    if measure.kind == "avg":
        c = pd.to_numeric(cells["yb_c"]).replace(0, float("nan"))
        values = pd.to_numeric(cells["yb_s"]) / c
    else:
        values = pd.to_numeric(cells["yb_" + measure.kind])
    values = values.dropna()
    if values.empty:
        return [0.0, 1.0]
    lo, hi = float(values.min()), float(values.max())
    return [lo, hi if hi > lo else lo + 1.0]


def map_chart(cells: pd.DataFrame, spec: MapDef, measure: MapMeasure, *, key: str, rows_label: str | None = None,
              color: str = "#2A78D6", signature: str = "", height: int | str = HEIGHT,
              points: bool = False, value_label: str = "", fm: Formats = PLAIN) -> None:
    """``cells`` (``query.map_cells``' result) on a map, clustered by zoom; with ``points``, ``query.map_points``'
    rows, each drawn. ``signature`` names the query: the map keeps its zoom and place over reruns with the same
    one. ``height``: pixels, or a CSS length
    (``calc(100vh - 200px)``)."""
    # Registered on each call, as sort_table: the registry is the runtime's (each AppTest has its own).
    component = st.components.v2.component("yamlboard_map", html=HTML, css=CSS, js=JS)
    data = payload(cells, spec, measure, rows_label or tr("Rows"), color, signature, points, value_label) | {
        "height": f"{height}px" if isinstance(height, int) else height, "words": words(JS),
        "marks": list(NUMBER_STYLES[fm.numbers]) if fm.numbers else [" ", "."]}
    component(data=data, key=key, height=height if isinstance(height, int) else "content")
