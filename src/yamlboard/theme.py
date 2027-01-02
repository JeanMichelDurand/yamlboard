"""The board's logo and colours: ``theme.yml`` in the reports' folder, or the file ``yamlboard run --theme`` names.

One file for the pages (``variables``, Streamlit's own theme options) and for the charts of both engines (``series``).
A theme has a light and a dark side: one of them alone is the board's, both let the reader's system choose. ``warnings``
names each contrast under WCAG 2.2's minimum. No file: yamlboard's own colours, light.

The file is read once, as the board starts: Streamlit takes its colours only then. Pure, but for ``mode``.
"""

from __future__ import annotations

import base64
import colorsys
import functools
import math
import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, NamedTuple
from urllib.parse import unquote_to_bytes, urlsplit
from xml.parsers import expat

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from yamlboard import yaml_text
from yamlboard.i18n import mark
from yamlboard.names import THEME_FILE, THEME_FILES
from yamlboard.names import THEME_VAR as VAR
from yamlboard.said import Said, refused
from yamlboard.schema import color_hex, is_theme

LIGHT, DARK = "light", "dark"
SIDE = "YAMLBOARD_THEME_SIDE"  # set by the command: yamlboard's own colours on this side, for a board without a theme file
IMAGES = (".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif")
FONTS = {".woff2": (b"wOF2",), ".woff": (b"wOFF",), ".ttf": (b"\0\1\0\0", b"true"), ".otf": (b"OTTO",)}  # how each starts
FONT_BYTES = 1_000_000  # of one file: every reader's browser loads it, before sign-in too
FONTS_BYTES = 2_000_000  # of them all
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
STATES = {LIGHT: {"good": "#0E6B2B", "warning": "#7A5A04", "bad": "#A8323A"},
          DARK: {"good": "#5CE488", "warning": "#FFE06B", "bad": "#FF9A9A"}}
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


class Face(_Strict):
    """One file of a font: a weight or a style of it."""

    file: str = Field(description="A font file beside the theme: .woff2, .woff, .ttf or .otf")
    weight: str = Field("400", description="Its weight, 1 to 1000 (400 is regular, 700 bold), or a variable font's two ends: `100 900`")
    style: Literal["normal", "italic"] = Field("normal", description="`normal` or `italic`")

    @field_validator("weight", mode="before")
    @classmethod
    def _weight(cls, v: Any) -> str:
        ends = str(v).split()
        if isinstance(v, bool) or not 1 <= len(ends) <= 2 or not all(re.fullmatch("[0-9]{1,4}", e) and 1 <= int(e) <= 1000 for e in ends):
            raise ValueError("a weight from 1 to 1000, or a variable font's two ends (100 900)")
        return " ".join(str(int(e)) for e in ends)


class Fonts(_Strict):
    """The fonts, each one file or a list of them, one for each weight or style. None: yamlboard's."""

    text: tuple[Face, ...] = Field((), description="The page's texts, the headings without their own, and the charts")
    headings: tuple[Face, ...] = Field((), description="The titles")
    code: tuple[Face, ...] = Field((), description="SQL and other code")

    @field_validator("*", mode="before")
    @classmethod
    def _files(cls, v: Any) -> Any:
        if not v:
            raise ValueError("empty: name a font file, or leave the key out")
        return tuple({"file": f} if isinstance(f, str) else f for f in (v if isinstance(v, (list, tuple)) else [v]))


class States(_Strict):
    """What tells good from bad: a KPI's change, the messages and the badges."""

    good: str | None = Field(None, description="A change for the better, a success")
    warning: str | None = Field(None, description="A warning")
    bad: str | None = Field(None, description="A change for the worse, an error")

    @field_validator("*", mode="before")
    @classmethod
    def _one(cls, v: Any) -> str:
        return _color(v)


class Side(_Strict):
    """The light or the dark side: a colour left out is yamlboard's."""

    logo: str | None = Field(None, description="The logo on this side, in place of the theme's")
    primary: str | None = Field(None, description="Main buttons, selected tabs and choices")
    background: str | None = Field(None, description="The page, and the charts on it")
    panels: str | None = Field(None, description="The sidebar, the inputs and the table headers")
    text: str | None = Field(None, description="The text")
    borders: str | None = Field(None, description="The lines around cards, inputs and tables; inputs have one only with this key")
    charts: tuple[str, ...] = Field((), description="The charts' series, in order")

    scale: tuple[str, str] | None = Field(None, description="The low and the high end of a colour scale, on the maps")
    states: States = Field(States(), description="Good, warning and bad")

    @field_validator("logo", mode="before")
    @classmethod
    def _named(cls, v: Any) -> Any:
        return _said(v)

    @field_validator("primary", "background", "panels", "text", "borders", mode="before")
    @classmethod
    def _one(cls, v: Any) -> str:
        return _color(v)

    @field_validator("charts", "scale", mode="before")
    @classmethod
    def _each(cls, v: Any) -> Any:
        return tuple(_color(c) for c in v) if isinstance(v, (list, tuple)) else v


