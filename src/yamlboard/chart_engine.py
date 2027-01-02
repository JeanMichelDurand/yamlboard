"""Which engine draws the board's charts, chosen for the whole board (``--charts``, ``$YAMLBOARD_CHARTS``), and the
one place a page draws a chart through it. Vega-Lite (``charts``) is the default; ``charts_plotly`` draws the same
chart with Plotly.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from yamlboard import keep
from yamlboard.i18n import language, tr

VEGA, PLOTLY = "vega", "plotly"
ENGINES = (VEGA, PLOTLY)
VAR = "YAMLBOARD_CHARTS"
# yamlboard lite has no environment to set: its build writes the engine into this file of the page.
MARKER = "chart_engine.txt"
# The charts last drawn, and the rows they are drawn from once filled (``filled``): a chart is 5 to 20 kB with the rows of a
# usual chart, its filled rows 3 to 12, and 45 of 100 series over 13 months. Plotly's chart of those is 112.
_DRAWN = keep.Keep(size=32 * 2**20, seconds=3600)
PAGE_HEIGHT, PAGE_LIMIT = 300, 560  # pixels: a chart on the Reports page, at least; past the limit (a map's) it scrolls


def engine() -> str:
    """``$YAMLBOARD_CHARTS``, else the lite build's choice, else Vega-Lite."""
    marker = Path(__file__).with_name(MARKER)
    name = os.environ.get(VAR) or (marker.read_text(encoding="utf-8").strip() if marker.is_file() else VEGA)
    if name not in ENGINES:
        raise ValueError(f"{VAR}={name!r}: one of {', '.join(ENGINES)}")
    return name


def reports_clicks(kind: Any) -> bool:
    """Whether a click on a mark of a ``kind`` chart reaches the app: Streamlit reports none on a Plotly pie, which
    fires ``plotly_click`` but selects nothing (seen in Chrome, Streamlit 1.64.0, 2026-12-24)."""
    return engine() == VEGA or not kind.one_dimension


def click_hint(drawn: bool, share: bool = False, over: bool = False) -> str:
    """What the page says a click filters on; ``drawn``: a chart of several measures; ``share``: a share line is
    drawn, which no click filters on; ``over``: measures over a split one, whose points filter on their row group."""
    if over:
        return (tr("Click a bar to filter the report on it, or a point of a line over it to filter on its row group.")
                if engine() == PLOTLY else tr("Click a bar or its legend entry to filter the report on it, or a point of a line "
                                              "over it to filter on its row group."))
    if share:
        return (tr("Click a column to filter the report on it (not the share line).") if engine() == PLOTLY else
                tr("Click a column or its legend entry to filter the report on it (not the share line)."))
    if drawn:
        return tr("Click a column or a bar to filter the report on its row group.")
    if engine() == PLOTLY:  # a click on its legend hides the series, in the browser only
        return tr("Click a bar or a point of a line to filter the report on it.")
    return tr("Click a bar, a slice, a line or a legend entry to filter the report on it.")


NAMED = "yb:named"  # the session's: the split values each chart last named, with their colours


def named(where: str, df: Any, kind: Any, report: Any, x: str, measures: Any, color: str | None, x_grain: Any, color_grain: Any,
          colors: Any = None) -> dict[str, str] | None:
    """``charts.largest`` for the chart at ``where`` on the page: those it named before stay while they are shown, so that a colour
    does not pass from one to another as the period changes. Not those that were given a colour: taken back, it is gone."""
    import streamlit as st

    from yamlboard import charts

    shown = charts._measures(measures)
    kept, about = st.session_state.setdefault(NAMED, {}), (where, report.id, color, shown[0].alias, theme_side())
    found = charts.largest(df, kind, report, x, shown, color, x_grain, color_grain, colors, kept.get(about))
    if found and color:
        given = {**report.field_map[color].colors, **(colors or {})}
        kept[about] = {v: hue for v, hue in found.items() if v not in given}
    return found


def theme_side() -> str:
    from yamlboard import theme

    return theme.mode()


