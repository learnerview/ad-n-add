"""Compatibility shim. The canonical configuration lives in
``orchestrate.config`` so the package is self-contained when archived.
"""
from __future__ import annotations

from orchestrate.config import Config, LLMConfig

__all__ = ["Config", "LLMConfig"]