class Help(_Strict):
    text: str = Field("Help", max_length=40, description="What the link says")
    link: str = Field(description="Its address: https://, http:// or mailto:")

    @field_validator("text", mode="before")
    @classmethod
    def _named(cls, v: Any) -> Any:
        return _said(v)

    @field_validator("link")
    @classmethod
    def _safe(cls, v: str) -> str:
        """Nothing that runs in the page (``javascript:``, ``data:``), nor that hides where it goes."""
        try:
            at = urlsplit(v)
            whole = at.hostname if at.scheme in ("https", "http") else "@" in at.path and not at.netloc
        except ValueError:
            whole = False
        if not whole or at.scheme not in ("https", "http", "mailto") or at.username is not None or re.search(r"[\s\\\x00-\x1f\x7f]", v):
            raise ValueError("an https:// or http:// address, or a mailto: one, with no space nor user name")
        return v


class Theme(_Strict):
    title: str = Field("yamlboard", description="The browser tab's title, and the sidebar's")
    logo: str | None = Field(None, description="An image beside the file: at the top of the sidebar")
    icon: str | None = Field(None, description="An image beside the file: the browser tab's icon")
    fonts: Fonts = Field(Fonts(), description="The fonts, from files beside the theme")
    corners: Literal["none", "small", "medium", "large", "full"] | None = Field(
        None, description="How round the corners are: `none`, `small`, `medium`, `large` or `full`")
    footer: str | None = Field(None, max_length=300, description="A text at the foot of the sidebar, as it is written: no Markdown")
    help: Help | None = Field(None, description="A link at the foot of the sidebar")
    light: Side | None = Field(None, description="The light side")
    dark: Side | None = Field(None, description="The dark side")

    @field_validator("title", "logo", "icon", "footer", mode="before")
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
        """The charts' colours on one side: the theme's, then yamlboard's that look like none of them, then others, to
        eight."""
        own = self.sides[mode].charts
        rest = [c for c in SERIES[mode] if all(math.dist(_rgb(c), _rgb(o)) >= CLOSE for o in own)]
        return list(_filled((*own, *rest[:max(0, len(SERIES[mode]) - len(own))]), self.page(mode)["background"], len(SERIES[mode])))

    def logo_of(self, mode: str) -> str | None:
        return self.sides[mode].logo or self.logo


def find(folder: str | Path) -> Path | None:
    """The theme of a reports' folder, if it has one."""
    return next((p for name in THEME_FILES if (p := Path(folder) / name).is_file() and is_theme(p)), None)


def load(path: str | Path) -> Theme:
    """The theme of a file, each of its images as Streamlit takes it: an absolute path, or the text of an SVG."""
    path = Path(path)
    try:
        data = yaml_text.load(path.read_text(encoding="utf-8"))
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ThemeError(f"{path}: expected keys such as `logo` and `light`")
        theme = Theme(**data)
    except yaml_text.BadYaml as e:
        raise ThemeError(f"{path}: invalid YAML: {e}") from e
    except (OSError, UnicodeDecodeError) as e:
        raise ThemeError(f"{path}: {yaml_text.unread(e)}") from None
    except TypeError as e:  # a key that is not a text
        raise ThemeError(f"{path}: every key is a name ({e})") from e
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg'].removeprefix('Value error, ')}" for x in e.errors())
        raise ThemeError(Said(f"{path}: {problems}", parts=refused(e))) from e
    images = {k: _image(path, k, v) for k in ("logo", "icon") if (v := getattr(theme, k))}
    sides = {m: side.model_copy(update={"logo": _image(path, f"{m}.logo", side.logo)})
             for m in (LIGHT, DARK) if (side := getattr(theme, m)) and side.logo}
    fonts = Fonts.model_construct(**{use: tuple(f.model_copy(update={"file": _font(path, f"fonts.{use}", f.file)})
                                                for f in getattr(theme.fonts, use)) for use in FAMILIES})
    if (size := sum(len(f.data) for f in _font_files(fonts))) > FONTS_BYTES:
        raise ThemeError(f"{path}: fonts: {size:,} bytes together, over {FONTS_BYTES:,}: every reader loads them")
    return theme.model_copy(update=images | sides | {"fonts": fonts})


# --- fonts ------------------------------------------------------------------------------------------------------


FAMILIES = {"text": "yb-text", "headings": "yb-headings", "code": "yb-code"}


