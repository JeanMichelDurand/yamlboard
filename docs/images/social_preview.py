"""Build docs/images/social-preview.png, the repository's social preview card (1280x640).

Upload the result under the repository's Settings, General, Social preview. Run from the repository root:

    uv run python docs/images/social_preview.py                  # the databases 1.2 ships
    uv run python docs/images/social_preview.py --all-databases  # once 1.3 is released

That needs only Pillow and Streamlit, both installed with yamlboard: the font is the Source Sans that Streamlit
bundles, the one the app shows. The picture on the right is docs/images/social-preview-board.png, committed. To
take it again (after a UI change), with Playwright's Chromium:

    uvx playwright install chromium
    uv run --with playwright python docs/images/social_preview.py --shoot

--shoot starts `yamlboard run examples/reports` (example data only), opens the Sales report at a narrow width and
twice the pixel density, and stacks two crops of it: the "Group rows by / Split columns by" line and the chart.
No text may come out under 14 px in the card: the page's smallest text (the chart's 12 px axis labels, measured
in the page) fixes how wide a crop can be, and --shoot refuses a picture that breaks the rule.
"""

from __future__ import annotations

import argparse
import io
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import streamlit
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "images" / "social-preview.png"
BOARD = ROOT / "docs" / "images" / "social-preview-board.png"  # written by --shoot
LOGO = ROOT / "src" / "yamlboard" / "assets" / "yamlboard.png"  # 64x64, the app icon

SIZE = (1280, 640)
SAFE = (40, 40, 1240, 600)  # some sites crop the edges: everything stays inside the central 1200x560
BACKGROUND = "#EEF3F8"  # the app's light blue-grey
BLUE = "#174D98"  # the app's blue
GREY = "#4A5A70"

DATABASES_1_2 = ["DuckDB", "PostgreSQL"]
DATABASES_1_3 = DATABASES_1_2 + ["Snowflake", "Oracle", "MariaDB", "SQLite"]

PICTURE_LEFT, PICTURE_WIDTH = 660, 580
RADIUS = 8

MIN_TEXT = 14  # px in the card, for any text of the screenshot
DENSITY = 2  # device pixels per CSS pixel in the screenshot: downscaled to the card, text stays sharp
VIEWPORT = (536, 1100)  # CSS px. Measured 2026-12-23: a 472x350 chart, scale 1.20, 12 px text at 14.4 px
PAD, GAP = 6, 8  # CSS px around each crop, and between the two


def font(size: int, weight: str) -> ImageFont.FreeTypeFont:
    media = Path(streamlit.__file__).parent / "static" / "static" / "media"
    path = next(media.glob("SourceSansVF-Upright*.woff2"))
    f = ImageFont.truetype(str(path), size)
    f.set_variation_by_name(weight)
    return f


def wrap(words: list[str], f: ImageFont.FreeTypeFont, width: int, sep: str = " · ") -> list[str]:
    """Cut a list joined by ``sep`` into lines no wider than ``width``, breaking only between items."""
    lines: list[str] = []
    for word in words:
        if lines and f.getlength(lines[-1] + sep + word) <= width:
            lines[-1] += sep + word
        else:
            lines.append(word)
    return lines


