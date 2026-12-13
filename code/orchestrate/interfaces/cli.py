"""Command-line interface.

The CLI is a thin transport adapter. All planning, validation, evaluation, and
report decisions live in the application/core layers.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from .. import quality
from ..config import Config
from ..infrastructure.container import build_container
from ..infrastructure.logging import configure_logging, get_logger
from ..io_utils import read_requests, write_agent_traces, write_output

logger = get_logger(__name__)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Orchestrate campaign-planning agent")
    parser.add_argument("--input", choices=["scored", "sample"], default="scored")
    parser.add_argument("--limit", type=int, default=0, help="plan only the first N requests")
    parser.add_argument("--out", default="", help="output CSV path")
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="force the local evidence fallback",
    )
    parser.add_argument("--no-evaluate", action="store_true", help="skip the scored evaluator report")
    parser.add_argument("--quality", action="store_true", help="write sample-gold and full-run quality metrics")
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
        requests = container.service.scored_requests()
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

    if args.input == "scored" and not args.limit:
        trace_path = cfg.evaluation_dir / "agent_traces.jsonl"
        trace_count = write_agent_traces(result.plans, trace_path)
        print(f"Agent traces: {trace_count} -> {trace_path}")

    evaluator_passed = None
    evaluator_total = None
    if args.input == "scored" and not args.no_evaluate and not args.limit and not result.failures:
        verdicts = container.service.evaluate(result.plans)
        report_path = cfg.evaluation_dir / "evaluation.md"
        container.evaluator.write_report(verdicts, report_path)
        evaluator_passed = sum(v.overall == "pass" for v in verdicts)
        evaluator_total = len(verdicts)
        print(f"Evaluator: {evaluator_passed}/{evaluator_total} pass -> {report_path}")

    if args.input == "scored" and not args.limit:
        usage_path = cfg.evaluation_dir / "usage_report.md"
        agentic_cases = sum(
            plan.trace.get("agentic_decision", {}).get("mode") == "agentic"
            for plan in result.plans
        )
        fallback_cases = sum(
            plan.trace.get("agentic_decision", {}).get("mode") == "local_evidence_fallback"
            for plan in result.plans
        )
        note = (
            f"Planner modes in this run: {agentic_cases} agentic decisions and "
            f"{fallback_cases} local evidence fallbacks. Hosted calls, if any, are "
            "listed below; use the per-case trace to review tool choices and fallback reasons."
        )
        container.tracker.write_report(usage_path, len(requests), note)
        print(f"Usage report -> {usage_path}")

    if args.quality:
        sample_requests = read_requests(cfg.dataset_dir / "sample_marketing_requests.csv")
        sample_result = container.service.plan_batch(sample_requests, fallback=False)
        sample_plans = {plan.case_id: plan for plan in sample_result.plans}
        universe = {
            request.case_id: {
                (candidate.ad_id, candidate.scope_id)
                for candidate in container.pipeline.evidence_builder.build(
                    request,
                    container.pipeline.intent_parser.parse(request),
                ).candidates
            }
            for request in sample_requests
        }
        quality_report = quality.compare_to_gold(
            sample_plans,
            quality.read_gold(cfg.dataset_dir / "sample_output.csv"),
            candidate_universe=universe,
        )
        quality_report.full_run = quality.summarize_plans(result.plans, requests)
        quality_report.evaluator_passed = evaluator_passed
        quality_report.evaluator_total = evaluator_total
        quality_path = cfg.evaluation_dir / "quality_metrics.md"
        quality.write_report(quality_report, quality_path, run_summary=quality_report.full_run)
        print(f"Quality metrics -> {quality_path}")
    return 0