def _font(path: Path, key: str, name: str) -> str:
    """The font file ``name`` beside the theme, as a ``data:`` address: Streamlit serves files only from a folder beside
    the app's own script, and an address elsewhere would tell its host of each reader."""
    where, suffix = f"{path}: {key}", Path(name).suffix.lower()
    if suffix not in FONTS:
        raise ThemeError(f"{where}: {name!r} is not a font file ({', '.join(FONTS)})")
    try:
        data = _beside(path, where, name).read_bytes()
    except OSError as e:
        raise ThemeError(f"{where}: {name!r} cannot be used: {e}") from e
    if not data.startswith(FONTS[suffix]):
        raise ThemeError(f"{where}: {name!r} is no {suffix[1:]} font")
    if len(data) > FONT_BYTES:
        raise ThemeError(f"{where}: {name!r} has {len(data):,} bytes, over {FONT_BYTES:,}: every reader loads it. Take a "
                         ".woff2, or keep only the letters you need")
    return f"data:font/{suffix[1:]};base64,{base64.b64encode(data).decode()}"


class File(NamedTuple):
    """A file of the theme, for a page or a message that carries it."""

    data: bytes
    type: str  # ``image/png``, ``font/woff2``

    @property
    def address(self) -> str:
        return f"data:{self.type};base64,{base64.b64encode(self.data).decode()}"


class FontFile(NamedTuple):
    data: bytes
    type: str
    family: str  # as ``Look.fonts`` names it
    weight: str
    style: str


def _font_files(fonts: Fonts) -> tuple[FontFile, ...]:
    """The files of a loaded theme's fonts."""
    def of(family: str, face: Face) -> FontFile:
        head, _, data = face.file.partition(",")
        return FontFile(base64.b64decode(data), head[len("data:"):].partition(";")[0], family, face.weight, face.style)

    return tuple(of(family, f) for use, family in FAMILIES.items() for f in getattr(fonts, use))


def font_css(theme: Theme) -> str:
    """The ``@font-face`` rules of a loaded theme's fonts, each file within them; "" without any."""
    return "\n".join(f'@font-face {{ font-family: "{family}"; font-weight: {f.weight}; font-style: {f.style}; '
                     f'font-display: swap; src: url({f.file}); }}'
                     for use, family in FAMILIES.items() for f in getattr(theme.fonts, use))

# --- images -----------------------------------------------------------------------------------------------------


def _beside(path: Path, where: str, name: str) -> Path:
    """The file ``name`` in the theme's folder or under it, links followed."""
    folder, file = path.parent.resolve(), (path.parent / name).resolve()
    if not file.is_relative_to(folder):
        raise ThemeError(f"{where}: {name!r} is outside the theme's folder: put the file beside the theme")
    if not file.is_file():
        raise ThemeError(f"{where}: no file {name!r} beside the theme")
    return file


def _image(path: Path, key: str, name: str) -> str:
    """The image ``name`` beside the theme, checked: Streamlit fails every page on one it cannot read. A file only: an
    address would have each reader's browser call another host. Under the theme's folder, links followed: the logo shows
    before sign-in."""
    where = f"{path}: {key}"
    if Path(name).suffix.lower() not in IMAGES:
        raise ThemeError(f"{where}: {name!r} is not an image file ({', '.join(IMAGES)})")
    file = _beside(path, where, name)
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
# What a logo is drawn with. Another element of SVG is refused, since the drawing may need it; another attribute is left
# out, and so is all that is not SVG (the data Inkscape and Illustrator keep for themselves).
_ELEMENTS = frozenset([
    "svg", "g", "defs", "symbol", "use", "title", "desc", "metadata", "style", "switch", "view", "path", "rect",
    "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan", "textPath", "image", "marker",
    "linearGradient", "radialGradient", "stop", "pattern", "clipPath", "mask", "filter", "feBlend", "feColorMatrix",
    "feComponentTransfer", "feComposite", "feConvolveMatrix", "feDiffuseLighting", "feDisplacementMap",
    "feDistantLight", "feDropShadow", "feFlood", "feFuncA", "feFuncB", "feFuncG", "feFuncR", "feGaussianBlur",
    "feImage", "feMerge", "feMergeNode", "feMorphology", "feOffset", "fePointLight", "feSpecularLighting",
    "feSpotLight", "feTile", "feTurbulence"])
