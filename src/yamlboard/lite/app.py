"""yamlboard lite: open a file or a DuckDB database in the browser, cut a log into columns, test a query, draft
and check a report YAML. The page runs on stlite; nothing leaves the browser.

Built by ``yamlboard lite DIR`` (``build.py``); not run by ``streamlit run``.
"""

from __future__ import annotations

import re
from pathlib import Path

import streamlit as st

from yamlboard import files, ui, xlsx
from yamlboard.lite import duck, gallery, report_source, share
from yamlboard.lite import state as lite_state

DUCKDB = "duckdb"
EXCEL = "xlsx"
MAX_UPLOAD_MB = 1024  # the browser holds the file, Python's copy and DuckDB's: beyond, a tab runs out of memory

st.set_page_config(page_title="yamlboard lite", page_icon="assets/yamlboard.png", layout="wide")
ui.logo("assets/yamlboard.svg")
lite_state.init()
state = st.session_state

with st.spinner("Starting DuckDB…"):
    engine_version = await duck.connect()  # noqa: F704, PLE1142 — stlite runs the script in an event loop
report_source.enable_components()


# What a workbook may weigh, measured 2026-12-23 in headless Chromium (DuckDB-WASM 1.4.3, one file, 6 columns): 17 MB
# (500,000 rows) opens in 3.2 s, 70 MB (2,000,000 rows, 550 MB unzipped) in 9.4 s, 140 MB (4,000,000 rows, 1,109 MB
# unzipped) in 17.8 s; 281 MB (8,000,000 rows) never opened in 500 s. The caps sit under the largest that opened. The
# unzipped size matters as much as the file's: a small zip can hold gigabytes of cells.
MAX_XLSX_MB = 100
MAX_XLSX_EXPANDED_MB = 1000


async def excel_row(sql: str) -> dict:
    """One of ``xlsx.open_steps``' statements, its first row."""
    frame = await duck.query(sql)
    return frame.iloc[0].to_dict() if len(frame) else {}


def is_duckdb(name: str, data: bytes) -> bool:
    return Path(name).suffix.lower() in (".duckdb", ".db", ".ddb") or data[8:12] == b"DUCK"


STAGING = "_yb_opening"  # a database being checked; an alias from a file name never starts with _


async def close_previous() -> None:
    """Detach the open database, if any, and free the open file. From here on, nothing is open until the new
    source is recorded."""
    prev, state.source = state.source, None
    await duck.execute("USE memory")
    if prev and prev["kind"] == DUCKDB:
        alias = prev["alias"]
        await duck.execute(f'DETACH DATABASE IF EXISTS "{alias}"')
    if prev and prev["kind"] == EXCEL:
        for sql in xlsx.drop_statements(prev["book"]):
            await duck.execute(sql)
    if prev:
        await duck.unregister(prev["path"])


async def sniffed(path: str) -> tuple[dict | None, bool]:
    """A CSV file's ``read_csv`` options (``files.dialect``, driven here as ``files.drive`` does, awaiting each
    statement) and whether they read it. When they do not, what was given to the sniff (``files.unpinned``);
    None: every statement sniffs it, as before."""
    steps = files.dialect(path)
    try:
        sql = next(steps)
        while True:
            try:
                row = (await duck.query(sql)).iloc[0].to_dict()
            except Exception as e:  # noqa: BLE001 — handed to the steps, which raise it back when it ends them
                sql = steps.throw(e)
            else:
                sql = steps.send(row)
    except StopIteration as done:
        csv = done.value
    except Exception:  # noqa: BLE001 — whatever stops it, the plain read decides and reports its own error
        return None, False
    try:
        await duck.query(f"DESCRIBE {files.select_sql(path, files.Format.CSV, csv)}")
    except Exception:  # noqa: BLE001 — the plain read decides
        return files.unpinned(csv), False
    return csv, True


