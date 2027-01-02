"""Write yamlboard lite as a static site: an ``index.html`` that mounts the app on stlite, and the Python files it
fetches. Any static host serves it (GitHub Pages, ``python -m http.server``); it cannot open from ``file://``, where
a browser refuses the fetches.

The page loads stlite, Pyodide and DuckDB-WASM from jsDelivr on first open, pinned below.
"""

from __future__ import annotations

import json
import shutil
import xml.etree.ElementTree as ET
from html import escape
from pathlib import Path

from yamlboard import chart_engine
from yamlboard.lite import gallery

STLITE = "1.9.2"  # Streamlit 1.62 on Pyodide 0.29 (Python 3.13)
REQUIREMENTS = ["pydantic", "pyyaml", "sqlalchemy", "altair", "pytz", "openpyxl"]  # pandas comes with stlite's Streamlit
PACKAGE = Path(__file__).resolve().parent.parent
# The board, the dev app and the CLI run on a server: they stay out of the page.
SERVER_ONLY = {"__main__.py", "access.py", "answers.py", "app.py", "audit.py", "board.py", "cli.py", "uploads.py", "dev.py", "dev_state.py",
               "export_cmd.py", "compare.py", "compare_cmd.py", "html_dashboard.py", "html_file.py", "html_report.py", "init_cmd.py", "import_cmd.py", "assistant.py", "mcp_server.py",
               "reference.py", "embed_token.py", "embedding.py", "serve.py", "channels.py",  # reference.py: the docs' page
               "alerts.py", "drafts.py", "kept_dashboards.py", "sources.py", "editing.py", "report_editor.py", "data_tests.py", "report_state.py",
               "store_cmd.py", "store_pg.py", "store_schema.py", "mailings.py", "mailings_pg.py", "mailing_form.py",
               "dashboard_figures.py", "dashboard_mail.py", "send_cmd.py", "reader_alerts.py", "reader_alerts_pg.py",
               "reader_alerts_form.py", "reader_alerts_run.py", "theme_check.py", "history.py", "history_dialog.py", "forge.py",
               "propose.py", "propose_dialog.py", "changes.py", "comment.py", "unsaved.py", "connections.py",
               "datasource_form.py", "bundle.py", "places.py", "deployed.py", "deploy.py", "versions.py", "version_query.py", "results.py", "hints.py", "prepare.py", "listening.py", "first_screen.py", "compressed.py"}


def streamlit_config() -> dict[str, str]:
    """The board's colours (``names.OWN_THEME``, as ``theme.primaryColor``…), and no Deploy button."""
    from yamlboard.names import OWN_THEME

    def option(env: str) -> str:
        head, *rest = env.removeprefix("STREAMLIT_THEME_").lower().split("_")
        return "theme." + head + "".join(w.capitalize() for w in rest)

    return {option(k): v for k, v in OWN_THEME.items()} | {"client.toolbarMode": "viewer"}


INDEX = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, shrink-to-fit=no">
  <title>{title}</title>
  <meta name="description" content="{description}">
  <meta property="og:type" content="website">
  <meta property="og:title" content="{title}">
  <meta property="og:description" content="{description}">
  <meta property="og:image" content="{image}">
  <meta name="twitter:card" content="summary_large_image">{located}
  <link rel="icon" href="app/assets/yamlboard.png">
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@stlite/browser@{stlite}/build/stlite.css">
  <script type="application/ld+json">{ld}</script>
</head>
<body>
  <!-- What the page says to a crawler or a link preview that does not run JavaScript: stlite replaces it as it
       starts, before its own loading screen. -->
  <div id="root">
    <main style="font-family: system-ui, sans-serif; max-width: 42rem; margin: 4rem auto; padding: 0 1rem;
                 color: #1f2937; line-height: 1.5">
      <h1>yamlboard lite</h1>
      <p>This page runs Python, Streamlit and DuckDB in your browser tab: it needs JavaScript and a recent browser.
        The first visit downloads them, then they are cached.</p>
      <p>{description}</p>
      <ul>
        <li>Query a CSV, Parquet or JSON file, or a DuckDB database, with SQL: DuckDB-WASM runs it here.</li>
        <li>Cut a log file into columns with a regular expression (Apache, Nginx, syslog, Python, Logback).</li>
        <li>Chart, pivot, filter and sort the result, then draft a <a href="{repo}">yamlboard</a> report: a SQL
          query in YAML that says, per column, what its readers may filter, group and aggregate.</li>
      </ul>
{examples}      <p>Open source (MIT): <a href="{repo}">source, documentation and releases on GitHub</a>,
        <a href="https://pypi.org/project/yamlboard/">pip install yamlboard</a>.</p>
    </main>
  </div>
  <script type="module">
    import {{ mount }} from "https://cdn.jsdelivr.net/npm/@stlite/browser@{stlite}/build/stlite.js";
    const files = {files};
    const url = (p) => new URL("app/" + p, location.href).href;
    mount({{
      requirements: {requirements},
      entrypoint: "streamlit_app.py",
      streamlitConfig: {config},
      files: {{
        ...Object.fromEntries(files.map((p) => [p, {{ url: url(p) }}])),
        "gallery_base.txt": {{ data: new URL("gallery/", location.href).href }},
        "page_base.txt": {{ data: location.origin + location.pathname }},
      }},
    }}, document.getElementById("root"));
  </script>
