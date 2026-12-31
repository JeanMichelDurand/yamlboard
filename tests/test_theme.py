"""The board's logo and colours (``theme.yml``)."""

import math
import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from tests.conftest import EXAMPLES
from tests.test_app import APP
from yamlboard import charts, cli, gantt, graphs, names, theme
from yamlboard.schema import load_reports

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><rect width="8" height="8" fill="{}"/></svg>'
BOTH = """title: Northwind reports
logo: logo.svg
light: {primary: "#0F766E", charts: ["#0f766e", "#C2410C"]}
dark: {logo: night.svg, primary: "#5EEAD4", charts: ["#2DD4BF"]}
"""


@pytest.fixture
def write(tmp_path):
    (tmp_path / "logo.svg").write_text(SVG.format("#0f766e"))
    (tmp_path / "night.svg").write_text(SVG.format("#ccfbf1"))

    def write(text, name="theme.yml"):
        (tmp_path / name).write_text(text, encoding="utf-8")
        return tmp_path / name

    return write


def test_no_theme_is_the_board_of_before():
    assert theme.variables(theme.Theme()).items() >= {
        "STREAMLIT_THEME_BASE": "light", "STREAMLIT_THEME_PRIMARY_COLOR": "#174D98",
        "STREAMLIT_THEME_BACKGROUND_COLOR": "#FFFFFF", "STREAMLIT_THEME_SECONDARY_BACKGROUND_COLOR": "#EEF3F8",
        "STREAMLIT_THEME_TEXT_COLOR": "#0B0B0B"}.items()
    assert theme.mode() == "light" and theme.series() == charts.PALETTE


def test_the_colours_of_yamlboard_are_readable_on_both_sides():
    assert theme.warnings(theme.Theme(light={}, dark={})) == []


def test_a_theme_reaches_streamlit_and_the_charts(write):
    t = theme.load(write(BOTH))
    env = theme.variables(t)
    assert env["STREAMLIT_THEME_LIGHT_PRIMARY_COLOR"] == "#0f766e" and env["STREAMLIT_THEME_DARK_PRIMARY_COLOR"] == "#5eead4"
    assert env["STREAMLIT_THEME_DARK_BACKGROUND_COLOR"] == "#0E1117" and "STREAMLIT_THEME_BASE" not in env
    assert "#0f766e" in t.logo_of("light") and "#ccfbf1" in t.logo_of("dark")
    light = t.series("light")
    assert light[:2] == ["#0f766e", "#c2410c"] and "#2A78D6" in light and len(light) <= 8
    assert "#EB6834" not in light  # too near the theme's own orange


def test_one_side_is_the_only_one(write, monkeypatch):
    t = theme.load(write("dark:\n"))
    assert theme.variables(t)["STREAMLIT_THEME_BASE"] == "dark"
    monkeypatch.setenv(theme.VAR, str(write("dark:\n", "night.yml")))
    monkeypatch.setattr(theme, "_reader_mode", lambda: "light")  # the reader's system, not what the board shows
    assert theme.mode() == "dark"


@pytest.mark.parametrize(("text", "why"), [
    ("light: {primary: #174D98\n}", "no colour: write it in quotes"),
    ("light: {primary: navy}", "is not a #rrggbb colour"),
    ("light: {accent: '#174D98'}", "light.accent"),
    ("light: {charts: '#174D98'}", "light.charts"),
    ("logo: missing.svg", "no file 'missing.svg'"),
    ("logo: https://example.com/logo.svg", "beside the theme"),
    ("dark: {logo: theme.yml}", "dark.logo: 'theme.yml' is not an image"),
    ("- a", "expected keys"),
    ("light: {", "theme.yml"),
])
def test_a_wrong_theme_says_what_is_wrong(write, text, why):
    with pytest.raises(theme.ThemeError, match="theme.yml") as e:
        theme.load(write(text))
    assert why in str(e.value)


SHAPE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><rect width="8" height="8"/></svg>'


def _streamlit_reads(image):
    """What st.logo does with an image: it raises on one it cannot read."""
    from streamlit.elements.lib.image_utils import image_to_url
    from streamlit.elements.lib.layout_utils import LayoutConfig

    return image_to_url(image, layout_config=LayoutConfig(width="content"), clamp=False, channels="RGB", output_format="auto",
                        image_id="logo")


@pytest.mark.parametrize("data", [
    SHAPE.encode(), b'<?xml version="1.0"?>' + SHAPE.encode(), f"<!-- Generator: a tool -->\n{SHAPE}".encode(),
    b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">' + SHAPE.encode(),
    SHAPE.encode("utf-8-sig"), f"\n\n{SHAPE}".encode(), SHAPE.encode("utf-16"),
    '<?xml version="1.0" encoding="iso-8859-1"?><svg xmlns="http://www.w3.org/2000/svg"><title>é</title></svg>'.encode("latin-1"),
    b'<s:svg xmlns:s="http://www.w3.org/2000/svg"><s:rect width="8" height="8"/></s:svg>',
    SHAPE.replace("<rect", '<linearGradient id="g"/><rect fill="url(#g)"').encode(),
])
@pytest.mark.parametrize("name", ["logo.svg", "LOGO.SVG"])
def test_an_svg_as_tools_write_them_reaches_streamlit(write, tmp_path, data, name):
    path = write(f"logo: {name}")
    (tmp_path / name).write_bytes(data)
    url = _streamlit_reads(theme.load(path).logo_of("light"))
    assert url.startswith("data:image/svg+xml;base64,")
    import base64
    import xml.etree.ElementTree as ET

    assert ET.fromstring(base64.b64decode(url.partition(",")[2])).tag == "{http://www.w3.org/2000/svg}svg"


