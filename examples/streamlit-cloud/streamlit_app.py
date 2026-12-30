"""The board on the reports beside this file, for Streamlit Community Cloud: README.md, beside this file, has the steps.

Community Cloud runs `streamlit run` on this file, not `yamlboard run`: it does here what that command does first. Change
`REPORTS` to serve your own folder.
"""

import os
import runpy
import tempfile
from importlib.util import find_spec
from pathlib import Path

REPORTS = Path(__file__).resolve().parent / "reports"

os.environ["YAMLBOARD_REPORTS"] = str(REPORTS)
if any((REPORTS / name).exists() or (REPORTS / name).is_symlink() for name in ("access.yml", "access.yaml")):
    os.environ["YAMLBOARD_RULED"] = "1"     # the rules must not go away while the board runs, as with `yamlboard run`
os.environ.setdefault("YAMLBOARD_LOG_DIR", str(Path(tempfile.gettempdir()) / "yamlboard-logs"))

# Not an import: Streamlit runs this file again for each reader and each click, and an import runs once.
runpy.run_path(str(Path(find_spec("yamlboard").origin).with_name("app.py")), run_name="__main__")