_ATTRIBUTES = frozenset([
    "id", "class", "style", "version", "viewBox", "preserveAspectRatio", "width", "height", "x", "y", "x1", "y1",
    "x2", "y2", "cx", "cy", "r", "rx", "ry", "fx", "fy", "fr", "d", "points", "pathLength", "transform",
    "gradientTransform", "gradientUnits", "spreadMethod", "offset", "patternTransform", "patternUnits",
    "patternContentUnits", "clipPathUnits", "maskUnits", "maskContentUnits", "markerUnits", "markerWidth",
    "markerHeight", "refX", "refY", "orient", "filterUnits", "primitiveUnits", "in", "in2", "result", "type",
    "values", "mode", "operator", "k1", "k2", "k3", "k4", "stdDeviation", "edgeMode", "dx", "dy", "scale",
    "xChannelSelector", "yChannelSelector", "tableValues", "slope", "intercept", "amplitude", "exponent", "radius",
    "baseFrequency", "numOctaves", "seed", "stitchTiles", "surfaceScale", "diffuseConstant", "specularConstant",
    "specularExponent", "kernelMatrix", "kernelUnitLength", "order", "divisor", "bias", "targetX", "targetY",
    "preserveAlpha", "azimuth", "elevation", "z", "pointsAtX", "pointsAtY", "pointsAtZ", "limitingConeAngle",
    "rotate", "textLength", "lengthAdjust", "startOffset", "method", "spacing", "side", "media", "systemLanguage",
    "enable-background", "alignment-baseline", "baseline-shift", "clip", "clip-path", "clip-rule", "color",
    "color-interpolation", "color-interpolation-filters", "color-rendering", "direction", "display",
    "dominant-baseline", "fill", "fill-opacity", "fill-rule", "filter", "flood-color", "flood-opacity", "font",
    "font-family", "font-feature-settings", "font-size", "font-size-adjust", "font-stretch", "font-style",
    "font-variant", "font-weight", "glyph-orientation-horizontal", "glyph-orientation-vertical", "image-rendering",
    "isolation", "kerning", "letter-spacing", "lighting-color", "marker", "marker-end", "marker-mid", "marker-start",
    "mask", "mask-type", "mix-blend-mode", "opacity", "overflow", "paint-order", "shape-rendering", "stop-color",
    "stop-opacity", "stroke", "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin",
    "stroke-miterlimit", "stroke-opacity", "stroke-width", "text-anchor", "text-decoration", "text-rendering",
    "unicode-bidi", "vector-effect", "visibility", "white-space", "word-spacing", "writing-mode", "transform-origin",
    "transform-box", "requiredExtensions", "requiredFeatures"])
_FUNCTIONS = frozenset([
    "url", "rgb", "rgba", "hsl", "hsla", "hwb", "lab", "lch", "oklab", "oklch", "color", "var", "calc", "min", "max",
    "matrix", "matrix3d", "translate", "translatex", "translatey", "translate3d", "scale", "scalex", "scaley",
    "rotate", "skew", "skewx", "skewy", "blur", "brightness", "contrast", "drop-shadow", "grayscale", "hue-rotate",
    "invert", "opacity", "saturate", "sepia", "polygon", "circle", "ellipse", "inset", "path", "rect", "not", "is",
    "where", "nth-child", "nth-last-child", "nth-of-type", "nth-last-of-type"])
_AT_RULES = frozenset(("charset", "media", "supports", "font-face", "namespace"))
_PICTURE = re.compile(r"data:image/(png|jpe?g|gif|webp);base64,[a-z0-9+/=\s]*", re.IGNORECASE)
_FONT = re.compile(r"data:(font/[a-z0-9+.-]+|application/(octet-stream|vnd\.ms-fontobject|(x-)?font-[a-z0-9+.-]+))?"
                   r"(;charset=utf-8)?;base64,[a-z0-9+/=\s]*", re.IGNORECASE)
# A style, read from left to right in one pass: a comment within a string is none, nor a string within a comment.
_CSS = re.compile(r"""(?P<skip>\s+|/\*.*?\*/)|(?P<string>"[^"\n\r\f]*"|'[^'\n\r\f]*')|(?P<broken>/\*|["'])|(?P<url>url\()
    |(?P<function>[\w-]+)\(|@(?P<rule>[\w-]*)|(?P<end>\})|[\w-]+|.""", re.IGNORECASE | re.DOTALL | re.VERBOSE)
_ADDRESS = re.compile(r"""\s*("[^"\n\r\f]*"|'[^'\n\r\f]*'|[^"'()\s]*)\s*(\)?)""")
SVG_BYTES = 2_000_000  # of a logo: every page loads it
SVG_SHAPES = 100_000  # that it draws, each copy of a <use> or of a pattern counted: ten of ten, nine times over, never end
_BLANK = " \t\n\r\f"  # what a browser drops around an address: not every blank Python knows, a no-break space is of the name
_OUTSIDE = "it points outside the file: embed what it uses"


def _svg(data: bytes) -> str:
    """The SVG written again: Streamlit 1.64.0 takes one only in UTF-8 that starts with ``<svg`` or ``<?xml``, when many
    tools put a comment, a DOCTYPE or a byte order mark first. An entity is refused before it is expanded. What is
    written again is what a still drawing needs (``_drawn``): a page may show it otherwise than as an image."""
    def entity(*_: Any) -> None:
        raise ValueError("it declares entities: export it again without them (a plain SVG)")

    if len(data) > SVG_BYTES:
        raise ValueError(f"it has {len(data):,} bytes, over {SVG_BYTES:,}: every page loads it")
    try:
        parser = expat.ParserCreate()
        parser.EntityDeclHandler = entity
        parser.Parse(data, True)
        root = ET.fromstring(data)
        if root.tag != f"{{{_SVG}}}svg":
            raise ValueError(f'this is no SVG: its root is not <svg xmlns="{_SVG}">')
        _drawn(root)
        _count(root)
        ET.register_namespace("", _SVG)
        ET.register_namespace("xlink", _XLINK)
        return ET.tostring(root, encoding="unicode").strip()
    except (expat.ExpatError, ET.ParseError, LookupError) as e:  # LookupError: an encoding Python does not know
        raise ValueError(f"this is no SVG: {e}") from e
    except RecursionError:
        raise ValueError("its elements are nested too deep") from None