@pytest.mark.parametrize(("name", "data", "why"), [
    ("logo.png", b"not an image", "no image"), ("logo.jpg", b"", "no image"), ("logo.png", SHAPE.encode(), "no image"),
    ("logo.svg", b"", "no SVG"), ("logo.svg", b"\xe9\xe9", "no SVG"), ("logo.svg", SHAPE.replace("rect", "ré ct").encode("latin-1"), "no SVG"),
    ("logo.svg", b"<html/>", "no SVG"), ("logo.svg", b"<svg/>", "no SVG"), ("logo.svg", SHAPE[:-6].encode(), "no SVG"),
    ("logo.svg", b'<!DOCTYPE svg [<!ENTITY a "b">]>' + SHAPE.encode(), "entities"),
    ("logo.svg", b'<!DOCTYPE svg [<!ENTITY a SYSTEM "file:///etc/passwd">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>', "entities"),
    ("logo.svg", SHAPE.replace("<rect", '<image href="https://example.com/a.png"/><rect').encode(), "outside"),
    ("logo.svg", SHAPE.replace("<rect", '<rect fill="url(https://example.com/a)"').encode(), "outside"),
    ("logo.svg", SHAPE.replace("<rect", "<style>@import 'a.css';</style><rect").encode(), "outside"),
    ("logo.svg", SHAPE.replace("<rect", "<script>x</script><rect").encode(), "script"),
])
def test_an_image_that_would_fail_every_page_is_refused(write, tmp_path, name, data, why):
    path = write(f"logo: {name}")
    (tmp_path / name).write_bytes(data)
    with pytest.raises(theme.ThemeError, match=why) as e:
        theme.load(path)
    assert name in str(e.value)


def inner(text):
    return f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 8 8">{text}</svg>'.encode()


@pytest.mark.parametrize(("text", "why"), [
    ('<rect onload="x()"/>', "it runs a script (onload)"), ('<g><path ONCLICK="x()"/></g>', "runs a script"),
    ('<foreignObject><body xmlns="http://www.w3.org/1999/xhtml"/></foreignObject>', "<foreignObject>"),
    ("<foreignObject><rect/></foreignObject>", "<foreignObject>"),
    ('<use id="a"><set attributeName="href" to="javascript:x"/></use>', "<set>"),
    ('<rect><animate attributeName="x" to="1"/></rect>', "<animate>"), ('<a href="#b"><rect/></a>', "<a>"),
    ('<use href="javascript:x"/>', "outside"), ('<use xlink:href=" JavaScript:x"/>', "outside"),
    ('<image href="data:text/html;base64,eA=="/>', "outside"), ('<image href="data:image/svg+xml;base64,eA=="/>', "outside"),
    ('<use href="data:image/png;base64,eA=="/>', "outside"),
    ("<style>a { fill: image-set('https://example.com/a.png' 1x) }</style>", "image-set"),
    ("<rect style=\"fill: -webkit-image-set('a.png' 1x)\"/>", "image-set"),
    (r"<style>a { fill: u\72l(https://example.com/a) }</style>", "escaped"), (r'<rect fill="u\72 l(https://example.com/a)"/>', "escaped"),
    (r"<style>@\69mport 'a.css';</style>", "escaped"), ("<style>@IMPORT 'a.css';</style>", "outside"),
    ("<style>/* x */ a { fill: url( 'https://example.com/a' ) }</style>", "outside"),
    ("<style>a { fill: url('https://example.com/a }</style>", "broken"), ("<style>a { fill: url(data:text/html,x) }</style>", "outside"),
    ("<style>a { width: expression(x) }</style>", "expression"),
    # A comment within a string is none: what follows it is read, by a browser too.
    ("""<style>a{font-family:"/*"} rect{fill:url(https://example.com/1)} b{font-family:"*/"}</style>""", "outside"),
    ("""<rect style="font-family:'/*'; fill:url(https://example.com/1); font:'*/'"/>""", "outside"),
    ("""<rect style="fill:/*'*/url(https://example.com/1)/*'*/"/>""", "outside"),
    ("<style>a{}<g/>@import 'https://example.com/3';</style>", "holds an element"),
    ("<style>a { fill: url(#a) } /* never closed</style>", "does not end"), ("<style>a { fill: url(#a); font-family: 'x }</style>", "does not end"),
    ("<style>a { fill: local(x) }</style>", "local"), ("<style>a { fill: url(data:font/woff2;base64,eA==) }</style>", "outside"),
    ("<style>@font-face { src: url(https://example.com/a.woff2) format('woff2') }</style>", "outside"),
    ("<style>@font-face { font-family: a } a { fill: url(data:application/octet-stream;base64,eA==) }</style>", "outside"),
    ("<style>a { fill: linear-gradient(red, blue) }</style>", "linear-gradient"),
    ('<g id="a"><use href="#a"/></g>', "drawn with itself"), ("<style>@keyframes a { to { x: 1 } }</style>", "a rule"),
])
def test_an_svg_that_does_more_than_draw_is_refused(write, tmp_path, text, why):
    path = write("logo: logo.svg")
    (tmp_path / "logo.svg").write_bytes(inner(text))
    with pytest.raises(theme.ThemeError) as e:
        theme.load(path)
    assert why in str(e.value) and "logo.svg" in str(e.value)


@pytest.mark.parametrize(("text", "kept"), [
    ('<text>Acme <x:a xmlns:x="urn:x">not shown</x:a>Corp</text>', ">Acme Corp</text>"),
    ('<text><x:a xmlns:x="urn:x"/>Acme<tspan>Corp</tspan><x:a xmlns:x="urn:x"/> SA</text>', ">Acme<tspan>Corp</tspan> SA</text>"),
    ('<rect transform-origin="4 4" transform="rotate(45)"/>', 'transform-origin="4 4"'),
    ('<switch><g requiredExtensions="urn:none"/><g/></switch>', 'requiredExtensions="urn:none"'),
    ("<style>@font-face { font-family: a; src: local('A'), url(data:application/octet-stream;base64,eA==) format('woff2') }</style>", "octet-stream"),
    ("<style>g:nth-child(2) > :is(rect, path):not(.a) { fill: red }</style>", ":nth-child(2)"),
    ("<style>/* it's a comment */ a { fill: url( '#g' ) }</style>", "url( '#g' )"),
    ('<use href=""/><image xlink:href=" "/>', "<use /><image />")])
