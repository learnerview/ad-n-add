"""CSV input and output adapters.

Keeps the exact output contract in one place and guarantees compact, single-line
JSON with LF line endings.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable

from .domain import Objective, Plan, Request

COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def read_requests(path: Path) -> list[Request]:
    out: list[Request] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            out.append(Request(
                case_id=row["case_id"].strip(),
                campaign_id=row["campaign_id"].strip(),
                question=row["question"].strip(),
                as_of=row["as_of"].strip(),
                decision_deadline=row["decision_deadline"].strip(),
                budget_usd=float(row["budget_usd"]),
                objective=Objective.parse(row["objective"]),
                success_event=row["success_event"].strip(),
                outcome_value_usd=_num(row["outcome_value_usd"]),
                incentive_cost_usd=_num(row["incentive_cost_usd"]),
                secondary_metric=row["secondary_metric"].strip(),
                secondary_operator=row["secondary_operator"].strip(),
                secondary_limit_pct=float(row["secondary_limit_pct"]),
            ))
    return out


def write_output(plans: Iterable[Plan], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(COLUMNS)
        for plan in plans:
            writer.writerow(_row(plan))
            count += 1
    return count


def _row(plan: Plan) -> list:
    allocations = [
        {
            "ad_variant_id": a.ad_variant_id,
            "scope": {"scope_id": a.scope_id},
            "allocation_usd": _amount(a.allocation_usd),
        }
        for a in plan.allocations
    ]
    return [
        plan.case_id,
        _json(allocations),
        _amount(plan.unallocated_budget_usd),
        _json(plan.decision_metrics),
        _json(plan.creative_recommendations),
        _json(plan.comparisons),
        _json(plan.evidence_refs),
        plan.rationale,
    ]


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _amount(value: float):
    rounded = round(float(value), 2)
    return int(rounded) if abs(rounded - round(rounded)) < 1e-9 else rounded


def _num(value: str):
    value = (value or "").strip()
    return float(value) if value else None