async def open_source(name: str, data: bytes, fmt: str) -> None:
    """Make an uploaded file the source; on failure keep the previous one and record why.

    The file is checked from a staging copy first, so a file that does not open (a corrupt database, a CSV that
    is not one) leaves the previous source as it was, even one of the same name. Then it takes the previous
    source's place, at ``/data/<its name>``: SQL already written for that path still runs.
    """
    staged = None
    excel = fmt == EXCEL or (fmt == "auto" and xlsx.is_excel(name))
    try:
        sheets = xlsx.check_upload(name, data, MAX_XLSX_MB, MAX_XLSX_EXPANDED_MB) if excel else []
        staged = await duck.register(name, data, duck.STAGING_DIR)
        database = not excel and (fmt == DUCKDB or (fmt == "auto" and is_duckdb(name, data)))
        if excel:
            book = await xlsx.adrive(xlsx.open_steps(staged, sheets), excel_row)
        elif database:
            await duck.execute(f'DETACH DATABASE IF EXISTS "{STAGING}"')
            await duck.execute(f'ATTACH {files.literal(staged)} AS "{STAGING}" (READ_ONLY)')
            try:  # ATTACH alone accepts a corrupt file with a SQLite header: reading its tables opens it
                await duck.query(f"SELECT count(*) FROM information_schema.tables WHERE table_catalog = '{STAGING}'")
            finally:
                await duck.execute(f'DETACH DATABASE IF EXISTS "{STAGING}"')
        else:
            kind = files.guess_format(name) if fmt == "auto" else files.Format(fmt)
            # A CSV file's dialect, found once (as the dev app's): every statement would sniff it again.
            csv, pinned = await sniffed(staged) if kind is files.Format.CSV else (None, False)
            if kind is not files.Format.LOG and not pinned:  # read the header now: a bad file fails here
                await duck.query(f"DESCRIBE {files.select_sql(staged, kind, csv)}")
    except xlsx.XlsxError as e:
        state.open_error = str(e)
        return
    except Exception as e:  # noqa: BLE001 — a malformed file, a wrong format: shown to the user
        state.open_error = duck.error_text(e)
        return
    finally:
        if staged:
            await duck.unregister(staged)
    await close_previous()
    state.results, state.preview = {}, None
    try:
        path = await duck.register(name, data)
        if excel:
            try:
                for sql in xlsx.view_statements(path, book):
                    await duck.execute(sql)
            except Exception:
                for sql in xlsx.drop_statements(book):  # not a half-built set; a table of that name stays
                    await duck.execute(sql)
                raise
            source = {"kind": EXCEL, "name": name, "path": path, "alias": "memory", "book": book}
        elif database:
            alias = re.sub(r"\W+", "_", Path(name).stem).strip("_").lower() or "db"
            await duck.execute(f'DETACH DATABASE IF EXISTS "{alias}"')
            await duck.execute(f'ATTACH {files.literal(path)} AS "{alias}" (READ_ONLY)')
            await duck.execute(f'USE "{alias}"')
            source = {"kind": DUCKDB, "name": name, "path": path, "alias": alias}
        else:
            source = {"kind": "file", "name": name, "path": path, "format": kind, "csv": csv}
    except Exception as e:  # noqa: BLE001 — checked above: only a browser out of memory gets here
        state.open_error = duck.error_text(e)
        return
    state.source, state.open_error = source, None

async def open_example(pack: gallery.Pack) -> None:
    """Open an example pack: its data file as the source, its report on the Report page."""
    try:
        base = Path(gallery.BASE_FILE).read_text(encoding="utf-8")
        data = await gallery.fetch(gallery.url(base, pack, pack.data))
        yaml_text = (await gallery.fetch(gallery.url(base, pack, "report.yml"))).decode("utf-8")
    except Exception as e:  # noqa: BLE001 — a site served without its gallery, or offline: shown in the sidebar
        state.open_error = f"The example {pack.title!r} could not be loaded: {e}"
        return
    await open_source(pack.data, data, "auto")
    if state.open_error:
        return
    lite_state.set_yaml(yaml_text)
    state.show_report = True  # the switch waits for the navigation below: a first run has registered no page yet


