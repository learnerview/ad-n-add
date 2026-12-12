"""Command-line interface.

The CLI is a thin transport adapter. All planning, validation, evaluation, and
report decisions live in the application/core layers.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from ..config import Config
from ..infrastructure.container import build_container
from ..infrastructure.logging import configure_logging, get_logger
from ..io_utils import read_requests, write_output

logger = get_logger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Orchestrate campaign-planning agent")
    parser.add_argument("--input", choices=["scored", "sample"], default="scored")
    parser.add_argument("--limit", type=int, default=0, help="plan only the first N requests")
    parser.add_argument("--out", default="", help="output CSV path")
    parser.add_argument("--no-llm", action="store_true", help="force the deterministic path")
    parser.add_argument("--no-evaluate", action="store_true", help="skip the scored evaluator report")
    parser.add_argument("--fail-fast", action="store_true", help="abort on the first failed case")
    parser.add_argument("--check", action="store_true", help="check dataset readiness and exit")
    parser.add_argument("--log-level", default="", help="DEBUG, INFO, WARNING, ERROR")
    parser.add_argument("--logs", choices=["json", "text"], default="", help="log format")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    cfg = Config.load()
    level = (args.log_level or cfg.log_level).upper()
    json_logs = cfg.json_logs if not args.logs else args.logs == "json"
    configure_logging(level, json_logs)

    container = build_container(cfg, enable_llm=not args.no_llm)
    if args.check:
        print(f"ready={container.readiness['ready']}")
        print(f"dataset={container.readiness['dataset_dir']}")
        print(f"fingerprint={container.readiness['fingerprint']}")
        print(f"counts={container.counts()}")
        return 0

    if args.input == "sample":
        requests = read_requests(cfg.dataset_dir / "sample_marketing_requests.csv")
        default_out = cfg.repo_root / "sample_generated.csv"
    else:
        requests = container.store.requests
        default_out = cfg.output_path
    if args.limit:
        requests = requests[: args.limit]
    out_path = Path(args.out) if args.out else default_out

    result = container.service.plan_batch(
        requests,
        fail_fast=args.fail_fast,
        fallback=True,
    )
    count = write_output(result.plans, out_path)
    print(
        f"Wrote {count} plans to {out_path} in {result.elapsed_s:.1f}s "
        f"(errors={result.failed})"
    )
    if result.failures:
        for failure in result.failures[:10]:
            logger.warning(
                "fallback plan emitted",
                extra={"case_id": failure.case_id, "error_type": failure.error_type},
            )

    if args.input == "scored" and not args.no_evaluate and not args.limit and not result.failures:
        verdicts = container.service.evaluate(result.plans)
        report_path = cfg.evaluation_dir / "evaluation.md"
        container.evaluator.write_report(verdicts, report_path)
        passed = sum(v.overall == "pass" for v in verdicts)
        print(f"Evaluator: {passed}/{len(verdicts)} pass -> {report_path}")

    if args.input == "scored" and not args.limit:
        usage_path = cfg.evaluation_dir / "usage_report.md"
        note = (
            "This run used the deterministic evidence/metric/allocation engine. "
            "Hosted LLM/vision calls run only when a provider key is configured."
        )
        container.tracker.write_report(usage_path, len(requests), note)
        print(f"Usage report -> {usage_path}")
    return 0
