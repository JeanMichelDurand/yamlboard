"""Add what yamlboard carries inside itself, the chart library of its HTML exports, to a CycloneDX list of components:
``python packaging/bundled.py FILE``. The generator lists Python packages only."""

import json
import sys
from pathlib import Path

LIBRARY = Path(__file__).resolve().parent.parent / "src" / "yamlboard" / "vega" / "library.json"


def components() -> list[dict]:
    return [{"type": "library", "bom-ref": f"pkg:npm/{c['name']}@{c['version']}", "name": c["name"], "version": c["version"],
             "purl": f"pkg:npm/{c['name']}@{c['version']}", "licenses": [{"license": {"id": c["licence"]}}],
             "description": f"in yamlboard/vega/{c['file']}", "hashes": [{"alg": "SHA-256", "content": c["sha256"]}]}
            for c in json.loads(LIBRARY.read_text(encoding="utf-8"))]


def add(path: Path) -> None:
    listed = json.loads(path.read_text(encoding="utf-8"))
    ours = components()
    refs = {c["bom-ref"] for c in ours}
    listed["components"] = [c for c in listed.get("components", []) if c.get("bom-ref") not in refs] + ours
    path.write_text(json.dumps(listed, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    for name in sys.argv[1:]:
        add(Path(name))
