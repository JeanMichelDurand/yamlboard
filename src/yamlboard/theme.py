"""The board's logo and colours: ``theme.yml`` in the reports' folder, or the file ``yamlboard run --theme`` names.

One file for the pages (``variables``, Streamlit's own theme options) and for the charts of both engines (``series``).
A theme has a light and a dark side: one of them alone is the board's, both let the reader's system choose. ``warnings``
names each contrast under WCAG 2.2's minimum. No file: yamlboard's own colours, light.

The file is read once, as the board starts: Streamlit takes its colours only then. Pure, but for ``mode``.
"""

from __future__ import annotations

import functools
import math
import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any
from xml.parsers import expat

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from yamlboard.schema import THEME_FILE, THEME_FILES, color_hex, is_theme

VAR = "YAMLBOARD_THEME"
LIGHT, DARK = "light", "dark"
IMAGES = (".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif")
# Navy for the selected controls and the main button, instead of Streamlit's red (red means an error here), a blue-grey
# for the sidebar and the inputs. The same colours as the icon (assets/yamlboard.svg).
PAGE = {LIGHT: {"primary": "#174D98", "background": "#FFFFFF", "panels": "#EEF3F8", "text": "#0B0B0B"},
        DARK: {"primary": "#8AB8F0", "background": "#0E1117", "panels": "#1B222D", "text": "#FAFAFA"}}
# The charts' series. No red: red means an error or a warning in the app, unless a report or a user picks it for a value
# (an ASH chart shows row lock contention in red). On white, #1baf7a, #eda100 and #e87ba4 are under 3:1: the tooltip and
# the pivot carry the numbers. The dark ones, the same hues, are all over 3:1 on #0E1117.
SERIES = {LIGHT: ["#2A78D6", "#EB6834", "#1BAF7A", "#EDA100", "#E87BA4", "#008300", "#4A3AA7", "#52514E"],
          DARK: ["#338CED", "#E76624", "#00A888", "#D28E05", "#E24D8B", "#0AAC23", "#9887EF", "#C9CBD1"]}
LINE = {LIGHT: "#C2185B", DARK: "#FF8AB0"}  # a line over columns: none of the series'
INK = {LIGHT: "#1f2933", DARK: "#f1f3f5"}  # what a graph's boxes are written in, on a tint of the background
SOFT = {LIGHT: "#52514E", DARK: "#C9CBD1"}  # a graph's links, a Gantt chart's line of now
LINKS = {LIGHT: "#0054A3", DARK: "#8CC8FF"}
# The texts of the messages and the badges, over 4.5:1 on their own tint, on the page and on the panels. Streamlit's own
# (1.64.0) are under it on the panels but for blue on light, yellow, green and orange on dark.
MESSAGES = {LIGHT: {"GREEN": "#0E6B2B", "RED": "#A8323A", "YELLOW": "#7A5A04", "ORANGE": "#A84A00"},
            DARK: {"RED": "#FF9A9A", "BLUE": "#8CC8FF"}}
CLOSE = 90  # of 441, black to white in RGB: a series colour nearer than this to one the theme lists is not added to them
APART = 70  # the same measure, for a line over columns: the nearest two of the light series are 77 apart, of the dark, 55


class ThemeError(ValueError):
    """``theme.yml`` does not load."""