def _drawn(element: ET.Element) -> None:
    """Leaves in ``element`` and under it what a logo is drawn with, and refuses the rest."""
    before = None
    for child in list(element):
        space, _, name = child.tag.rpartition("}")
        editor = space != f"{{{_SVG}" or (name == "foreignObject" and all(not c.tag.startswith(f"{{{_SVG}}}")
                                                                          and "xhtml" not in c.tag for c in child))
        if editor:  # Illustrator keeps its own file in a foreignObject
            if before is None:  # the text after it is its parent's
                element.text = (element.text or "") + (child.tail or "")
            else:
                before.tail = (before.tail or "") + (child.tail or "")
            element.remove(child)
            continue
        if name not in _ELEMENTS:
            raise ValueError("it holds a script" if name == "script" else
                             f"it holds <{name}>, which a logo here cannot have: export it again as a plain, still SVG")
        _drawn(child)
        before = child
    for key, value in list(element.attrib.items()):
        space, _, name = key.rpartition("}")
        if not space and name.lower().startswith("on"):
            raise ValueError(f"it runs a script ({name}): export it again as a plain, still SVG")
        if name == "href" and space in ("", f"{{{_XLINK}"):
            picture = element.tag.endswith(("}image", "}feImage")) and _PICTURE.fullmatch(value.strip(_BLANK))
            if not value.strip(_BLANK):
                del element.attrib[key]
            elif not (value.strip(_BLANK).startswith("#") or picture):
                raise ValueError(_OUTSIDE)
        elif space or name not in _ATTRIBUTES:
            if key != "{http://www.w3.org/XML/1998/namespace}space":
                del element.attrib[key]
        elif name not in ("id", "class", "d", "points"):
            _css(value)
    if element.tag.endswith("}style"):
        if len(element):  # a browser reads the text after it as style too
            raise ValueError("its <style> holds an element")
        _css(element.text or "")


def _css(text: str) -> list[str]:
    """Refuses a style that loads something, or that hides what it does. The ids it refers to (``url(#id)``)."""
    if not re.search(r"[(@\\]", text):  # it does neither
        return []
    if "\\" in text:
        raise ValueError("its styles have an escaped character (\\): write it as it is")
    ids, at, font = [], 0, False
    while at < len(text):
        found = _CSS.match(text, at)
        at = found.end()
        kind, said = found.lastgroup, found[found.lastgroup].lower() if found.lastgroup else ""
        if kind == "broken":
            raise ValueError("its styles have a comment or a quote that does not end")
        if kind == "rule":
            if said not in _AT_RULES:
                raise ValueError(_OUTSIDE if said == "import" else "its styles have a rule a logo does not need: only "
                                 f"@{', @'.join(sorted(_AT_RULES))}")
            font = said == "font-face"
        elif kind == "end":
            font = False
        elif kind == "function" and said not in _FUNCTIONS and not (font and said in ("format", "local", "tech")):
            raise ValueError(f"its styles use {said}(…), which a logo here cannot have")
        elif kind == "url":
            inside = _ADDRESS.match(text, at)
            at, address = inside.end(), inside[1]
            address = (address[1:-1] if address[:1] in ("'", '"') else address).lstrip(_BLANK)
            if not inside[2]:
                raise ValueError("its styles have a broken url(…)")
            if address.startswith("#"):
                ids.append(address[1:])
            elif not (_PICTURE.fullmatch(address.rstrip(_BLANK)) or (font and _FONT.fullmatch(address.rstrip(_BLANK)))):
                raise ValueError(_OUTSIDE)
    return ids


def _readings(name: str) -> set[str]:
    """The ids that a browser may look for when a reference is written ``#name``: without its line breaks, its percent escapes
    read as UTF-8, else as Latin-1 (Chromium 159)."""
    out = set()
    for text in (name, re.sub(r"[\t\n\r]", "", name), name.strip(_BLANK)):
        raw = unquote_to_bytes(text)
        try:
            out |= {text, raw.decode()}
        except UnicodeDecodeError:
            out |= {text, raw.decode("latin-1")}
    return out


