"""Configuration and paths for the Orchestrate campaign-planning agent.

Keeps every filesystem and provider setting in one place. The pipeline never
hard-codes dataset or output paths; it receives a Config instance (DIP).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _is_checkout_code_dir(package_root: Path) -> bool:
    return (
        package_root.name.casefold() == "code"
        and (package_root.parent / "dataset").is_dir()
    )


def _default_repo_root() -> Path:
    package_root = Path(__file__).resolve().parent.parent
    return package_root.parent if _is_checkout_code_dir(package_root) else package_root


def _load_dotenv(root: Path) -> None:
    """Load local, untracked settings without overriding the process environment."""
    path = root / ".env"
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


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
    min_interval_s: float = 0.0
    max_tokens_per_minute: int = 0
    max_requests_per_minute: int = 0
    estimated_tokens_per_call: int = 2000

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
        cache = os.getenv("ORCHESTRATE_LLM_CACHE_DIR", "").strip()
        cache_dir = Path(cache).expanduser() if cache else repo_root / ".cache" / "llm"
        return cls(
            enabled=use,
            provider=provider,
            model=model,
            api_key=key,
            base_url=base_url,
            temperature=float(os.getenv("ORCHESTRATE_LLM_TEMPERATURE", "0")),
            max_retries=int(os.getenv("ORCHESTRATE_LLM_RETRIES", "2")),
            timeout_s=int(os.getenv("ORCHESTRATE_LLM_TIMEOUT", "60")),
            cache_dir=cache_dir,
            min_interval_s=float(os.getenv("ORCHESTRATE_LLM_MIN_INTERVAL", "0")),
            max_tokens_per_minute=int(os.getenv("ORCHESTRATE_LLM_TPM", "0")),
            max_requests_per_minute=int(os.getenv("ORCHESTRATE_LLM_RPM", "0")),
            estimated_tokens_per_call=int(os.getenv("ORCHESTRATE_LLM_EST_TOKENS", "2000")),
        )


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_path(name: str, default: Path, base: Path) -> Path:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    path = Path(value.strip()).expanduser()
    return path if path.is_absolute() else (base / path)


@dataclass(frozen=True)
class Config:
    repo_root: Path
    dataset_dir: Path
    output_path: Path
    evaluation_dir: Path
    llm: LLMConfig
    service_token: str = ""
    require_auth: bool = True
    max_batch: int = 500
    log_level: str = "INFO"
    json_logs: bool = True

    @classmethod
    def load(cls, repo_root: Path | None = None) -> "Config":
        root = (Path(repo_root) if repo_root else _default_repo_root()).resolve()
        _load_dotenv(root)
        package_root = Path(__file__).resolve().parent.parent
        evaluation_dir = (
            root / "code" / "evaluation"
            if _is_checkout_code_dir(package_root)
            else root / "evaluation"
        )
        return cls(
            repo_root=root,
            dataset_dir=_env_path("ORCHESTRATE_DATASET_DIR", root / "dataset", root).resolve(),
            output_path=_env_path("ORCHESTRATE_OUTPUT_PATH", root / "output.csv", root).resolve(),
            evaluation_dir=_env_path(
                "ORCHESTRATE_EVALUATION_DIR", evaluation_dir, root
            ).resolve(),
            llm=LLMConfig.from_env(root),
            service_token=os.getenv("ORCHESTRATE_SERVICE_TOKEN", "").strip(),
            require_auth=_env_bool("ORCHESTRATE_REQUIRE_AUTH", True),
            max_batch=max(1, _env_int("ORCHESTRATE_MAX_BATCH", 500)),
            log_level=os.getenv("ORCHESTRATE_LOG_LEVEL", "INFO").strip().upper() or "INFO",
            json_logs=_env_bool("ORCHESTRATE_JSON_LOGS", True),
        )
