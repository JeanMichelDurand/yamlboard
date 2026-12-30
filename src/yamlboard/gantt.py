"""The Gantt view: a bar per row from its start to its end, on the line its label names, over what was planned.

``bars`` reads the rows of ``query.gantt_rows`` into instants and tooltip texts, the same for both engines; ``build``
draws them with Vega-Lite, ``charts_plotly.gantt`` with Plotly. Every instant is UTC.

A date's end is a whole day: a task from Monday to Friday ends on Friday night. A row with no end is still going on:
its bar stops now. An end in the year 9999, as many tools write "none", is no end.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import altair as alt
import pandas as pd

from yamlboard import charts, formats, theme, times
from yamlboard.formats import Formats
from yamlboard.i18n import known, mark, number, tr, trn
from yamlboard.schema import EMPTY, FieldType, Report

LINE, AXIS, LEGEND_ROW = 26, 50, 22  # pixels: a line's height, the time axis's with its margins, a legend row's
HEIGHT = 560  # pixels: the card's chart at most, as a map's; more lines scroll
PLANNED = "#c9d0d8"  # the bar of what was planned, behind
FOREVER = 9999
DAY = pd.Timedelta(days=1)
# The columns of ``Bars.rows`` a tooltip shows, with their titles; the label's and the colour's are the fields'.
TIPS = {"from": mark("Start"), "to": mark("End"), "lasts": mark("Duration"), "planned": mark("Planned")}


@dataclass(frozen=True)
class Bars:
    """What a Gantt chart draws. ``rows``: a row per bar, ``line``, ``kind`` (the colour's value), ``start`` and
    ``end`` (NaT: only planned), ``planned_start`` and ``planned_end`` (NaT: no plan), and the tooltip's texts.
    ``refused``: the rows with an end before their start, or nothing to draw. ``ongoing``: those with no end."""

    rows: pd.DataFrame
    now: pd.Timestamp
    refused: int = 0
    ongoing: int = 0

    @property
    def lines(self) -> list[str]:
        """The lines, top to bottom: in the order of their first bar."""
        first = self.rows["start"].fillna(self.rows["planned_start"])
        return list(dict.fromkeys(self.rows["line"].iloc[first.argsort(kind="stable")]))

    @property
    def shows_now(self) -> bool:
        """Whether now falls within the bars: a schedule all in the past is not stretched to today."""
        ends = self.rows[["start", "end", "planned_start", "planned_end"]].stack()
        return len(ends) > 0 and bool(ends.min() <= self.now <= ends.max())


def _instants(values: pd.Series) -> pd.Series:
    return pd.to_datetime(values, utc=True, errors="coerce").astype("datetime64[us, UTC]")


def _said(value: Any, day: bool, fm: Formats) -> str:
    return fm.say(value.strftime("%Y-%m-%d" if day else "%Y-%m-%d %H:%M"))


def _lasts(span: pd.Timedelta, days: bool, fm: Formats) -> str:
    """``5 days`` between two dates, ``1 d 4 h``, ``2 h 30 min`` between two times."""
    if days:
        return trn("{n} day", "{n} days", span.days)
    minutes = int(span.total_seconds() // 60)
    parts = [(minutes // 1440, tr("d")), (minutes // 60 % 24, "h"), (minutes % 60, "min")]
    return " ".join([f"{fm.restyle(f'{n:,}')} {unit}" for n, unit in parts if n][:2]) or "0 min"


def _instant(there: pd.Timestamp, zone: str) -> pd.Timestamp:
    return there if pd.isna(there) else pd.Timestamp(times.utc(there.tz_localize(None).to_pydatetime(), zone), tz="UTC")


def bars(df: pd.DataFrame, report: Report, now: datetime) -> Bars:
    """``df``: the columns of ``query.gantt_rows``. ``now``: naive UTC (``times.now``). On a board with a time zone, every time is
    that of the clock there, as days are: the chart's axis needs no zone. How long a bar lasts is counted between instants."""
    g, fields, fm = report.gantt, report.field_map, formats.of(report)
    zone = report.time_zone
    today = pd.Timestamp(times.wall(now, zone), tz="UTC")
    out = pd.DataFrame(index=df.index)
    out["line"] = charts._text(df["yb_label"], False, None)
    out["kind"] = charts._text(df["yb_color"], False, None) if g.color else ""
    whole: dict[str, bool] = {}  # the ends that are days
    exact: dict[str, pd.Series] = {}  # the instants of those that a clock shows
    for role in ("start", "end", "planned_start", "planned_end"):
        name = getattr(g, role)
        whole[role] = bool(name) and fields[name].type is FieldType.DATE
        out[role] = _instants(df[f"yb_{role}"]) if name else pd.Series(pd.NaT, df.index, "datetime64[us, UTC]")
        if name and fields[name].zone:
            exact[role] = out[role]
            out[role] = times.on_clock(out[role], zone).dt.tz_localize(None).dt.tz_localize("UTC")
        if whole[role]:  # a DATE that holds a time (Oracle's) is its day
            out[role] = out[role].dt.normalize()
        if role.endswith("end"):
            out[role] = out[role].where(out[role].dt.year < FOREVER)
            if whole[role]:
                out[role] += DAY
    undone = out["planned_start"].isna() | out["planned_end"].isna()  # half a plan is none
    out.loc[undone, ["planned_start", "planned_end"]] = pd.NaT
    # In the hour that comes twice, a clock may show an end before its start: what is wrong, and how long a bar lasts, is told
    # by the instants. Such a bar is drawn as a mark.
    at = {role: exact.get(role, out[role] if not zone else out[role].map(lambda t: _instant(t, zone))) for role in whole}
    wrong = (at["end"] < at["start"]) | (at["planned_end"] < at["planned_start"])
    for start, end in (("start", "end"), ("planned_start", "planned_end")):
        out[end] = out[end].where(~(out[end] < out[start]) | wrong, out[start])
    out["__lasts"] = at["end"].where(at["end"].notna(), pd.Timestamp(now, tz="UTC")) - at["start"]
    drawn = ~wrong & (out["start"].notna() | ~undone)
    refused = int((~drawn).sum())
    out = out[drawn].reset_index(drop=True)
    out.loc[out["start"].isna(), "end"] = pd.NaT
    ongoing = out["start"].notna() & out["end"].isna()
    # Not begun and no end: a mark at its start.
    out.loc[ongoing, "end"] = out.loc[ongoing, "start"].where(out.loc[ongoing, "start"] > today, today)

    days = whole["start"] and whole["end"]
    said: dict[str, list[str]] = {k: [] for k in TIPS}
    for start, end, p_start, p_end, open_, exactly in zip(out["start"], out["end"], out["planned_start"], out["planned_end"],
                                                          ongoing, out.pop("__lasts"), strict=True):
        begun = not pd.isna(start)
        said["from"].append(_said(start, whole["start"], fm) if begun else "–")
        said["to"].append("–" if not begun else tr("no end yet") if open_ else
                          _said(end - DAY if whole["end"] else end, whole["end"], fm))
        said["lasts"].append("–" if not begun or (open_ and start > today) else
                             _lasts(end.ceil("D") - start if days else exactly if zone else end - start, days, fm))
        said["planned"].append("–" if pd.isna(p_start) else tr(
            "{start} to {end}", start=_said(p_start, whole["planned_start"], fm),
            end=_said(p_end - DAY if whole["planned_end"] else p_end, whole["planned_end"], fm)))
    return Bars(out.assign(**said), today, refused, int(ongoing.sum()))


def tips(report: Report) -> dict[str, str]:
    """The tooltip's columns of ``Bars.rows`` and their titles."""
    g, fields = report.gantt, report.field_map
    out = {"line": fields[g.label].title}
    if g.color:
        out["kind"] = fields[g.color].title
    return out | {k: known(t) for k, t in TIPS.items() if k != "planned" or g.planned_start}


def kinds(b: Bars, report: Report, colors: Mapping[str, str] | None = None) -> dict[str, str]:
    """Each value's colour, in legend order (one bar colour: the single key ``""``)."""
    if not report.gantt.color:
        return {"": (colors or {}).get(charts.SERIES) or report.view.color or theme.series()[0]}
    values = sorted(set(b.rows["kind"]), key=lambda v: (v == EMPTY, v))
    return charts.palette(report, report.gantt.color, values, colors)


def _legend(b: Bars, report: Report, width: int) -> alt.Legend | None:
    """The colours of the bars drawn: one of a row that is only planned is on no bar."""
    if not report.gantt.color:
        return None
    drawn = set(b.rows.loc[b.rows["start"].notna(), "kind"])
    values = [v for v in kinds(b, report) if v in drawn]
    legend = charts.fit_legend(values, width)
    legend.values = values
    return legend if values else None


def legend_height(b: Bars, report: Report, width: int = charts.LEGEND_WIDTH) -> int:
    """The pixels the legend takes above the chart."""
    legend = _legend(b, report, width)
    return 0 if legend is None else 20 + LEGEND_ROW * -(-len(legend.values) // legend.columns)


def height(b: Bars, report: Report, legend_width: int = charts.LEGEND_WIDTH) -> int:
    """The whole chart's pixels: Streamlit fits the axis and the legend into a chart's height."""
    return len(b.lines) * LINE + AXIS + legend_height(b, report, legend_width)


def caption(b: Bars, report: Report) -> str:
    """What the page says under the chart."""
    said = []
    if report.gantt.planned_start:
        said.append(tr("Grey, behind: what was planned."))
    if b.ongoing:
        said.append(tr("{n} with no end yet.", n=number(b.ongoing)))
    if b.refused:
        said.append(tr("{n} not drawn: no start, or an end before the start.", n=number(b.refused)))
    if b.shows_now:
        said.append(tr("The dashed line is now ({time} {zone}).", time=formats.of(report).day(b.now), zone=times.place(report.time_zone)))
    return " ".join(said)


def build(b: Bars, report: Report, colors: Mapping[str, str] | None = None,
          legend_width: int = charts.LEGEND_WIDTH) -> alt.LayerChart:
    """The Vega-Lite chart of ``b``. The time axis is on top: it stays in sight above a chart that scrolls."""
    hues = kinds(b, report, colors)
    y = alt.Y("line:N", sort=b.lines, title=None, axis=alt.Axis(labelLimit=260, ticks=False, domain=False, grid=False, labelOverlap=False))
    scale = alt.Scale(type="utc")

    def x(column: str) -> alt.X:
        return alt.X(f"{column}:T", title=None, scale=scale, axis=alt.Axis(orient="top", grid=True, labelOverlap=True))

    tooltip = [alt.Tooltip(f"{c}:N", title=t) for c, t in tips(report).items()]
    begun = b.rows[b.rows["start"].notna()]
    planned = b.rows[b.rows["planned_start"].notna()]
    lasting, marks = begun[begun["end"] > begun["start"]], begun[begun["end"] == begun["start"]]
    hue = alt.Scale(domain=list(hues), range=list(hues.values()))
    color = alt.Color("kind:N", scale=hue, title=None, legend=_legend(b, report, legend_width))
    layers = []
    if len(planned):
        layers.append(alt.Chart(planned).mark_bar(size=18, color=PLANNED, cornerRadius=2).encode(
            x=x("planned_start"), x2="planned_end:T", y=y, tooltip=tooltip))
    size = 10 if len(planned) else 16
    if len(lasting):  # the outline keeps a day in sight on an axis of years
        layers.append(alt.Chart(lasting).mark_bar(size=size, cornerRadius=2, strokeWidth=1).encode(
            x=x("start"), x2="end:T", y=y, color=color, stroke=alt.Stroke("kind:N", scale=hue, legend=None),
            tooltip=tooltip))
    if len(marks):
        layers.append(alt.Chart(marks).mark_point(shape="diamond", size=110, filled=True, opacity=1).encode(
            x=x("start"), y=y, color=color, tooltip=tooltip))
    if b.shows_now:
        layers.append(alt.Chart(pd.DataFrame({"now": [b.now]})).mark_rule(strokeDash=[4, 3], color=theme.soft()).encode(
            x=x("now")))
    return alt.layer(*layers).properties(height=height(b, report, legend_width))