def _count(root: ET.Element) -> None:
    """Refuses a drawing whose copies of copies would keep a browser busy for ever, from the references written on its
    elements. It is for a heavy file given in good faith, not a guard against the one who gives it: a stylesheet's
    references are not counted, and one that the shapes inside inherit is counted once, not for each of them."""
    named: dict[str, ET.Element] = {}
    for element in root.iter():
        named.setdefault(element.get("id", ""), element)
    named.pop("", None)  # `href="#"` names nothing
    known: dict[ET.Element, int | None] = {}

    def shapes(element: ET.Element) -> int:
        if element in known:
            if known[element] is None:
                raise ValueError("a part of it is drawn with itself")
            return known[element]
        known[element] = None
        ids = [i for k, v in element.attrib.items() if k not in ("id", "class", "d", "points") for i in (
            [v.lstrip(_BLANK)[1:]] if k.endswith("href") and v.lstrip(_BLANK).startswith("#") else _css(v))]
        total = 1 + sum(map(shapes, element))
        for used in (named[i] for name in ids for i in _readings(name) if i in named):
            # A shape costs little per stop of its gradient, a gradient all of the one it takes its stops from.
            light = used.tag.endswith("Gradient") and not element.tag.endswith("Gradient")
            total += 1 + shapes(used) // 100 if light else shapes(used)
        if total > SVG_SHAPES:
            raise ValueError(f"it draws more than {SVG_SHAPES:,} shapes, copies of copies counted")
        known[element] = total
        return total

    shapes(root)


# --- contrast ---------------------------------------------------------------------------------------------------


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


@functools.lru_cache(maxsize=64)
def _filled(colors: tuple[str, ...], background: str, size: int) -> tuple[str, ...]:
    """``colors``, then up to ``size`` in all, each new one the furthest from those before it that reads on ``background``
    (3:1). No red: it means an error."""
    spares = ["#{:02x}{:02x}{:02x}".format(*(round(255 * v) for v in colorsys.hls_to_rgb(hue / 360, light / 100, strong / 100)))
              for hue in range(20, 345, 15) for light in range(20, 90, 10) for strong in (45, 65)]
    spares = [c for c in spares if contrast(c, background) >= 3]
    out = list(colors)
    while len(out) < size and spares:
        out.append(max(spares, key=lambda c: min((math.dist(_rgb(c), _rgb(o)) for o in out), default=0)))
    return tuple(out)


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


class Check(NamedTuple):
    """A contrast of the theme: ``what``, in ``color``, over ``behind``."""

    mode: str
    what: str
    color: str
    where: str  # what is behind, as the reader knows it: "panels #EEF3F8"
    behind: str
    ratio: float
    least: float  # WCAG 2.2 AA's minimum

    @property
    def low(self) -> bool:
        return self.ratio < self.least

    @property
    def shown(self) -> str:
        """The ratio, never rounded up to the minimum it misses."""
        return f"{math.floor(self.ratio * 100) / 100:.2f}"


def checks(theme: Theme) -> list[Check]:
    """Every contrast of the theme that is checked: 4.5 for a text (WCAG 1.4.3), 3 for a chart's mark (1.4.11)."""
    out = []
    for mode, side in theme.sides.items():
        page = theme.page(mode)

        def add(what: str, color: str, where: str, behind: str, least: float, mode: str = mode) -> None:
            out.append(Check(mode, what, color, where, behind, contrast(color, behind), least))

        for where in ("background", "panels"):
            behind, name = page[where], f"{where} {page[where]}"
            add(f"text {page['text']}", page["text"], name, behind, 4.5)
            # captions and hints, at 60% opacity (Streamlit 1.64.0)
            add(f"text {page['text']} of the captions, drawn at 60%,", _over(page["text"], 0.6, behind), name, behind, 4.5)
            # A choice selected is written in the primary colour on a tenth of it (Streamlit 1.64.0).
            add(f"primary {page['primary']}, which a selected choice is written in,", page["primary"], name,
                _over(page["primary"], 0.1, behind), 4.5)
            for state, c in side.states:  # each is written on a tint of itself (Streamlit 1.64.0, in Chromium)
                if c:
                    add(f"{state} {c}, which a message is written in,", c, name, _over(c, 0.1 if mode == LIGHT else 0.2, behind), 4.5)
            add(f"the links' {LINKS[mode]}", LINKS[mode], name, behind, 4.5)
        for c in theme.series(mode):
            add(f"chart colour {c}", c, f"background {page['background']}", page["background"], 3)
        if side.scale:
            add(f"the scale's low end {side.scale[0]}", side.scale[0], f"its high end {side.scale[1]}", side.scale[1], 3)
    return out


def warnings(theme: Theme) -> list[str]:
    """Each of the ``checks`` under its minimum. Not named: the captions of a text that is itself too low, and a chart
    colour of yamlboard's that is under it on yamlboard's own background too."""
    low = [c for c in checks(theme) if c.low]
    texts = {(c.mode, c.where) for c in low if c.what == f"text {c.color}"}
    return [f"{c.mode}: {c.what} on {c.where} has a contrast of {c.shown}, under {c.least:g}" for c in low
            if not ("captions" in c.what and (c.mode, c.where) in texts)
            and not (c.what.startswith("chart colour") and c.color not in theme.sides[c.mode].charts
                     and contrast(c.color, PAGE[c.mode]["background"]) < 3)]