def cell_key(name: str) -> str | None:
    """The key of a chart that a page may draw twice: Streamlit refuses two Plotly charts that are the same and have
    none. Vega-Lite needs none, and a chart without one keeps its height (``show``)."""
    return name if engine() == PLOTLY else None


def show_gantt(bars: Any, report: Any, colors: Any = None, legend_width: int | None = None,
               height: int | None = None, key: str | None = None) -> None:
    """Draw a Gantt chart (``gantt.bars``), as high as its lines, scrolling past ``height`` pixels. ``key``: as
    ``cell_key`` gives it."""
    import streamlit as st

    from yamlboard import charts, gantt

    limit, width = height or gantt.HEIGHT, legend_width or charts.LEGEND_WIDTH
    tall = gantt.height(bars, report, width)
    with st.container(height=limit, border=False) if tall > limit else st.container():
        if engine() == PLOTLY:
            from yamlboard import charts_plotly

            st.plotly_chart(charts_plotly.gantt(bars, report, colors, width), height=tall, key=key)
        else:
            named = tr("Gantt chart: Schedule by {field}", field=report.field_map[report.gantt.label].title)
            st.altair_chart(_named(charts.narrow_legends(charts.drawable(gantt.build(bars, report, colors, width)), width), named))


def _refused(_df: Any, kind: Any, report: Any, x: str, measure: Any, color: str | None = None, x_grain: Any = None,
             color_grain: Any = None, *_: Any, fmt: Any = None, **__: Any) -> str | None:
    """Why ``charts.build``'s chart is not drawn (``charts.adds_up``); None: it is."""
    from yamlboard import charts

    return charts.adds_up(report, kind, measure, color, fmt, x, x_grain, color_grain)


def show(*args: Any, key: str | None = None, on_pick: Callable[[Any], None] | None = None,
         height: int | str = "content", legend_width: int | None = None, **kwargs: Any) -> None:
    """Draw the chart of ``charts.build(*args, **kwargs)`` on the page. ``on_pick``: called on a click with what it
    picked, as ``charts.picked`` reads it; none: the chart reports no click."""
    import streamlit as st

    from yamlboard import charts  # here: the CLI reads this module and needs no pandas or Altair

    if why := _refused(*args, **kwargs):
        st.info(why, icon=":material/functions:")
        return
    df, kind, report, x, measure, color = (*args, None)[:6]
    colors = args[8] if len(args) > 8 else kwargs.get("colors")
    least = charts.bars_height(df, kind, report, x, charts._measures(measure), color, legend_width or charts.LEGEND_WIDTH, colors)
    limit = PAGE_LIMIT if height == "content" else height
    if least and least > (PAGE_HEIGHT if height == "content" else height):  # as high as its labels need, scrolling past the limit
        with st.container(height=limit, border=False) if least > limit else st.container():
            _draw(args, key, on_pick, least, legend_width, True, kwargs)
        return
    _draw(args, key, on_pick, height, legend_width, least is not None, kwargs)


def _named(chart: Any, name: str) -> Any:
    """``chart`` with ``name``, what it shows, for a screen reader (else Streamlit's: "Vega visualization"), and with
    axes and a legend that read: Streamlit's light grey has a contrast of 3.7 on white (1.64.0)."""
    from yamlboard import theme

    ink = theme.soft()
    return chart.properties(description=name).configure_axis(
        labelColor=ink, titleColor=ink).configure_legend(labelColor=ink, titleColor=ink)


