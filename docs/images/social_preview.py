"""Build docs/images/social-preview.png, the repository's social preview card (1280x640).

Upload the result under the repository's Settings, General, Social preview. Run from the repository root:

    uv run python docs/images/social_preview.py                  # the databases 1.2 ships
    uv run python docs/images/social_preview.py --all-databases  # once 1.3 is released

Needs only Pillow and Streamlit, both installed with yamlboard: the font is the Source Sans that Streamlit bundles,
the one the app shows. The picture on the right is a crop of docs/images/report.png (example data only).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import streamlit
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "images" / "social-preview.png"
SCREENSHOT = ROOT / "docs" / "images" / "report.png"
LOGO = ROOT / "src" / "yamlboard" / "assets" / "yamlboard.png"  # 64x64, the app icon

SIZE = (1280, 640)
SAFE = (40, 40, 1240, 600)  # some sites crop the edges: everything stays inside the central 1200x560
BACKGROUND = "#EEF3F8"  # the app's light blue-grey
BLUE = "#174D98"  # the app's blue
GREY = "#4A5A70"

DATABASES_1_2 = ["DuckDB", "PostgreSQL"]
DATABASES_1_3 = DATABASES_1_2 + ["Snowflake", "Oracle", "MariaDB", "SQLite"]

# The report page's filter lines and chart card in report.png (1440x900): from the "View / Chart / Group rows by"
# labels to the bottom of the chart card, read off the image.
CROP = (372, 236, 1368, 892)
PICTURE_LEFT, PICTURE_WIDTH = 660, 580
RADIUS = 8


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
    """The screenshot crop, PICTURE_WIDTH wide, with rounded corners and a 1 px border in BLUE at 30 % opacity."""
    shot = Image.open(SCREENSHOT).convert("RGB").crop(CROP)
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
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    image = build(DATABASES_1_3 if args.all_databases else DATABASES_1_2)
    image.save(args.out, optimize=True)
    print(f"{args.out}: {image.size[0]}x{image.size[1]}, {args.out.stat().st_size / 1024:.0f} KiB")


if __name__ == "__main__":
    main()
