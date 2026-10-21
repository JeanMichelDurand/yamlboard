"""``python -m yamlboard``, and the standalone executable's entry point (packaging/yamlboard.spec)."""

import sys

from yamlboard.cli import main

if __name__ == "__main__":
    sys.exit(main())