def test_an_ordinary_svg_keeps_what_it_draws(write, tmp_path, text, kept):
    path = write("logo: logo.svg")
    (tmp_path / "logo.svg").write_bytes(inner(text))
    assert kept in theme.load(path).logo_of("light")


def test_a_logo_never_keeps_the_board_or_a_browser_busy(write, tmp_path):
    path = write("logo: logo.svg")

    def refused(data):
        (tmp_path / "logo.svg").write_bytes(data)
        started = time.monotonic()
        with pytest.raises(theme.ThemeError) as e:
            theme.load(path)
        assert time.monotonic() - started < 5  # 12 s for the first, before
        return str(e.value)

    assert "broken url" in refused(inner("<style>" + "url(" + " " * 500_000 + "</style>"))
    assert "broken url" in refused(inner("<style>" + ("url(" + " " * 2_000) * 100 + "</style>"))
    assert "does not end" in refused(inner("<style>(" + "a" * 500_000 + "/*" * 100_000 + "</style>"))
    assert "over 2,000,000" in refused(inner(" " * 2_000_000))
    copies = '<g id="a0"><rect/></g>' + "".join(f'<g id="a{n}">' + f'<use href="#a{n - 1}"/>' * 10 + "</g>" for n in range(1, 10))
    assert "more than 100,000 shapes" in refused(inner(copies))
    patterns = '<pattern id="a0"><rect/></pattern>' + "".join(
        f'<pattern id="a{n}">' + f'<rect style="fill:url(#a{n - 1})"/>' * 10 + "</pattern>" for n in range(1, 10))
    assert "more than 100,000 shapes" in refused(inner(patterns))
    assert "more than 100,000 shapes" in refused(inner(copies.replace("#a", "#%61")))  # as a browser reads it: #a
    decoys = "".join(f'<g id="%61{n}"/>' for n in range(10))
    assert "more than 100,000 shapes" in refused(inner(decoys + copies.replace("#a", "#%61")))
    for name, written in (("é", "%C3%A9"), ("é", "%E9"), ("a5", "a&#10;5"), ("a5", "%61&#9;5&#13;"), ("a\u00a0", "a\u00a0"), ("a", "a ")):
        assert "drawn with itself" in refused(inner(f'<g id="{name}"><use href="#{written}"/></g>')), written
        if "&" not in written:
            assert "drawn with itself" in refused(inner(f"""<g id="{name}"><g style="fill:url('#{written}')"/></g>""")), written
    assert "outside the file" in refused(inner('<use href="\u00a0#a"/>'))  # an address, to a browser

    def gradient(stops, more="", name="g"):
        return f'<linearGradient id="{name}"{more}>' + "<stop/>" * stops + "</linearGradient>"

    def chain(length):
        return gradient(5, name="g0") + "".join(gradient(0, f' href="#g{n - 1}"', f"g{n}") for n in range(1, length))

    assert "more than 100,000 shapes" in refused(inner(gradient(10_000) + '<path fill="url(#g)"/>' * 15_000))
    assert refused(inner(chain(16_000) + '<path fill="url(#g15999)"/>'))
    assert "more than 100,000 shapes" in refused(inner(chain(200) + '<path fill="url(#g199)"/>' * 40_000))
    for drawn in ('<g id="a"><rect/><rect/></g>' + '<use href="#a"/>' * 1_000, '<use href="#"/><use href="#none"/>',
                  '<g id="100%25"><rect/></g><use href="#100%25"/>', gradient(5) + '<path fill="url(#g)"/>' * 20_000,
                  chain(6) + '<path fill="url(#g5)"/>' * 20_000):
        (tmp_path / "logo.svg").write_bytes(inner(drawn))
        assert theme.load(path), drawn[:40]


# Written as each tool writes them, their editors' data included.
INKSCAPE = """<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
  xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd" xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" viewBox="0 0 8 8"
  inkscape:version="1.3" sodipodi:docname="logo.svg"><sodipodi:namedview id="base" inkscape:zoom="1"/><metadata><rdf:RDF/></metadata>
  <defs><linearGradient id="g" inkscape:collect="always"><stop offset="0" style="stop-color:#0f766e;stop-opacity:1"/></linearGradient>
  <linearGradient id="h" xlink:href="#g" gradientTransform="translate(1,1)"/></defs>
  <g inkscape:groupmode="layer" inkscape:label="Layer 1"><path d="M0 0h8v8z" style="fill:url(#h);-inkscape-font-specification:'sans-serif, Bold'"/></g></svg>"""
ILLUSTRATOR = """<!-- Generator: Adobe Illustrator 27.0 --><svg version="1.1" id="Layer_1" xmlns="http://www.w3.org/2000/svg" x="0px" y="0px"
  xmlns:i="http://ns.adobe.com/AdobeIllustrator/10.0/" viewBox="0 0 8 8" style="enable-background:new 0 0 8 8;" xml:space="preserve">
  <style type="text/css">.st0{clip-path:url(#SVGID_1_);} .st1{fill:#174D98;font-family:'MyriadPro-Regular';}</style>
  <switch><foreignObject requiredExtensions="http://ns.adobe.com/AdobeIllustrator/10.0/" x="0" y="0" width="1" height="1"><i:aipgfRef/></foreignObject>
  <g i:extraneous="self"><rect class="st1" data-name="Blue" width="8" height="8"/></g></switch></svg>"""