# --- what the board reads ---------------------------------------------------------------------------------------


def variables(theme: Theme, given: Collection[str] = ()) -> dict[str, str]:
    """Streamlit's theme options, as environment variables. One side is the only theme; with two, Streamlit follows the
    reader's system and offers both in its menu. ``given``: the variables the operator sets, whatever the way. They win,
    and a side whose base or background is theirs keeps Streamlit's colours for the links and the messages: ours were
    chosen for our backgrounds."""
    names = {"primary": "PRIMARY_COLOR", "background": "BACKGROUND_COLOR", "panels": "SECONDARY_BACKGROUND_COLOR", "text": "TEXT_COLOR"}

    def options(mode: str, prefix: str = "STREAMLIT_THEME_") -> dict[str, str]:
        out = {names[k]: v for k, v in theme.page(mode).items()}
        if borders := theme.sides[mode].borders:
            out |= {"BORDER_COLOR": borders, "SHOW_WIDGET_BORDER": "true"}
        if not {"STREAMLIT_THEME_BASE", f"{prefix}BACKGROUND_COLOR"} & set(given):
            out |= {"LINK_COLOR": LINKS[mode]} | {f"{hue}_TEXT_COLOR": v for hue, v in MESSAGES[mode].items()}
        for state, hues in (("good", ("GREEN",)), ("warning", ("YELLOW", "ORANGE")), ("bad", ("RED",))):
            if c := getattr(theme.sides[mode].states, state):
                out |= {f"{hue}_{part}": c for hue in hues for part in ("COLOR", "TEXT_COLOR")}
        return {f"{prefix}{k}": v for k, v in out.items() if f"{prefix}{k}" not in given}

    both = {f"STREAMLIT_THEME_{k}": f'"{FAMILIES[use]}", {rest}' for use, k, rest in (
        ("text", "FONT", "sans-serif"), ("headings", "HEADING_FONT", "sans-serif"), ("code", "CODE_FONT", "monospace"))
        if getattr(theme.fonts, use)}
    if theme.corners:
        both["STREAMLIT_THEME_BASE_RADIUS"] = theme.corners
    both = {k: v for k, v in both.items() if k not in given}
    modes = list(theme.sides)
    if len(modes) == 1:
        return both | ({} if "STREAMLIT_THEME_BASE" in given else {"STREAMLIT_THEME_BASE": modes[0]}) | options(modes[0])
    return both | {k: v for m in modes for k, v in options(m, f"STREAMLIT_THEME_{m.upper()}_").items()}


@functools.lru_cache(maxsize=8)
def _read(path: str) -> Theme:
    return load(path)


def current(env: Mapping[str, str] = os.environ) -> Theme:
    """The board's theme: ``yamlboard run`` names its file, checked, in ``$YAMLBOARD_THEME``. Without a file, yamlboard's own, on
    the side that Streamlit's ``theme.base`` asked the command for."""
    path = env.get(VAR)
    return _read(path) if path else Theme(dark=Side()) if env.get(SIDE) == DARK else Theme()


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


def scale_said() -> str:
    """How a map's colours read, for its caption: a text of ``i18n.known``."""
    own = scale()
    return mark("dark: low, light: high") if own and _luminance(own[0]) < _luminance(own[1]) else mark("light: low, dark: high")


def scale() -> tuple[str, str] | None:
    """The two ends of the theme's colour scale, for this reader; None: the maps' own."""
    return current().sides[mode()].scale


def apart(used: Iterable[str], candidates: Sequence[str]) -> str:
    """The first of ``candidates`` that looks like none of ``used``, else the one furthest from them."""
    taken = [_rgb(h) for u in used if (h := _hex(u))]
    far = {c: min((math.dist(_rgb(c), u) for u in taken), default=math.inf) for c in candidates}
    return next((c for c, d in far.items() if d >= APART), max(far, key=far.__getitem__))


def line() -> str:
    """A line over the columns of a chart, where theirs are not close to it."""
    return _on_page(LINE)


# --- outside the board ------------------------------------------------------------------------------------------


RADIUS = {"none": 0, "small": 6, "medium": 8, "large": 16, "full": 24}  # px, near Streamlit's


@dataclass(frozen=True)
class Look:
    """One side of a theme as plain values, for what is not a page of the board: an email, an exported page, a board
    embedded. Every colour is a ``#rrggbb``, yamlboard's where the theme has none."""

    title: str
    mode: str
    logo: File | None  # many mail programs show neither an SVG nor a ``data:`` address
    primary: str
    on_primary: str  # a text over it
    background: str
    panels: str
    text: str
    soft: str  # axes, legends, notes
    borders: str
    link: str
    series: tuple[str, ...]
    scale: tuple[str, str] | None
    states: Mapping[str, str]  # good, warning, bad: with a sign or a word beside, never by the colour alone
    fonts: Mapping[str, str]  # text, headings, code: the value of a CSS font-family
    font_css: str  # the rules those names need, "" without a font of the theme's
    font_files: tuple[FontFile, ...]  # the same fonts, for what writes its own rules
    radius: int  # of the corners, in px
    footer: str | None  # text to escape
    help: tuple[str, str] | None  # text to escape, and an address