</body>
</html>
"""


REPO = "https://github.com/JeanMichelDurand/yamlboard"
TITLE = "yamlboard lite: query CSV, Parquet, JSON and log files with SQL in your browser"
DESCRIPTION = ("Open a CSV, Parquet, JSON, log or DuckDB file in your browser and query it with SQL (DuckDB-WASM): "
               "chart, pivot and filter it, then draft a yamlboard report. Free, open source, nothing to install, "
               "your file never leaves the browser.")
IMAGE = "https://raw.githubusercontent.com/JeanMichelDurand/yamlboard/main/docs/images/report.png"


def _ld(url: str | None) -> str:
    """The page as a schema.org ``WebApplication``, for search engines. ``</`` escaped: it sits in a script tag."""
    data = {"@context": "https://schema.org", "@type": "WebApplication", "name": "yamlboard lite",
            "description": DESCRIPTION, "applicationCategory": "BusinessApplication", "operatingSystem": "Any",
            "browserRequirements": "A recent Chrome, Edge, Firefox or Safari", "isAccessibleForFree": True,
            "license": "https://opensource.org/licenses/MIT", "codeRepository": REPO, "image": IMAGE,
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"}} | ({"url": url} if url else {})
    return json.dumps(data).replace("</", "<\\/")


def docs_pages(out: Path) -> list[tuple[str, str]]:
    """The documentation site's pages built into ``out/docs`` (``mkdocs build``, before this build): each page's URL and
    title, read from its sitemap and its search index. None built: none.

    One GitHub Pages artifact holds the lite app at the root and the docs under ``docs/`` (a second deployment would
    replace the first), so the root ``sitemap.xml`` and ``llms.txt`` list both.
    """
    sitemap, index = out / "docs" / "sitemap.xml", out / "docs" / "search" / "search_index.json"
    if not sitemap.is_file():
        return []
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = [loc.text.strip() for loc in ET.parse(sitemap).getroot().iterfind("sm:url/sm:loc", ns) if loc.text]
    titles: dict[str, str] = {}
    if index.is_file():
        for doc in json.loads(index.read_text(encoding="utf-8")).get("docs", []):
            if "#" not in doc.get("location", "#"):  # a page, not one of its sections
                titles[doc["location"]] = doc.get("title", "")
    base = urls[0] if urls else ""  # the docs' home: every other page sits under it
    return [(u, titles.get(u.removeprefix(base), "") or u.removeprefix(base).strip("/") or "Home") for u in urls]


def _crawl_files(out: Path, url: str) -> None:
    """``sitemap.xml`` (to submit in a search console) and ``llms.txt`` (a summary for AI assistants, llmstxt.org),
    with the documentation's pages when ``out/docs`` holds the built site (``docs_pages``).

    No ``robots.txt``: crawlers read it at the host's root only, and a project site (``user.github.io/repo/``) is not.
    """
    docs = docs_pages(out)
    locs = "".join(f"  <url><loc>{escape(u)}</loc></url>\n" for u in [url, *(u for u, _ in docs)])
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{locs}</urlset>\n", encoding="utf-8")
    guide = (f"- [Documentation]({docs[0][0]}): quickstart, concepts, how-to guides per database, reference\n"
             + "".join(f"- [{title}]({u})\n" for u, title in docs[1:])) if docs else ""
    (out / "llms.txt").write_text(
        f"# yamlboard\n\n> SQL reports declared in YAML, served as a self-service Streamlit dashboard: a query, and per "
        "column what readers may filter, group and aggregate. Python, MIT, on DuckDB, PostgreSQL, Snowflake, Databricks SQL, "
        "BigQuery, Redshift, SQL Server, Oracle, MariaDB, MySQL, ClickHouse, Trino and SQLite; Excel, CSV, Parquet, "
        "JSON and log files too.\n\n"
        f"yamlboard lite ({url}) runs its file side in the browser: open a file, query it with SQL on DuckDB-WASM, "
        "chart it, draft a report.\n\n"
        f"## Docs\n\n{guide}- [README]({REPO}#readme): what yamlboard is, install, quickstart\n"
        f"- [Instructions for an AI assistant]({REPO}/blob/main/src/yamlboard/skills/yamlboard/SKILL.md): install yamlboard, "
        "write a report or a dashboard, move one from another tool. `yamlboard assistant --for TOOL` puts them in a project\n"
        f"- [AGENTS.md]({REPO}/blob/main/AGENTS.md): how the code is laid out and the rules for changing it\n"
        f"- [Releases]({REPO}/releases): wheel, sdist and standalone executables\n"
        "- [PyPI](https://pypi.org/project/yamlboard/): `pip install yamlboard`\n", encoding="utf-8")


def sources() -> dict[str, Path]:
    """Each file of the page, by its path in the app: the entry script, its pages, the package, the icons."""
    lite = PACKAGE / "lite"
    out = {"streamlit_app.py": lite / "app.py"}
    out |= {f"lite_pages/{p.name}": p for p in sorted((lite / "lite_pages").glob("*.py"))}
    out |= {f"yamlboard/{p.name}": p for p in sorted(PACKAGE.glob("*.py")) if p.name not in SERVER_ONLY}
    out |= {f"yamlboard/lite/{p.name}": p for p in sorted(lite.glob("*.py")) if p.name not in {"app.py", "build.py"}}
    out |= {f"assets/{p.name}": p for p in sorted((PACKAGE / "assets").iterdir())}
    return out


GALLERY_FILES = ("report.yml", "README.md")  # a pack's files besides its data


def copy_gallery(source: Path, out: Path) -> list[dict[str, str]]:
    """Copy the packs listed in ``source/index.json`` (a pack: a folder with ``report.yml``, ``README.md`` and its
    data file) to ``out/gallery/<id>/``, replacing it; the packs' entries for ``gallery.json``.

    A pack that lacks a file stops the build: a link on the start page must open.
    """
    listed = json.loads((source / "index.json").read_text(encoding="utf-8"))
    fields = {f for f in gallery.Pack.__dataclass_fields__}
    target = out / "gallery"
    if target.exists():
        shutil.rmtree(target)
    for entry in listed:
        if set(entry) != fields:
            raise ValueError(f"index.json, pack {entry.get('id')!r}: keys must be exactly {sorted(fields)}")
        folder = source / entry["id"]
        for name in (*GALLERY_FILES, entry["data"]):
            if not (folder / name).is_file():
                raise FileNotFoundError(f"gallery pack {entry['id']!r} has no {name} (looked in {folder})")
            (target / entry["id"]).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / name, target / entry["id"] / name)
    return listed


def _examples(packs: list[dict[str, str]]) -> str:
    """The gallery as the page says it to a crawler (a link opens the pack, ``?example=<id>``)."""
    if not packs:
        return ""
    items = "".join(f'        <li><a href="?example={escape(p["id"])}">{escape(p["title"])}</a>: '
                    f'{escape(p["blurb"])}</li>\n' for p in packs)
    return f"      <p>Examples, ready to open:</p>\n      <ul>\n{items}      </ul>\n"


def build(out_dir: str | Path, url: str | None = None, gallery_dir: str | Path | None = None,
          charts: str = chart_engine.VEGA) -> Path:
    """Write the site into ``out_dir`` (its ``app/`` is replaced); the path of its ``index.html``.

    ``gallery_dir``: the example packs (``examples/gallery``), copied to ``gallery/`` and offered on the start page;
    none: no gallery.

    ``charts``: the engine that draws the page's charts (``chart_engine``); Plotly is loaded only when chosen.

    ``url``: where the site is published (``https://host/path/``). With it, the page names itself canonical, and
    ``sitemap.xml`` and ``llms.txt`` are written for search engines and AI assistants.
    """
    if url and not url.endswith("/"):
        url += "/"
    out = Path(out_dir)
    app = out / "app"
    if app.exists():
        shutil.rmtree(app)
    files = sources()
    for rel, src in files.items():
        (app / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, app / rel)
    packs = copy_gallery(Path(gallery_dir), out) if gallery_dir else []
    if packs:
        (app / gallery.MANIFEST).write_text(json.dumps(packs), encoding="utf-8")
        files[gallery.MANIFEST] = app / gallery.MANIFEST
    requirements = REQUIREMENTS
    if charts != chart_engine.VEGA:
        marker = f"yamlboard/{chart_engine.MARKER}"
        (app / marker).write_text(charts, encoding="utf-8")
        files[marker] = app / marker
        requirements = [*REQUIREMENTS, charts]
    (out / ".nojekyll").touch()  # GitHub Pages: serve the files as they are
    index = out / "index.html"
    located = (f'\n  <link rel="canonical" href="{escape(url)}">\n  <meta property="og:url" content="{escape(url)}">'
               if url else "")
    index.write_text(INDEX.format(stlite=STLITE, files=json.dumps(sorted(files)), config=json.dumps(streamlit_config()),
                                  requirements=json.dumps(requirements), title=escape(TITLE),
                                  description=escape(DESCRIPTION), image=IMAGE, repo=REPO, located=located,
                                  ld=_ld(url), examples=_examples(packs)), encoding="utf-8")
    if url:
        _crawl_files(out, url)
    return index