def _draw(args: tuple[Any, ...], key: str | None, on_pick: Callable[[Any], None] | None, height: int | str,
          legend_width: int | None, every_label: bool, kwargs: dict[str, Any]) -> None:
    """The chart, ``height`` high. ``every_label``: it is high enough for the label of each bar, and leaves none out."""
    import streamlit as st

    from yamlboard import charts

    if engine() == PLOTLY:
        from yamlboard import charts_plotly

        name = keep.key("plotly", _bare(args[0]), args[1:], kwargs, every_label, _around())
        charts_plotly.show(*args, key=key, on_pick=on_pick, height=height, every_label=every_label,
                           kept=lambda make: _DRAWN.get(name, make), **kwargs)
        return
    own_height = key is None and height != "content"  # a chart alone, or a dashboard's cell: its height is part of the chart

    def make() -> Any:
        chart = charts.drawable(charts.build(*args, selectable=on_pick is not None,
                                             legend_width=legend_width or charts.LEGEND_WIDTH, **kwargs))
        chart = charts.narrow_legends(chart, legend_width or charts.LEGEND_WIDTH)
        _, kind, report, x, measure, color, x_grain, color_grain = (*args, None, None, None)[:8]
        what = charts.title(report, measure, x, x_grain, None if kind.one_dimension else color, color_grain)
        chart = _named(chart, tr("{kind} chart: {what}", kind=charts.chart_name(kind), what=what))
        if len(charts._measures(measure)) > 1:  # "Average of … and average of …", upright: a long one left the marks no height
            chart = chart.configure_axisY(titleLimit=(PAGE_HEIGHT if height == "content" else height) // 2)
        if every_label:  # Vega drops every other one from about 19 px a bar (Chromium, 2026-12-30)
            chart = chart.configure_axisYBand(labelOverlap=False, labelFlush=False, labelBound=False)  # nor moves the first
        return chart.properties(height=height) if own_height else chart

    options: dict[str, Any] = {} if key is None else {
        "key": key, "height": height, "on_select": (lambda: on_pick(st.session_state[key].selection)) if on_pick else "ignore"}
    if (written := _writer()) is None:
        st.altair_chart(make(), **options)
        return
    name = keep.key(_bare(args[0]), args[1:], kwargs, on_pick is not None, legend_width, every_label, own_height and height,
                    _around())
    st.vega_lite_chart(_DRAWN.get(name, lambda: written(make())), **options)


def _writer() -> Callable[[Any], dict[str, Any]] | None:
    """Streamlit's own step from an Altair chart to what it sends, most of the time a chart takes; None in a Streamlit that
    has it no more: the charts are then made again each time. Without it a chart's rows would go as text, not as Arrow."""
    from streamlit.elements import vega_charts

    return getattr(vega_charts, "_convert_altair_to_vega_lite_spec", None)


def filled(fill: Callable[..., Any], frames: Sequence[Any], kind: Any, report: Any, x: str, measures: Sequence[Any], color: str | None,
           x_grain: Any, empty: Any, span: Any, trim: bool) -> Any:
    """``fill(*frames, kind, …)``, ``charts.fill`` or ``charts.fill_split``, made once while its rows and all it is made from are the
    same. A span counts by the quarters of an hour, or the minutes of a chart by minute, it begins and ends in, now at the latest: no
    period begins inside one, and the end of "Last 7 days" moves with the clock."""
    from yamlboard.schema import Grain

    at = None
    if x_grain is not None and span and not trim and report.field_map[x].type.temporal:
        start, at = span[0], min(span[1], report.field_map[x].now())
        if start <= at:  # else there is no period to fill, and there must not be one for both being in the same quarter
            start, at = (t.replace(minute=t.minute if x_grain is Grain.MINUTE else t.minute // 15 * 15, second=0, microsecond=0) for t in (start, at))
        span = (start, at)
    parts = (kind, report, x, measures, color, x_grain, empty, span, at, trim)
    return _DRAWN.get(keep.key("filled", fill.__name__, [_bare(df) for df in frames], parts), lambda: fill(*map(_bare, frames), *parts))


def _bare(df: Any) -> Any:
    """``df`` without the notes of its run (its id, when it was read), which no chart shows."""
    out = df.copy(deep=False)
    out.attrs = {}
    return out


def _around() -> tuple[Any, ...]:
    """What a chart is made from besides its arguments: the reader's language and the colours of the side they see."""
    from yamlboard import theme

    return language(), theme.series(), theme.line(), theme.ink(), theme.soft(), theme.others()
