"""Entry point: build evidence-grounded plans for marketing requests.

Usage:
    python code/main.py                 # scored run -> output.csv (+ reports)
    python code/main.py --input sample  # 37 worked samples -> sample_generated.csv
    python code/main.py --limit 5       # smoke test on first N scored cases
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# Allow running as a script from the repository root.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from orchestrate.config import Config  # noqa: E402
from orchestrate.domain import Plan  # noqa: E402
from orchestrate.evaluator import Evaluator  # noqa: E402
from orchestrate.io_utils import read_requests, write_output  # noqa: E402
from orchestrate.llm import LLMClient  # noqa: E402
from orchestrate.pipeline import AgentPipeline  # noqa: E402
from orchestrate.repositories import DataStore  # noqa: E402
from orchestrate.usage import TokenTracker  # noqa: E402


def _fallback(request, error: Exception) -> Plan:
    return Plan(
        case_id=request.case_id,
        allocations=[],
        unallocated_budget_usd=request.budget_usd,
        decision_metrics=[],
        creative_recommendations=[],
        comparisons=[],
        evidence_refs=[{"source_id": request.case_id, "detail": f"Budget ${request.budget_usd:g}; cutoff {request.as_of}."}],
        rationale=f"No plan could be produced from the available evidence ({type(error).__name__}).",
        trace={"error": str(error)},
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Orchestrate campaign-planning agent")
    parser.add_argument("--input", choices=["scored", "sample"], default="scored")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out", default="")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--no-evaluate", action="store_true")
    args = parser.parse_args(argv)

    cfg = Config.load()
    store = DataStore(cfg)
    tracker = TokenTracker()
    llm = None
    if not args.no_llm:
        llm = LLMClient(cfg.llm, tracker)
    pipeline = AgentPipeline(store, llm)

    if args.input == "sample":
        requests = read_requests(cfg.dataset_dir / "sample_marketing_requests.csv")
        default_out = cfg.repo_root / "sample_generated.csv"
    else:
        requests = store.requests
        default_out = cfg.output_path
    if args.limit:
        requests = requests[: args.limit]
    out_path = Path(args.out) if args.out else default_out

    started = time.time()
    plans: list[Plan] = []
    errors = 0
    for i, request in enumerate(requests, 1):
        try:
            plans.append(pipeline.run(request))
        except Exception as exc:  # never abort the batch
            errors += 1
            plans.append(_fallback(request, exc))
        if i % 50 == 0 or i == len(requests):
            print(f"  planned {i}/{len(requests)} cases")

    count = write_output(plans, out_path)
    elapsed = time.time() - started
    print(f"Wrote {count} plans to {out_path} in {elapsed:.1f}s (errors={errors})")

    if args.input == "scored" and not args.no_evaluate and not args.limit:
        evaluator = Evaluator(store)
        verdicts = evaluator.evaluate({p.case_id: p for p in plans})
        report_path = cfg.evaluation_dir / "evaluation.md"
        evaluator.write_report(verdicts, report_path)
        passed = sum(v.overall == "pass" for v in verdicts)
        print(f"Evaluator: {passed}/{len(verdicts)} pass -> {report_path}")

    if args.input == "scored" and not args.limit:
        usage_path = cfg.evaluation_dir / "usage_report.md"
        note = (
            "This run used the deterministic evidence/metric/allocation engine. "
            "Hosted LLM/vision calls run only when a provider key is configured."
        )
        tracker.write_report(usage_path, len(requests), note)
        print(f"Usage report -> {usage_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
