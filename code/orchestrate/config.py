"""Configuration and paths for the Orchestrate campaign-planning agent.

Keeps every filesystem and provider setting in one place. The pipeline never
hard-codes dataset or output paths; it receives a Config instance (DIP).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _default_repo_root() -> Path:
    # code/orchestrate/config.py -> orchestrate -> code -> repo root
    return Path(__file__).resolve().parent.parent.parent


@dataclass(frozen=True)
class LLMConfig:
    enabled: bool = False
    provider: str = "openai"
    model: str = "gpt-4o-mini"
    api_key: str = ""
    base_url: str = ""
    temperature: float = 0.0
    max_retries: int = 2
    timeout_s: int = 60
    cache_dir: Path = field(default_factory=lambda: Path(".cache/llm"))

    @classmethod
    def from_env(cls, repo_root: Path) -> "LLMConfig":
        provider = os.getenv("ORCHESTRATE_LLM_PROVIDER", "openai").strip().lower()
        model = os.getenv("ORCHESTRATE_LLM_MODEL", "gpt-4o-mini").strip()
        key = (
            os.getenv("ORCHESTRATE_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or os.getenv("GEMINI_API_KEY")
            or os.getenv("GOOGLE_API_KEY")
            or ""
        ).strip()
        base_url = os.getenv("ORCHESTRATE_LLM_BASE_URL", "").strip()
        enabled = os.getenv("ORCHESTRATE_LLM_ENABLED", "auto").strip().lower()
        if enabled == "auto":
            use = bool(key)
        else:
            use = enabled in {"1", "true", "yes", "on"}
        return cls(
            enabled=use,
            provider=provider,
            model=model,
            api_key=key,
            base_url=base_url,
            temperature=float(os.getenv("ORCHESTRATE_LLM_TEMPERATURE", "0")),
            max_retries=int(os.getenv("ORCHESTRATE_LLM_RETRIES", "2")),
            timeout_s=int(os.getenv("ORCHESTRATE_LLM_TIMEOUT", "60")),
            cache_dir=repo_root / ".cache" / "llm",
        )


@dataclass(frozen=True)
class Config:
    repo_root: Path
    dataset_dir: Path
    output_path: Path
    evaluation_dir: Path
    llm: LLMConfig

    @classmethod
    def load(cls, repo_root: Path | None = None) -> "Config":
        root = Path(repo_root) if repo_root else _default_repo_root()
        return cls(
            repo_root=root,
            dataset_dir=root / "dataset",
            output_path=root / "output.csv",
            evaluation_dir=root / "code" / "evaluation",
            llm=LLMConfig.from_env(root),
        )