def _color(value: Any) -> str:
    if value is None:
        raise ValueError("no colour: write it in quotes, \"#174D98\" (without them, YAML takes # for a comment)")
    return color_hex(value)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _said(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        raise ValueError("empty: write it, or leave the key out")
    return value


class Side(_Strict):
    """The light or the dark side: a colour left out is yamlboard's."""

    logo: str | None = Field(None, description="The logo on this side, in place of the theme's")
    primary: str | None = Field(None, description="Main buttons, selected tabs and choices")
    background: str | None = Field(None, description="The page, and the charts on it")
    panels: str | None = Field(None, description="The sidebar, the inputs and the table headers")
    text: str | None = Field(None, description="The text")
    charts: tuple[str, ...] = Field((), description="The charts' series, in order")

    @field_validator("logo", mode="before")
    @classmethod
    def _named(cls, v: Any) -> Any:
        return _said(v)

    @field_validator("primary", "background", "panels", "text", mode="before")
    @classmethod
    def _one(cls, v: Any) -> str:
        return _color(v)

    @field_validator("charts", mode="before")
    @classmethod
    def _each(cls, v: Any) -> Any:
        return tuple(_color(c) for c in v) if isinstance(v, (list, tuple)) else v


class Theme(_Strict):
    title: str = Field("yamlboard", description="The browser tab's title, and the sidebar's")
    logo: str | None = Field(None, description="An image beside the file: at the top of the sidebar")
    icon: str | None = Field(None, description="An image beside the file: the browser tab's icon")
    light: Side | None = Field(None, description="The light side")
    dark: Side | None = Field(None, description="The dark side")

    @field_validator("title", "logo", "icon", mode="before")
    @classmethod
    def _named(cls, v: Any) -> Any:
        return _said(v)

    @field_validator("light", "dark", mode="before")
    @classmethod
    def _empty(cls, v: Any) -> Any:
        return {} if v is None else v  # `dark:` with nothing under it: yamlboard's dark colours

    @property
    def sides(self) -> dict[str, Side]:
        """The sides the board has: those the file names, else light."""
        return {m: s for m, s in ((LIGHT, self.light), (DARK, self.dark)) if s is not None} or {LIGHT: Side()}

    def page(self, mode: str) -> dict[str, str]:
        """The page's colours on one side."""
        side = self.sides[mode]
        return {name: getattr(side, name) or default for name, default in PAGE[mode].items()}

    def series(self, mode: str) -> list[str]:
        """The charts' colours on one side: the theme's, then yamlboard's that look like none of them, to eight."""
        own = list(self.sides[mode].charts)
        rest = [c for c in SERIES[mode] if all(math.dist(_rgb(c), _rgb(o)) >= CLOSE for o in own)]
        return own + rest[:max(0, len(SERIES[mode]) - len(own))]

    def logo_of(self, mode: str) -> str | None:
        return self.sides[mode].logo or self.logo


def find(folder: str | Path) -> Path | None:
    """The theme of a reports' folder, if it has one."""
    return next((p for name in THEME_FILES if (p := Path(folder) / name).is_file() and is_theme(p)), None)


def load(path: str | Path) -> Theme:
    """The theme of a file, each of its images as Streamlit takes it: an absolute path, or the text of an SVG."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ThemeError(f"{path}: expected keys such as `logo` and `light`")
        theme = Theme(**data)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ThemeError(f"{path}: {e}") from e
    except TypeError as e:  # a key that is not a text
        raise ThemeError(f"{path}: every key is a name ({e})") from e
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg'].removeprefix('Value error, ')}" for x in e.errors())
        raise ThemeError(f"{path}: {problems}") from e
    images = {k: _image(path, k, v) for k in ("logo", "icon") if (v := getattr(theme, k))}
    sides = {m: side.model_copy(update={"logo": _image(path, f"{m}.logo", side.logo)})
             for m in (LIGHT, DARK) if (side := getattr(theme, m)) and side.logo}
    return theme.model_copy(update=images | sides)


# --- images -----------------------------------------------------------------------------------------------------


def _image(path: Path, key: str, name: str) -> str:
    """The image ``name`` beside the theme, checked: Streamlit fails every page on one it cannot read. A file only: an
    address would have each reader's browser call another host. Under the theme's folder, links followed: the logo shows
    before sign-in."""
    folder, file = path.parent.resolve(), (path.parent / name).resolve()
    where = f"{path}: {key}"
    if Path(name).suffix.lower() not in IMAGES:
        raise ThemeError(f"{where}: {name!r} is not an image file ({', '.join(IMAGES)})")
    if not file.is_relative_to(folder):
        raise ThemeError(f"{where}: {name!r} is outside the theme's folder: put the image beside the theme")
    if not file.is_file():
        raise ThemeError(f"{where}: no file {name!r} beside the theme")
    try:
        return _svg(file.read_bytes()) if Path(name).suffix.lower() == ".svg" else _bitmap(file)
    except (OSError, ValueError) as e:
        raise ThemeError(f"{where}: {name!r} cannot be used: {e}") from e


def _bitmap(file: Path) -> str:
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(file) as image:
            image.load()
    except UnidentifiedImageError:
        raise ValueError("this is no image") from None
    except (SyntaxError, Image.DecompressionBombError) as e:  # what PIL says of a broken file, and of a huge one
        raise ValueError(str(e)) from e
    return str(file)


_SVG, _XLINK = "http://www.w3.org/2000/svg", "http://www.w3.org/1999/xlink"
_URL = re.compile(r"url\(\s*[\"']?\s*([^\"')\s]*)", re.IGNORECASE)


def _svg(data: bytes) -> str:
    """The SVG written again: Streamlit 1.64.0 takes one only in UTF-8 that starts with ``<svg`` or ``<?xml``, when many
    tools put a comment, a DOCTYPE or a byte order mark first. An entity is refused before it is expanded, and so is what
    points outside the file."""
    def entity(*_: Any) -> None:
        raise ValueError("it declares entities: export it again without them (a plain SVG)")

    try:
        parser = expat.ParserCreate()
        parser.EntityDeclHandler = entity
        parser.Parse(data, True)
        root = ET.fromstring(data)
        if root.tag != f"{{{_SVG}}}svg":
            raise ValueError(f'this is no SVG: its root is not <svg xmlns="{_SVG}">')
        for element in root.iter():
            _inside(element)
        ET.register_namespace("", _SVG)
        ET.register_namespace("xlink", _XLINK)
        return ET.tostring(root, encoding="unicode").strip()
    except (expat.ExpatError, ET.ParseError, LookupError) as e:  # LookupError: an encoding Python does not know
        raise ValueError(f"this is no SVG: {e}") from e
    except RecursionError:
        raise ValueError("its elements are nested too deep") from None


def _inside(element: ET.Element) -> None:
    """Refuses an element that runs a script or points outside the file."""
    if not isinstance(element.tag, str):  # a comment
        return
    if element.tag.endswith("}script"):
        raise ValueError("it holds a script")
    css = element.text or "" if element.tag.endswith("}style") else ""
    links = [v for k, v in element.attrib.items() if k.rpartition("}")[2] in ("href", "src")]
    links += [u for text in (css, *element.attrib.values()) for u in _URL.findall(text)]
    if "@import" in css.lower() or any(not v.strip().lower().startswith(("#", "data:")) for v in links):
        raise ValueError("it points outside the file: embed what it uses")


# --- contrast ---------------------------------------------------------------------------------------------------


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _luminance(color: str) -> float:
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (v / 255 for v in _rgb(color)))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG's contrast ratio of two colours, 1 to 21."""
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _over(color: str, opacity: float, behind: str) -> str:
    return "#" + "".join(f"{round(c * opacity + b * (1 - opacity)):02x}" for c, b in zip(_rgb(color), _rgb(behind), strict=True))


def on_primary(primary: str) -> str:
    """The text of a main button: white, as Streamlit writes it, unless it does not read there."""
    return "#ffffff" if contrast("#ffffff", primary) >= 4.5 else "#0b0b0b"


def warnings(theme: Theme) -> list[str]:
    """Each contrast under WCAG 2.2 AA's minimum: 4.5 for a text (1.4.3), 3 for a chart's mark (1.4.11). A chart colour
    of yamlboard's that is under it on yamlboard's own background too is not named."""
    out = []
    for mode, side in theme.sides.items():
        page = theme.page(mode)

        def low(what: str, color: str, where: str, behind: str, least: float, mode: str = mode) -> None:
            if (ratio := contrast(color, behind)) < least:
                out.append(f"{mode}: {what} on {where} has a contrast of {math.floor(ratio * 100) / 100:.2f}, under {least:g}")

        for where in ("background", "panels"):
            behind, name = page[where], f"{where} {page[where]}"
            low(f"text {page['text']}", page["text"], name, behind, 4.5)
            if contrast(page["text"], behind) >= 4.5:  # captions and hints, at 60% opacity (Streamlit 1.64.0)
                low(f"text {page['text']} of the captions, drawn at 60%,", _over(page["text"], 0.6, behind), name, behind, 4.5)
            # A choice selected is written in the primary colour on a tenth of it (Streamlit 1.64.0).
            low(f"primary {page['primary']}, which a selected choice is written in,", page["primary"], name,
                _over(page["primary"], 0.1, behind), 4.5)
            low(f"the links' {LINKS[mode]}", LINKS[mode], name, behind, 4.5)
        for c in theme.series(mode):
            if c in side.charts or contrast(c, PAGE[mode]["background"]) >= 3:
                low(f"chart colour {c}", c, f"background {page['background']}", page["background"], 3)
    return out


# --- what the board reads ---------------------------------------------------------------------------------------


def variables(theme: Theme, given: Collection[str] = ()) -> dict[str, str]:
    """Streamlit's theme options, as environment variables. One side is the only theme; with two, Streamlit follows the
    reader's system and offers both in its menu. ``given``: the variables the operator sets, whatever the way. They win,
    and a side whose base or background is theirs keeps Streamlit's colours for the links and the messages: ours were
    chosen for our backgrounds."""
    names = {"primary": "PRIMARY_COLOR", "background": "BACKGROUND_COLOR", "panels": "SECONDARY_BACKGROUND_COLOR", "text": "TEXT_COLOR"}

    def options(mode: str, prefix: str = "STREAMLIT_THEME_") -> dict[str, str]:
        out = {names[k]: v for k, v in theme.page(mode).items()}
        if not {"STREAMLIT_THEME_BASE", f"{prefix}BACKGROUND_COLOR"} & set(given):
            out |= {"LINK_COLOR": LINKS[mode]} | {f"{hue}_TEXT_COLOR": v for hue, v in MESSAGES[mode].items()}
        return {f"{prefix}{k}": v for k, v in out.items() if f"{prefix}{k}" not in given}

    modes = list(theme.sides)
    if len(modes) == 1:
        return ({} if "STREAMLIT_THEME_BASE" in given else {"STREAMLIT_THEME_BASE": modes[0]}) | options(modes[0])
    return {k: v for m in modes for k, v in options(m, f"STREAMLIT_THEME_{m.upper()}_").items()}


@functools.lru_cache(maxsize=8)
def _read(path: str) -> Theme:
    return load(path)


def current(env: Mapping[str, str] = os.environ) -> Theme:
    """The board's theme: ``yamlboard run`` names its file, checked, in ``$YAMLBOARD_THEME``."""
    path = env.get(VAR)
    return _read(path) if path else Theme()


def _reader_mode() -> str | None:
    """The side the reader's browser shows."""
    import streamlit as st

    return st.context.theme.type


def mode() -> str:
    """The side this reader sees. The browser is asked only when there are two: with one, Streamlit still answers with
    the reader's system (seen in Chromium, Streamlit 1.64.0, 2026-12-30)."""
    sides = current().sides
    if len(sides) == 1:
        return next(iter(sides))
    return DARK if _reader_mode() == DARK else LIGHT


def _option(name: str) -> str | None:
    """A theme option of Streamlit as the server runs with it: the operator's variables and options are over ours."""
    from streamlit import config

    try:
        return config.get_option(f"theme.{f'{mode()}.' if len(current().sides) > 1 else ''}{name}")
    except RuntimeError:  # an older Streamlit has no such option
        return None


def primary() -> str:
    """The main colour in force: a ``#rrggbb``."""
    return _hex(_option("primaryColor")) or current().page(mode())["primary"]


def _hex(color: str | None) -> str | None:
    """A colour as Streamlit's options take them (``navy``, ``rgb(0, 0, 128)``) as ``#rrggbb``; None: not one we read."""
    if not color:
        return None
    from PIL import ImageColor

    try:
        return "#{:02x}{:02x}{:02x}".format(*ImageColor.getrgb(color)[:3])
    except ValueError:
        return None


def _on_page(colors: Mapping[str, str]) -> str:
    """Of a light and a dark side's colours, the one that reads on the background in force: an operator may make a light
    board dark with Streamlit's own options."""
    if behind := _hex(_option("backgroundColor")):
        return max(colors.values(), key=lambda c: contrast(c, behind))
    base = _option("base") if len(current().sides) == 1 else None
    return colors[base if base in colors else mode()]


def apart(used: Iterable[str], candidates: Sequence[str]) -> str:
    """The first of ``candidates`` that looks like none of ``used``, else the one furthest from them."""
    taken = [_rgb(h) for u in used if (h := _hex(u))]
    far = {c: min((math.dist(_rgb(c), u) for u in taken), default=math.inf) for c in candidates}
    return next((c for c, d in far.items() if d >= APART), max(far, key=far.__getitem__))


def line() -> str:
    """A line over the columns of a chart, where theirs are not close to it."""
    return _on_page(LINE)


def ink() -> str:
    """What a graph's boxes are written in."""
    return _on_page(INK)


def soft() -> str:
    """The charts' axes and legends, a graph's links, a Gantt chart's line of now."""
    return _on_page(SOFT)


def series() -> list[str]:
    """The charts' colours, for this reader."""
    return current().series(mode())


__all__ = ["DARK", "INK", "LIGHT", "LINE", "SERIES", "SOFT", "THEME_FILE", "VAR", "Side", "Theme", "ThemeError", "apart",
           "contrast", "current", "find", "ink", "line", "load", "mode", "on_primary", "primary", "series", "soft", "variables", "warnings"]
