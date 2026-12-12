"""WSGI/ASGI-compatible module for ``uvicorn server:app``."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from orchestrate.interfaces.api import create_app  # noqa: E402

app = create_app()
