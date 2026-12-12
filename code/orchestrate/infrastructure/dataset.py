"""Dataset integrity and readiness checks.

The service refuses to start against an incomplete release pack. The content
fingerprint is returned by ``/readyz`` so orchestration systems can prove which
dataset version produced a plan.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

REQUIRED_FILES = (
    "marketing_requests.csv",
    "sample_marketing_requests.csv",
    "sample_output.csv",
    "case_scopes.sqlite",
    "ad_limits.sqlite",
    "ads.sqlite",
    "delivery_report.sqlite",
    "outcome_reports.sqlite",
    "secondary_reports.sqlite",
    "ab_tests.sqlite",
    "video_segment_metrics.sqlite",
)

REQUIRED_DIRS = ("campaign_briefs", "media")


def missing_assets(dataset_dir: Path) -> list[str]:
    missing = [name for name in REQUIRED_FILES if not (dataset_dir / name).is_file()]
    missing.extend(name for name in REQUIRED_DIRS if not (dataset_dir / name).is_dir())
    return missing


def fingerprint(dataset_dir: Path) -> str:
    """SHA-256 over relative paths and file bytes, order-independent."""
    digest = hashlib.sha256()
    paths = sorted(p for p in dataset_dir.rglob("*") if p.is_file())
    for path in paths:
        rel = path.relative_to(dataset_dir).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def readiness(dataset_dir: Path) -> dict:
    missing = missing_assets(dataset_dir)
    return {
        "ready": not missing,
        "missing": missing,
        "dataset_dir": str(dataset_dir),
        "fingerprint": fingerprint(dataset_dir) if not missing else "",
    }