def picture() -> Image.Image:
    """The board screenshot, PICTURE_WIDTH wide, with rounded corners and a 1 px border in BLUE at 30 % opacity."""
    shot = Image.open(BOARD).convert("RGB")
    height = round(shot.height * PICTURE_WIDTH / shot.width)
    shot = shot.resize((PICTURE_WIDTH, height), Image.Resampling.LANCZOS)
    mask = Image.new("L", shot.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, shot.width - 1, shot.height - 1), RADIUS, fill=255)
    card = Image.new("RGBA", shot.size, (0, 0, 0, 0))
    card.paste(shot, (0, 0), mask)
    border = Image.new("RGBA", shot.size, (0, 0, 0, 0))
    r, g, b = Image.new("RGB", (1, 1), BLUE).getpixel((0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        (0, 0, shot.width - 1, shot.height - 1), RADIUS, outline=(r, g, b, round(255 * 0.3)), width=1
    )
    return Image.alpha_composite(card, border)


# In the page: the CSS boxes of the filter line and the chart, and the smallest font size of the text inside them.
MEASURE = """() => {
  const union = rs => ({left: Math.min(...rs.map(r => r.left)), top: Math.min(...rs.map(r => r.top)),
                        right: Math.max(...rs.map(r => r.right)), bottom: Math.max(...rs.map(r => r.bottom))});
  const selects = [...document.querySelectorAll('[data-testid="stSelectbox"]')]
    .filter(e => /^(Group rows by|Split columns by)/.test(e.innerText.trim()));
  const chart = document.querySelector('.vega-embed');
  if (selects.length !== 2 || !chart) return null;
  const boxes = [union(selects.map(e => e.getBoundingClientRect())), union([chart.getBoundingClientRect()])];
  const inside = r => boxes.some(b => r.left < b.right && r.right > b.left && r.top < b.bottom && r.bottom > b.top);
  let smallest = Infinity;
  for (const el of document.querySelectorAll('body *')) {
    const text = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    const r = el.getBoundingClientRect();
    if (text && r.width && inside(r)) smallest = Math.min(smallest, parseFloat(getComputedStyle(el).fontSize));
  }
  return {boxes, smallest};
}"""


def shoot() -> None:
    """Take the board picture again: see the module's docstring."""
    from playwright.sync_api import sync_playwright

    with socket.socket() as s:
        s.bind(("localhost", 0))
        port = s.getsockname()[1]
    logs = tempfile.mkdtemp(prefix="yamlboard-preview-")
    cmd = [sys.executable, "-m", "yamlboard", "run", str(ROOT / "examples" / "reports"), "--log-dir", logs,
           "--server.headless", "true", "--server.port", str(port)]
    server = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        url = f"http://localhost:{port}"
        for _ in range(60):
            try:
                urllib.request.urlopen(f"{url}/_stcore/health", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport=dict(zip(("width", "height"), VIEWPORT, strict=True)),
                                    device_scale_factor=DENSITY)
            page.goto(f"{url}/?report=Sales")
            page.wait_for_selector(".vega-embed svg", timeout=60_000)
            time.sleep(3)  # the chart's transition and the fonts
            measured = page.evaluate(MEASURE)
            png = page.screenshot(full_page=True)
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=30)
    if measured is None:
        raise SystemExit("social_preview: the Sales report's filter line or chart was not found")
    # Each crop from its own left edge (the chart's would otherwise take in its card's border), at one scale.
    boxes = measured["boxes"]
    width = max(b["right"] - b["left"] for b in boxes) + 2 * PAD
    scale = PICTURE_WIDTH / width
    smallest = measured["smallest"] * scale
    if smallest < MIN_TEXT:
        raise SystemExit(f"social_preview: text would be {smallest:.1f} px in the card (under {MIN_TEXT}): "
                         f"the crops are {width:.0f} CSS px wide, narrow VIEWPORT")

    page_image = Image.open(io.BytesIO(png)).convert("RGB")
    pieces = [page_image.crop(tuple(round(v * DENSITY) for v in (b["left"] - PAD, b["top"] - PAD,
                                                                 b["left"] - PAD + width, b["bottom"] + PAD)))
              for b in boxes]
    board = Image.new("RGB", (pieces[0].width, sum(p.height for p in pieces) + GAP * DENSITY), "white")
    board.paste(pieces[0], (0, 0))
    board.paste(pieces[1], (0, pieces[0].height + GAP * DENSITY))
    height = board.height * PICTURE_WIDTH / board.width
    if height > SAFE[3] - SAFE[1]:
        sizes = ", ".join(f"{b['right'] - b['left']:.0f}x{b['bottom'] - b['top']:.0f}" for b in boxes)
        raise SystemExit(f"social_preview: the picture would be {height:.0f} px tall, over the safe area "
                         f"(crops of {sizes} CSS px, scale {scale:.2f})")
    board.save(BOARD, optimize=True)
    print(f"{BOARD}: smallest text {measured['smallest']:g} CSS px -> {smallest:.1f} px in the card, "
          f"picture {PICTURE_WIDTH}x{height:.0f}")


def build(databases: list[str]) -> Image.Image:
    image = Image.new("RGBA", SIZE, BACKGROUND)
    draw = ImageDraw.Draw(image)
    left, top, _, bottom = SAFE
    text_width = 620 - left

    title, tagline, small, footer = font(88, "Bold"), font(40, "Regular"), font(28, "Regular"), font(22, "Regular")
    db_lines = wrap(databases, small, text_width)

    # The left block: lines placed by their baselines, the whole centred vertically above the footer.
    ascent = -draw.textbbox((0, 0), "yamlboard", font=title, anchor="ls")[1]  # cap height of the wordmark
    gaps = [62, 44] + [36] * (len(db_lines) - 1)  # baseline to baseline, after the wordmark
    y = top + (bottom - 60 - top - ascent - sum(gaps)) // 2 + ascent

    image.alpha_composite(Image.open(LOGO).convert("RGBA"), (left, y - (ascent + 64) // 2))
    draw.text((left + 64 + 20, y), "yamlboard", font=title, fill=BLUE, anchor="ls")
    y += gaps[0]
    draw.text((left, y), "SQL reports declared in YAML", font=tagline, fill=BLUE, anchor="ls")
    for gap, line in zip(gaps[1:], db_lines, strict=True):
        y += gap
        draw.text((left, y), line, font=small, fill=GREY, anchor="ls")
    draw.text((left, bottom - 8), "MIT · pip install yamlboard", font=footer, fill=BLUE, anchor="ls")

    card = picture()
    image.alpha_composite(card, (PICTURE_LEFT, top + (bottom - top - card.height) // 2))
    return image.convert("RGB")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--all-databases", action="store_true", help="list the 1.3 databases too (after 1.3.0 ships)")
    parser.add_argument("--shoot", action="store_true", help="take the board picture again (needs Playwright)")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    if args.shoot:
        shoot()
    image = build(DATABASES_1_3 if args.all_databases else DATABASES_1_2)
    image.save(args.out, optimize=True)
    print(f"{args.out}: {image.size[0]}x{image.size[1]}, {args.out.stat().st_size / 1024:.0f} KiB")


if __name__ == "__main__":
    main()