FIGMA = """<svg width="8" height="8" viewBox="0 0 8 8" fill="none" xmlns="http://www.w3.org/2000/svg"><g filter="url(#f)">
  <mask id="m" style="mask-type:alpha" maskUnits="userSpaceOnUse" x="0" y="0" width="8" height="8"><rect width="8" height="8" fill="#D9D9D9"/></mask>
  <g mask="url(#m)" style="mix-blend-mode:multiply"><path fill-rule="evenodd" clip-rule="evenodd" d="M0 0h8v8z" fill="url(#p)"/></g></g>
  <defs><filter id="f" color-interpolation-filters="sRGB"><feFlood flood-opacity="0" result="b"/><feBlend mode="normal" in="SourceGraphic" in2="b"/></filter>
  <pattern id="p" patternContentUnits="objectBoundingBox" width="1" height="1"><use href="#i" transform="scale(0.5)"/></pattern>
  <image id="i" width="2" height="2" href="data:image/png;base64,iVBORw0KGgo="/></defs></svg>"""


@pytest.mark.parametrize(("svg", "kept"), [
    (INKSCAPE, ["fill:url(#h)", 'gradientTransform="translate(1,1)"', "stop-color:#0f766e"]),
    (ILLUSTRATOR, [".st0{clip-path:url(#SVGID_1_);}", 'class="st1"']), (FIGMA, ["mask-type:alpha", "data:image/png", 'in2="b"', 'href="#i"'])])
def test_the_logos_of_drawing_tools_load(write, tmp_path, svg, kept):
    path = write("logo: logo.svg")
    (tmp_path / "logo.svg").write_text(svg)
    out = theme.load(path).logo_of("light")
    assert all(k in out for k in kept)
    assert not [w for w in ("inkscape:", "sodipodi", "rdf", "aipgf", "foreignObject", "data-name", "extraneous") if w in out]


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "WEBP", "GIF"])
def test_a_bitmap_is_read_whole(write, tmp_path, kind):
    from PIL import Image

    name = f"logo.{kind.lower()}"
    path = write(f"logo: {name}")
    Image.effect_noise((64, 64), 90).convert("RGB").save(tmp_path / name, kind)
    assert theme.load(path).logo_of("light") == str((tmp_path / name).resolve())
    (tmp_path / name).write_bytes((tmp_path / name).read_bytes()[:200])  # cut short
    with pytest.raises(theme.ThemeError, match="logo"):
        theme.load(path)


def test_an_image_stays_in_the_folder_of_the_theme(write, tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "secret.svg").write_text(SHAPE)
    (tmp_path / "in" / "real.svg").write_text(SHAPE)
    (tmp_path / "in" / "out.svg").symlink_to(tmp_path / "secret.svg")
    (tmp_path / "in" / "near.svg").symlink_to("real.svg")  # as Kubernetes mounts a ConfigMap
    for name in ("../secret.svg", str(tmp_path / "secret.svg"), "out.svg"):
        with pytest.raises(theme.ThemeError, match="outside"):
            theme.load(write(f"logo: {name}", "in/theme.yml"))
    assert theme.load(write("logo: near.svg", "in/theme.yml")).logo_of("light").startswith("<svg")


@pytest.mark.parametrize("text", ['title: "  "', 'title: ""', 'logo: ""', 'icon: " "', 'dark: {logo: ""}'])
def test_an_empty_text_is_refused(write, text):
    with pytest.raises(theme.ThemeError, match="empty"):
        theme.load(write(text))


def test_contrasts_that_are_too_low_are_named(write):
    assert theme.contrast("#000000", "#ffffff") == pytest.approx(21)
    said = theme.warnings(theme.load(write('light: {primary: "#FFD400", text: "#6B7280", charts: ["#FFE680", "#0F766E"]}')))
    assert any("primary #ffd400" in w and "under 4.5" in w for w in said)
    assert any("drawn at 60%" in w for w in said)
    assert [w for w in said if "chart colour" in w] == [
        "light: chart colour #ffe680 on background #FFFFFF has a contrast of 1.24, under 3"]


def test_yamlboards_chart_colours_are_checked_on_a_background_of_the_theme(write):
    said = theme.warnings(theme.load(write('dark: {background: "#5B6470"}')))
    assert any("chart colour #338CED" in w for w in said)


def test_messages_read_on_their_tint_on_the_page_and_the_panels():
    tints = {"light": {"GREEN": ("#21c354", 0.1), "RED": ("#ff2b2b", 0.1), "YELLOW": ("#ffff12", 0.1), "ORANGE": ("#ffa421", 0.1)},
             "dark": {"RED": ("#ff6c6c", 0.2), "BLUE": ("#3d9df3", 0.2)}}  # Streamlit 1.64.0
    for side, texts in theme.MESSAGES.items():
        assert texts.keys() == tints[side].keys()
        for hue, text in texts.items():
            for where in ("background", "panels"):
                behind = theme._over(*tints[side][hue], theme.PAGE[side][where])
                assert theme.contrast(text, behind) >= 4.5, (side, hue, where)
                assert theme.contrast(theme.LINKS[side], behind) >= 4.5, (side, hue, where)


def test_a_main_button_is_written_in_what_reads_on_it():
    assert theme.on_primary("#174D98") == "#ffffff" and theme.on_primary("#8AB8F0") == "#0b0b0b"


def test_a_theme_is_no_report_and_a_report_named_theme_stays_one(write, tmp_path):
    assert theme.find(tmp_path) is None
    write(BOTH)
    assert load_reports(tmp_path) == ({}, {}) and theme.find(tmp_path) == tmp_path / "theme.yml"
    write("id: theme\ntitle: Theme\nsql: select 1 as a\nresult_columns: [{name: a}]\n")
    assert list(load_reports(tmp_path)[0]) == ["theme"] and theme.find(tmp_path) is None


# --- the commands -----------------------------------------------------------------------------------------------