# An example is asked for by the start page's button (``state.example``) or the link ``?example=<id>`` (once).
wanted = state.pop("example", None)
if wanted is None and not state.get("example_linked"):
    wanted = st.query_params.get("example")
state.example_linked = True
if wanted:
    pack = next((p for p in gallery.load() if p.id == wanted), None)
    if pack is None:
        state.open_error = f"There is no example named {wanted!r}."
    else:
        with st.spinner(f"Opening the example {pack.title}…"):
            await open_example(pack)  # noqa: F704, PLE1142

# A share link (``?share=``, see ``share``) opens its report once: the YAML, then the filters in the address, which
# the report page reads when it first draws. It runs nothing by itself: a report needs its file opened here.
token = st.query_params.get(share.PARAM)
if token is not None:
    del st.query_params[share.PARAM]
    try:
        shared_yaml, shared_query = share.decode(token)
    except share.ShareError as e:
        state.open_error = str(e)
    else:
        lite_state.set_yaml(shared_yaml)
        for key in [k for k in st.query_params if k not in shared_query]:
            del st.query_params[key]
        for key, value in shared_query.items():
            st.query_params[key] = value
        for key in [k for k in state if str(k).endswith(":link")]:
            del state[key]  # the report reads the address again
        state.shared = True
        state.show_report = True

with st.sidebar:
    st.header(":material/construction: yamlboard lite")
    uploaded = st.file_uploader(
        "File", key="source_upload", max_upload_size=MAX_UPLOAD_MB,
        help="CSV, JSON, Parquet, an Excel workbook (.xlsx, a table per sheet), a log (any other text file, `.gz` "
             "too) or a DuckDB database. It stays in this browser tab: nothing is uploaded anywhere.")
    fmt = st.selectbox("Format", ["auto", *(f.value for f in files.Format), EXCEL, DUCKDB], key="source_format",
                       format_func=lambda f: "From the extension" if f == "auto" else
                       "DuckDB database" if f == DUCKDB else "Excel workbook" if f == EXCEL else f.upper())
    if uploaded is not None and state.get("opened") != (uploaded.file_id, fmt):
        state.opened = (uploaded.file_id, fmt)
        with st.spinner(f"Opening {uploaded.name}…"):
            await open_source(uploaded.name, uploaded.getvalue(), fmt)  # noqa: F704, PLE1142
    if state.open_error:
        st.error(state.open_error, icon=":material/error:")
    src = state.source
    if src:
        kind = ("DuckDB database" if src["kind"] == DUCKDB else
                f"Excel workbook, {len(src['book'].tables)} sheets" if src["kind"] == EXCEL else src["format"].value)
        st.caption(f"Reading `{src['name']}` ({kind}){files.csv_note(src.get('csv'))}")
        for note in src["book"].notes if src["kind"] == EXCEL else []:
            st.caption(note)
    yaml_file = st.file_uploader("Report YAML", type=["yml", "yaml"], key="yaml_upload",
                                 help="Opens the file on the Report page.")
    if yaml_file is not None and state.get("yaml_id") != yaml_file.file_id:
        state.yaml_id = yaml_file.file_id
        lite_state.set_yaml(yaml_file.getvalue().decode("utf-8"))
        st.switch_page(lite_state.page("report"))
    st.caption(f"Runs in this browser: Streamlit {st.__version__} on Pyodide, DuckDB {engine_version} (WASM).")

src = state.source
first = (st.Page("lite_pages/schema.py", title="Schema", icon=":material/table:", default=True)
         if src and src["kind"] in (DUCKDB, EXCEL) else
         st.Page("lite_pages/file.py", title="File", icon=":material/description:", default=True))
navigation = st.navigation([
    first,
    st.Page("lite_pages/query.py", title="Query", icon=":material/terminal:"),
    st.Page("lite_pages/report.py", title="Report", icon=":material/edit_document:"),
], position="top")
if state.pop("show_report", None):
    st.switch_page(lite_state.page("report"))
navigation.run()
