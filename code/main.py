"""Repository-compatible entry point.

Run from the repository root:
    python code/main.py
    python code/main.py --input sample
    python code/main.py --check
"""
from __future__ import annotations

import sys
from pathlib import Path

# Allow running as a script from the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from orchestrate.interfaces.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