def look(theme: Theme, mode: str | None = None) -> Look:
    """``theme`` on one side; none named: light, else the only one it has."""
    mode = mode or (LIGHT if LIGHT in theme.sides else DARK)
    side, page = theme.sides[mode], theme.page(mode)
    own = {use: f'"{FAMILIES[use]}", ' if getattr(theme.fonts, use) else "" for use in FAMILIES}
    own["headings"] = own["headings"] or own["text"]
    rest = {"text": "system-ui, sans-serif", "headings": "system-ui, sans-serif", "code": "ui-monospace, monospace"}
    return Look(
        title=theme.title, mode=mode, logo=_image_file(theme.logo_of(mode)), **{k: v.lower() for k, v in page.items()},
        on_primary=on_primary(page["primary"]), soft=SOFT[mode].lower(),
        borders=(side.borders or _over(page["text"], 0.2, page["background"])).lower(), link=LINKS[mode].lower(),
        series=tuple(c.lower() for c in theme.series(mode)), scale=side.scale,
        states={k: (getattr(side.states, k) or v).lower() for k, v in STATES[mode].items()},
        fonts={use: own[use] + rest[use] for use in FAMILIES}, font_css=font_css(theme), font_files=_font_files(theme.fonts),
        radius=RADIUS[theme.corners or "medium"], footer=theme.footer, help=(theme.help.text, theme.help.link) if theme.help else None)


def _image_file(image: str | None) -> File | None:
    """A loaded theme's image."""
    if image is None:
        return None
    if image.startswith("<"):
        return File(image.encode(), "image/svg+xml")
    return File(Path(image).read_bytes(), f"image/{Path(image).suffix.lower()[1:].replace('jpg', 'jpeg')}")


def ink() -> str:
    """What a graph's boxes are written in."""
    return _on_page(INK)


def soft() -> str:
    """The charts' axes and legends, a graph's links, a Gantt chart's line of now."""
    return _on_page(SOFT)


def series() -> list[str]:
    """The charts' colours, for this reader."""
    return current().series(mode())


OTHERS = "#8C8C8C"  # the series of a chart that its legend does not name: 3.4:1 on the light page, 5.6:1 on the dark one


def others() -> str:
    """The grey of a chart's unnamed series, which reads on this reader's page (3:1): on a theme's own background, the nearest to
    ``OTHERS`` that does."""
    page = current().page(mode())["background"]
    greys = sorted((f"#{v:02X}{v:02X}{v:02X}" for v in range(0, 256, 4)), key=lambda c: math.dist(_rgb(c), _rgb(OTHERS)))
    return next(c for c in (OTHERS, *greys) if contrast(c, page) >= 3)  # there is one: black or white reads at 4.5 on any


SPARE = {LIGHT: "#7A4A1E", DARK: "#5FD0E5"}  # brown, sky blue: 7.4:1 and 10.5:1 on our pages, told from the seven colours before and from the grey


def _grey(color: str) -> bool:
    """Whether a colour has too little of one to be told from a grey on a thin line or bar."""
    rgb = _rgb(color)
    return max(rgb) - min(rgb) < 40


def few(side: str | None = None) -> list[str]:
    """``series`` for a chart whose other values are grey (``others``): its greys last, and in their place ``SPARE``, or the
    colours furthest from the rest. ``side``: this reader's, unless given."""
    own = current().series(side or mode())
    coloured = [c for c in own if not _grey(c)]
    if len(coloured) == len(own):
        return own
    page, spare = current().page(side or mode())["background"], SPARE[side or mode()]
    if contrast(spare, page) >= 3 and apart([OTHERS, *coloured], [spare, page]) == spare:
        coloured.append(spare)
    filled = _filled((OTHERS, *coloured), page, len(own) + 1)[1:]
    return [*filled, *(c for c in own if _grey(c))]


def coloured_first(candidates: Sequence[str]) -> list[str]:
    """The same colours, the greys last."""
    return sorted(candidates, key=_grey)


__all__ = [
    "DARK",
    "FAMILIES",
    "INK",
    "LIGHT",
    "LINE",
    "SERIES",
    "SOFT",
    "THEME_FILE",
    "VAR",
    "File",
    "FontFile",
    "Look",
    "Side",
    "Theme",
    "ThemeError",
    "apart",
    "contrast",
    "current",
    "find",
    "font_css",
    "ink",
    "line",
    "load",
    "look",
    "mode",
    "on_primary",
    "primary",
    "scale",
    "scale_said",
    "series",
    "soft",
    "variables",
    "warnings",
]
