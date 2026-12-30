# PyInstaller spec of the standalone executable: `pyinstaller packaging/yamlboard.spec` from the repository root,
# in an environment with yamlboard[postgres,oracle,mariadb,ssh,auth,plotly] and pyinstaller installed. One file, dist/yamlboard[.exe].
#
# yamlboard reads its own source files at run time (Streamlit runs app.py, dev.py and the page scripts from disk,
# fetch sends pull_script.py to the VM, lite copies the package), so the package tree goes in as data, next to
# the compiled modules. Streamlit, Altair and the SQLAlchemy dialects load files and entry points PyInstaller's
# import analysis does not see: collected whole.
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
PACKAGE = ROOT / "src" / "yamlboard"

datas = [(str(p), str(Path("yamlboard") / p.parent.relative_to(PACKAGE)))
         for p in PACKAGE.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
binaries = []
# lite/app.py is Pyodide code (top-level await), run in the browser only: data, not a module.
hiddenimports = collect_submodules("yamlboard", filter=lambda name: name != "yamlboard.lite.app")
# Snowflake stays out: its connector would roughly double the file; `pip install yamlboard[snowflake]` has it.
for name in ("streamlit", "altair", "duckdb_engine", "psycopg", "oracledb", "pymysql", "paramiko", "authlib", "httpx", "plotly", "tzdata"):
    d, b, h = collect_all(name)
    datas += d
    binaries += b
    hiddenimports += h
datas += copy_metadata("yamlboard")

a = Analysis(
    [str(PACKAGE / "__main__.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    binaries=binaries,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="yamlboard",
    console=True,
    upx=False,
)