@pytest.fixture
def started(monkeypatch, tmp_path):
    """The environment of the app a command starts."""
    seen = {}
    monkeypatch.setattr(cli, "_call", lambda cmd, env: seen.clear() or seen.update(env) or 0)

    def start(*argv):
        cli.main([*argv, "--log-dir", str(tmp_path / "logs")])
        return seen

    return start


def test_run_finds_the_theme_of_the_folder(write, started, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(theme.VAR, raising=False)
    path = write('light: {primary: "#FFD400"}')
    env = started("run", str(tmp_path))
    assert env[theme.VAR] == str(path) and env["STREAMLIT_THEME_PRIMARY_COLOR"] == "#ffd400"
    assert "warning" in capsys.readouterr().err
    other = write('light: {primary: "#0F766E"}', "other.yml")
    assert started("run", str(tmp_path), "--theme", str(other))["STREAMLIT_THEME_PRIMARY_COLOR"] == "#0f766e"
    monkeypatch.setenv(theme.VAR, str(other))
    assert started("run", str(tmp_path))["STREAMLIT_THEME_PRIMARY_COLOR"] == "#0f766e"
    monkeypatch.setenv("STREAMLIT_THEME_PRIMARY_COLOR", "#000000")
    assert started("run", str(tmp_path))["STREAMLIT_THEME_PRIMARY_COLOR"] == "#000000"  # as without a theme


TINTED = {"STREAMLIT_THEME_LINK_COLOR", "STREAMLIT_THEME_GREEN_TEXT_COLOR", "STREAMLIT_THEME_RED_TEXT_COLOR",
          "STREAMLIT_THEME_YELLOW_TEXT_COLOR", "STREAMLIT_THEME_ORANGE_TEXT_COLOR"}
DARK = {"STREAMLIT_THEME_BASE": "dark", "STREAMLIT_THEME_BACKGROUND_COLOR": "#0E1117", "STREAMLIT_THEME_TEXT_COLOR": "#FAFAFA"}


def test_our_links_and_messages_are_for_our_backgrounds(started, tmp_path, monkeypatch):
    """A board that 1.11 showed dark, with Streamlit's own options and no theme.yml."""
    monkeypatch.delenv(theme.VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    assert started("run", str(tmp_path)).keys() >= TINTED
    for argv in (["--theme.backgroundColor=#0E1117"], ["--theme.base=dark", "--theme.backgroundColor=#0E1117"], ["--theme.base=light"]):
        env = started("run", str(tmp_path), *argv)
        assert not env.keys() & TINTED and theme.SIDE not in env, argv
    assert started("run", str(tmp_path), "--theme.primaryColor=#008000").keys() >= TINTED
    for k, v in DARK.items():
        monkeypatch.setenv(k, v)
    env = started("run", str(tmp_path))
    assert not env.keys() & TINTED and {k: env[k] for k in DARK} == DARK


@pytest.mark.parametrize("how", ["variable", "one word", "two words"])
def test_a_dark_base_makes_the_board_dark(started, tmp_path, monkeypatch, how):
    """It stayed light, with the links and the messages of a dark page. A theme file says its own sides."""
    monkeypatch.delenv(theme.VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    if how == "variable":
        monkeypatch.setenv("STREAMLIT_THEME_BASE", "dark")
    argv = {"variable": [], "one word": ["--theme.base=dark"], "two words": ["--theme.base", "light", "--theme.base", "dark"]}[how]
    dark = theme.Theme.model_validate({"dark": None})
    env = started("run", str(tmp_path), *argv)
    assert env.items() >= theme.variables(dark).items() and theme.current(env) == dark
    assert started("run", str(tmp_path), *argv, "--theme.primaryColor=red").items() >= {
        "STREAMLIT_THEME_BACKGROUND_COLOR": theme.PAGE["dark"]["background"]}.items()
    (tmp_path / "theme.yml").write_text("light: {primary: '#0f766e'}\n")
    env = started("run", str(tmp_path), *argv)
    assert theme.SIDE not in env and list(theme.current(env).sides) == ["light"]


def test_a_board_without_a_theme_has_the_themes_own_colours():
    """names.py repeats them, for a start that does not load theme.py."""
    assert theme.variables(theme.Theme()) == names.OWN_THEME


@pytest.mark.parametrize("home", [False, True])
def test_the_colours_of_config_toml_that_the_board_left_alone_still_win(started, tmp_path, monkeypatch, home):
    from streamlit import config

    monkeypatch.delenv(theme.VAR, raising=False)
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere" if home else tmp_path)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path if home else tmp_path / "elsewhere"))
    (tmp_path / ".streamlit").mkdir()
    (tmp_path / ".streamlit" / "config.toml").write_text('[theme]\nlinkColor = "#112233"\ntextColor = "#445566"\n')
    try:
        env = started("run", str(tmp_path))
    finally:
        (tmp_path / ".streamlit" / "config.toml").unlink()
        config.get_config_options(force_reparse=True)
    assert "STREAMLIT_THEME_LINK_COLOR" not in env  # the file's
    assert env["STREAMLIT_THEME_TEXT_COLOR"] == "#0B0B0B" and "STREAMLIT_THEME_RED_TEXT_COLOR" in env


def test_the_dark_side_alone_can_be_the_operators(write, started, monkeypatch, tmp_path):
    monkeypatch.delenv(theme.VAR, raising=False)
    write(BOTH)
    env = started("run", str(tmp_path), "--theme.dark.backgroundColor=#222222")
    assert "STREAMLIT_THEME_DARK_LINK_COLOR" not in env and "STREAMLIT_THEME_LIGHT_LINK_COLOR" in env


@pytest.mark.parametrize(("options", "side"), [
    ({}, "light"), ({"base": "light", "backgroundColor": "#FFFFFF"}, "light"),
    ({"base": "dark", "backgroundColor": "#0E1117"}, "dark"), ({"base": "light", "backgroundColor": "#0E1117"}, "dark"),
    ({"base": "dark", "backgroundColor": "#FFFFFF"}, "light"), ({"base": "dark"}, "dark"), ({"backgroundColor": "navy"}, "dark"),
    ({"backgroundColor": "rgb(250, 250, 250)"}, "light"), ({"base": "dark", "backgroundColor": "var(--x)"}, "dark"),
    ({"base": "https://example.com/theme.toml"}, "light"),
])
def test_axes_and_graphs_are_written_for_the_background_in_force(monkeypatch, options, side):
    monkeypatch.setattr(theme, "_option", options.get)
    assert (theme.soft(), theme.ink()) == (theme.SOFT[side], theme.INK[side])


def test_the_text_of_a_main_button_follows_the_colour_in_force(monkeypatch):
    monkeypatch.setattr(theme, "_option", {"primaryColor": "gold"}.get)
    assert theme.primary() == "#ffd700" and theme.on_primary(theme.primary()) == "#0b0b0b"


def test_the_dev_app_keeps_its_colours(write, started, monkeypatch):
    monkeypatch.setenv(theme.VAR, str(write(BOTH)))
    env = started("dev")
    assert theme.VAR not in env and env["STREAMLIT_THEME_PRIMARY_COLOR"] == "#174D98"


def test_run_does_not_start_on_a_theme_that_does_not_load(write, started, tmp_path, monkeypatch):
    monkeypatch.delenv(theme.VAR, raising=False)
    write("light: {primary: navy}")
    with pytest.raises(SystemExit, match="navy"):
        started("run", str(tmp_path))


def test_validate_checks_the_theme(write, tmp_path, capsys):
    write('light: {primary: "#FFD400"}')
    assert cli.main(["validate", str(tmp_path)]) == 0
    said = capsys.readouterr()
    assert "ok     theme.yml" in said.out and "warn   theme.yml: light: primary #ffd400" in said.err
    write("light: {primary: navy}")
    assert cli.main(["validate", str(tmp_path)]) == 1


# --- the pages --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("side", ["light", "dark"])
def test_the_page_draws_the_side_the_reader_sees(write, monkeypatch, side):
    import json

    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv(theme.VAR, str(write(BOTH)))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(EXAMPLES))
    monkeypatch.setattr(theme, "_reader_mode", lambda: side)
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["report"] = "sales"
    at.run()
    assert not at.exception and not at.error
    assert at.sidebar.header[0].value == "Northwind reports"
    spec = json.loads((at.get("arrow_vega_lite_chart") or at.get("vega_lite_chart"))[0].proto.spec)
    assert spec["encoding"]["color"]["scale"]["range"][0] == {"light": "#0f766e", "dark": "#2dd4bf"}[side]


TITLE = "R&D ![x](https://example.com/p.png) *plan* $5 to $6"


@pytest.mark.parametrize("page", ["report", "dashboard", "sign-in"])
def test_the_title_is_plain_text(write, monkeypatch, page):
    from streamlit.testing.v1 import AppTest

    from yamlboard import board, kept_dashboards

    monkeypatch.setenv(theme.VAR, str(write(f"title: {TITLE!r}")))
    monkeypatch.setenv("YAMLBOARD_REPORTS", str(EXAMPLES))
    if page == "sign-in":
        def show():
            from types import SimpleNamespace

            from yamlboard import board
            board._sign_in(SimpleNamespace(providers={"google": "Google"}))

        at = AppTest.from_function(show).run()
        shown = at.subheader[0].value.removeprefix("Sign in to ")
    else:
        at = AppTest.from_file(str(APP), default_timeout=60).run()
        at = at.switch_page("board_pages/dashboard.py").run() if page == "dashboard" else at
        shown = at.sidebar.header[0].value
    assert not at.exception
    assert shown == board.title() == kept_dashboards.as_text(TITLE)
    assert "![" not in shown.replace("\\!", "").replace("\\[", "") and " $" not in shown and " *" not in shown


def test_what_a_dark_board_draws_itself_is_light(write, monkeypatch):
    from tests.test_gantt import NOW, REPORT, rows

    monkeypatch.setenv(theme.VAR, str(write("dark:\n")))
    rule = gantt.build(gantt.bars(rows(), REPORT, NOW), REPORT).to_dict()["layer"][-1]
    assert rule["mark"]["color"] == theme.SOFT["dark"]
    import pandas as pd

    from tests.test_graphs import GRAPH, GRAPH_YAML
    from yamlboard.schema import parse_report

    empty = pd.DataFrame(columns=["yb_source", "yb_target", "yb_n", "yb_m"])
    assert theme.INK["dark"] in graphs.dot(empty, parse_report(GRAPH_YAML + GRAPH).graph, {}, False)


@pytest.mark.browser
@pytest.mark.parametrize("engine", ["vega", "plotly"])
def test_the_menu_of_the_page_changes_the_charts_too(write, tmp_path, engine):
    if engine == "plotly":
        pytest.importorskip("plotly")
    from playwright.sync_api import sync_playwright

    path = write(BOTH)
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    app = subprocess.Popen(
        [sys.executable, "-m", "yamlboard", "run", str(EXAMPLES), "--theme", str(path), "--charts", engine, "--log-dir",
         str(tmp_path / "logs"), f"--server.port={port}", "--server.address=127.0.0.1", "--server.headless=true"],
        stdout=(tmp_path / "out").open("w"), stderr=subprocess.STDOUT)
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    drawn = """(rgb) => [...document.querySelectorAll('[data-testid=stMain] svg path')].some(
        p => [p.getAttribute('stroke'), getComputedStyle(p).stroke].includes(rgb))"""
    try:
        for _ in range(300):
            try:
                direct.open(f"{url}/_stcore/health", timeout=1).close()
                break
            except OSError:
                assert app.poll() is None, (tmp_path / "out").read_text()
                time.sleep(0.1)
        else:
            pytest.fail("no answer in 30 s: " + (tmp_path / "out").read_text())
        with sync_playwright() as p:
            browser = getattr(p, os.environ["YAMLBOARD_TEST_BROWSER"]).launch()
            page = browser.new_page(color_scheme="light")
            page.goto(f"{url}/?report=Sales")
            page.wait_for_function(drawn, arg="rgb(15, 118, 110)", timeout=30_000)
            page.locator("[data-testid=stMainMenu]").click()
            page.get_by_role("menuitemradio", name="Dark").click(timeout=8_000)
            page.wait_for_function(drawn, arg="rgb(45, 212, 191)", timeout=15_000)
            browser.close()
    finally:
        app.terminate()
        app.wait(timeout=20)


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_a_theme_has_eight_colours_that_can_be_told_apart(mode):
    import itertools
    import random

    draw = random.Random(7)
    brands = [("#0f766e", "#c2410c"), ("#2dd4bf", "#fb923c"), ("#2a78d6", "#eb6834", "#1baf7a"), ("#174d98",), ()]
    brands += [tuple(f"#{draw.randrange(1 << 24):06x}" for _ in range(draw.randint(1, 7))) for _ in range(150)]
    for own, background in itertools.product(brands, ("#ffffff", "#f5f0e6") if mode == "light" else ("#0e1117", "#2b2f3a")):
        t = theme.Theme(**{mode: {"charts": own, "background": background}})
        series = t.series(mode)
        assert tuple(series[:len(own)]) == own and len(series) == 8
        for i, c in enumerate(series):
            if c in own or c in theme.SERIES[mode]:
                continue
            nearest = min(math.dist(theme._rgb(c), theme._rgb(o)) for o in series[:i])
            assert nearest >= theme.CLOSE and theme.contrast(c, background) >= 3, (own, series, c, nearest)
    assert theme.Theme(**{mode: {}}).series(mode) == theme.SERIES[mode]  # without colours of its own, as before


# --- fonts, corners, scales, states, the sidebar's foot, and the look given to what is not a page --------------------


FULL = """title: Northwind reports
logo: logo.svg
fonts:
  text: [sans.woff2, {file: sans-bold.woff2, weight: 700}]
  code: {file: mono.ttf, weight: 100 900, style: italic}
corners: none
footer: "Data team, *internal* [use](https://example.com) $x$"
help: {text: Ask us, link: "https://help.example.com/bi?q=1"}
light:
  borders: "#94A3B8"
  scale: ["#E0F2FE", "#0C4A6E"]
  states: {good: "#166534", warning: "#854D0E", bad: "#9F1239"}
dark: {scale: ["#082F49", "#E0F2FE"]}
"""


@pytest.fixture
def full(write, tmp_path):
    for name, start in (("sans.woff2", b"wOF2"), ("sans-bold.woff2", b"wOF2"), ("mono.ttf", b"\0\1\0\0"), ("fake.woff2", b"<svg")):
        (tmp_path / name).write_bytes(start + b"\0" * 40)
    (tmp_path / "big.woff2").write_bytes(b"wOF2" + b"\0" * theme.FONT_BYTES)
    return write


def test_the_new_keys_reach_streamlit(full):
    env = theme.variables(theme.load(full(FULL)))
    assert env["STREAMLIT_THEME_FONT"] == '"yb-text", sans-serif' and env["STREAMLIT_THEME_CODE_FONT"] == '"yb-code", monospace'
    assert "STREAMLIT_THEME_HEADING_FONT" not in env and env["STREAMLIT_THEME_BASE_RADIUS"] == "none"
    assert env["STREAMLIT_THEME_LIGHT_BORDER_COLOR"] == "#94a3b8" and "STREAMLIT_THEME_DARK_BORDER_COLOR" not in env
    assert env["STREAMLIT_THEME_LIGHT_GREEN_TEXT_COLOR"] == env["STREAMLIT_THEME_LIGHT_GREEN_COLOR"] == "#166534"
    assert env["STREAMLIT_THEME_LIGHT_ORANGE_TEXT_COLOR"] == env["STREAMLIT_THEME_LIGHT_YELLOW_TEXT_COLOR"] == "#854d0e"
    assert "STREAMLIT_THEME_DARK_GREEN_COLOR" not in env
    assert max(map(len, env.values())) < 100  # an environment variable holds 128 KiB at most: no font in one
    mine = theme.variables(theme.load(full(FULL)), {"STREAMLIT_THEME_FONT", "STREAMLIT_THEME_LIGHT_RED_TEXT_COLOR"})
    assert "STREAMLIT_THEME_FONT" not in mine and "STREAMLIT_THEME_LIGHT_RED_TEXT_COLOR" not in mine  # the operator's


def test_a_theme_without_the_new_keys_sets_nothing_more(write):
    names = {k.removeprefix("STREAMLIT_THEME_LIGHT_") for k in theme.variables(theme.load(write(BOTH))) if "_LIGHT_" in k}
    assert names == {"PRIMARY_COLOR", "BACKGROUND_COLOR", "SECONDARY_BACKGROUND_COLOR", "TEXT_COLOR", "LINK_COLOR",
                     "GREEN_TEXT_COLOR", "RED_TEXT_COLOR", "YELLOW_TEXT_COLOR", "ORANGE_TEXT_COLOR"}
    assert theme.font_css(theme.load(write(BOTH))) == ""


def test_the_fonts_travel_in_the_page(full):
    css = theme.font_css(theme.load(full(FULL)))
    assert css.count("@font-face") == 3 and css.count("url(data:font/") == css.count("url(") == 3
    assert 'font-family: "yb-text"; font-weight: 700' in css and "font-weight: 100 900; font-style: italic" in css


@pytest.mark.parametrize(("text", "why"), [
    ("fonts: {text: missing.woff2}", "no file 'missing.woff2' beside the theme"),
    ("fonts: {text: https://example.com/a.woff2}", "beside the theme"),
    ("fonts: {text: ../a.woff2}", "outside the theme's folder"),
    ("fonts: {text: logo.svg}", "is not a font file"),
    ("fonts: {text: fake.woff2}", "is no woff2 font"),
    ("fonts: {text: big.woff2}", "every reader loads it"),
    ("fonts: {text: []}", "name a font file"),
    ("fonts: {text: {file: sans.woff2, weight: '400; } body { display: none'}}", "a weight from 1 to 1000"),
    ("fonts: {text: {file: sans.woff2, style: slanted}}", "fonts.text.0.style"),
    ("corners: 4px; color", "corners"),
    ("light: {scale: ['#ffffff']}", "light.scale"),
    ("light: {states: {good: green}}", "is not a #rrggbb colour"),
    ("footer: ' '", "empty"),
    ("css: 'body { display: none }'", "css"),
    *[(f"help: {{link: '{link}'}}", "an https:// or http:// address") for link in (
        "javascript:alert(1)", "data:text/html,x", "http://", "ftp://example.com/", "intranet/help", "https://", "//example.com", "https://a@example.com/",
        "https://example.com/a b", "mailto:nobody", "https:\\\\example.com", "https://[x")],
])
def test_a_wrong_new_key_says_what_is_wrong(full, text, why):
    with pytest.raises(theme.ThemeError) as e:
        theme.load(full(text))
    assert why in str(e.value)


def test_the_new_colours_are_checked(full):
    said = theme.warnings(theme.load(full("light: {states: {good: '#86EFAC'}, scale: ['#dddddd', '#cccccc']}")))
    assert any("good #86efac" in w for w in said) and any("the scale's low end #dddddd on its high end #cccccc" in w for w in said)
    # On dark the tint is twice as strong: a red that reads on a tenth of itself does not on a fifth.
    assert any("bad #ff4d4d" in w for w in theme.warnings(theme.load(full("dark: {states: {bad: '#FF4D4D'}}"))))
    assert not [w for w in theme.warnings(theme.load(full(FULL))) if "scale" in w or "message" in w]


def test_the_scale_draws_the_maps(full, monkeypatch):
    assert theme.scale() is None and theme.scale_said() == "light: low, dark: high"
    monkeypatch.setenv(theme.VAR, str(full(FULL)))
    theme._read.cache_clear()
    monkeypatch.setattr(theme, "_reader_mode", lambda: "light")
    assert theme.scale() == ("#e0f2fe", "#0c4a6e") and theme.scale_said() == "light: low, dark: high"
    monkeypatch.setattr(theme, "_reader_mode", lambda: "dark")
    assert theme.scale() == ("#082f49", "#e0f2fe") and theme.scale_said() == "dark: low, light: high"
    theme._read.cache_clear()


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_the_look_is_whole_without_a_theme(mode):
    look = theme.look(theme.Theme(light={}, dark={}), mode)
    assert (look.logo, look.scale, look.font_css, look.footer, look.help) == (None, None, "", None, None)
    assert look.background == theme.PAGE[mode]["background"].lower() and look.series == tuple(c.lower() for c in theme.SERIES[mode])
    for text in (look.text, look.soft, look.link, *look.states.values()):  # each reads on the page and on the panels
        assert min(theme.contrast(text, look.background), theme.contrast(text, look.panels)) >= 4.5, text
    assert theme.contrast(look.on_primary, look.primary) >= 4.5


def test_the_look_of_a_theme(full):
    t = theme.load(full(FULL))
    light, dark = theme.look(t), theme.look(t, "dark")
    assert (light.mode, light.radius, light.borders, light.scale) == ("light", 0, "#94a3b8", ("#e0f2fe", "#0c4a6e"))
    assert light.states == {"good": "#166534", "warning": "#854d0e", "bad": "#9f1239"} and dark.states["good"] == "#5ce488"
    assert light.fonts["text"].startswith('"yb-text", ') and light.fonts["headings"] == light.fonts["text"]
    assert light.logo.type == "image/svg+xml" and light.logo.address.startswith("data:image/svg+xml;base64,") and light.help == ("Ask us", "https://help.example.com/bi?q=1")
    assert [(f.type, f.family, f.weight, f.style, f.data[:4]) for f in light.font_files] == [
        ("font/woff2", "yb-text", "400", "normal", b"wOF2"), ("font/woff2", "yb-text", "700", "normal", b"wOF2"),
        ("font/ttf", "yb-code", "100 900", "italic", b"\0\1\0\0")]
    assert theme.look(theme.load(full("dark:\n"))).mode == "dark"


def test_a_help_page_of_an_intranet(full):
    assert theme.load(full("help: {link: 'http://intranet/help'}")).help.link == "http://intranet/help"


def test_the_fonts_together_have_a_limit(full, tmp_path):
    for n in "abc":
        (tmp_path / f"{n}.woff2").write_bytes(b"wOF2" + b"\0" * 700_000)
    assert theme.load(full("fonts: {text: [a.woff2, b.woff2]}"))
    with pytest.raises(theme.ThemeError, match="2,100,012 bytes together"):
        theme.load(full("fonts: {text: [a.woff2, b.woff2], code: c.woff2}"))


def test_the_foot_of_the_sidebar_is_plain_text(full, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("YAMLBOARD_REPORTS", str(EXAMPLES))
    monkeypatch.setenv(theme.VAR, str(full(FULL)))
    theme._read.cache_clear()
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    theme._read.cache_clear()
    assert not at.exception
    assert at.sidebar.caption[-1].value.replace("\u2060", "") == r"Data team, \*internal\* \[use\]\(https\://example\.com\) \$x\$"
    link = at.sidebar.get("link_button")[-1].proto
    assert (link.label, link.url) == ("Ask us", "https://help.example.com/bi?q=1")
