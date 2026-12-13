"""Independent evaluator.

Recomputes eligibility, spend caps, outcomes, and secondary limits from the raw
store (not from the plan) and audits every produced plan. Emits one verdict per
scored case plus aggregate diagnostics.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from .domain import MetricValue, Plan, Status, Unit
from .intent import IntentParser
from .ports import EvidenceCatalog
from .temporal import after, on_or_before, parse_date, parse_flexible_date

EPS = 0.011
_CONTRIBUTION = re.compile(
    r"contribution\s+is\s+\$([0-9]+(?:\.[0-9]+)?)",
    re.IGNORECASE,
)


@dataclass
class CaseVerdict:
    case_id: str
    evidence: str = "pass"
    reasoning: str = "pass"
    decision: str = "pass"
    issues: list[str] = field(default_factory=list)

    @property
    def overall(self) -> str:
        return "pass" if not self.issues else "fail"


class Evaluator:
    def __init__(self, store: EvidenceCatalog):
        self.store = store
        self._intent_parser = IntentParser()

    def evaluate(
        self, plans_by_case: Mapping[str, Plan] | list[Plan]
    ) -> list[CaseVerdict]:
        plan_rows = (
            list(plans_by_case.values())
            if isinstance(plans_by_case, Mapping)
            else list(plans_by_case)
        )
        by_case: dict[str, list[Plan]] = defaultdict(list)
        for plan in plan_rows:
            by_case[str(getattr(plan, "case_id", "") or "")].append(plan)

        request_ids = {request.case_id for request in self.store.requests}
        verdicts: list[CaseVerdict] = []
        for request in self.store.requests:
            rows = by_case.get(request.case_id, [])
            if not rows:
                v = CaseVerdict(case_id=request.case_id)
                v.issues.append("missing plan row")
                v.evidence = v.reasoning = v.decision = "fail"
            else:
                v = self._check(request, rows[0])
                if len(rows) > 1:
                    v.issues.append("duplicate plan rows")
                    v.evidence = v.reasoning = v.decision = "fail"
            verdicts.append(v)

        for case_id in sorted(set(by_case) - request_ids):
            v = CaseVerdict(
                case_id=case_id,
                evidence="fail",
                reasoning="fail",
                decision="fail",
            )
            v.issues.append("plan row does not match any request")
            verdicts.append(v)
        return verdicts

    # ------------------------------------------------------------------ check
    def _check(self, request, plan: Plan | None) -> CaseVerdict:
        v = CaseVerdict(case_id=request.case_id)
        if plan is None:
            v.issues.append("missing plan row")
            v.evidence = v.reasoning = v.decision = "fail"
            return v

        if getattr(plan, "case_id", None) != request.case_id:
            v.issues.append("plan case_id mismatch")
            v.evidence = v.reasoning = v.decision = "fail"

        fields = (
            ("allocations", "decision"),
            ("decision_metrics", "reasoning"),
            ("creative_recommendations", "reasoning"),
            ("comparisons", "reasoning"),
            ("evidence_refs", "evidence"),
        )
        structure_ok = True
        for name, category in fields:
            if not isinstance(getattr(plan, name, None), list):
                v.issues.append(f"{name} must be a list")
                setattr(v, category, "fail")
                structure_ok = False
        if not structure_ok:
            return v

        allocations = plan.allocations
        decision_metrics = plan.decision_metrics
        scopes = {s.scope_id: s for s in self.store.scopes_for(request.case_id)}
        campaign_ads = {a.ad_id for a in self.store.campaign_ad_list(request.campaign_id)}
        candidate_keys = self._candidate_keys(request)
        index: dict[tuple[str, str], dict] = {}
        duplicate_keys: set[tuple[str, str]] = set()

        for metric in decision_metrics:
            if not isinstance(metric, dict):
                v.issues.append("decision metric is not an object")
                v.reasoning = "fail"
                continue
            key = self._metric_key(metric)
            if key is None:
                v.issues.append("decision metric has no ad/scope key")
                v.reasoning = "fail"
                continue
            if key in index:
                duplicate_keys.add(key)
                continue
            index[key] = metric
            self._check_metric_entry(v, request, key, metric, candidate_keys)

        for key in sorted(duplicate_keys):
            v.issues.append(f"duplicate decision metric {key[0]}/{key[1]}")
            v.reasoning = "fail"

        total = 0.0
        allocation_keys: set[tuple[str, str]] = set()
        scope_totals: dict[str, float] = defaultdict(float)
        for allocation in allocations:
            ad_id = str(getattr(allocation, "ad_variant_id", "") or "")
            scope_id = str(getattr(allocation, "scope_id", "") or "")
            key = (ad_id, scope_id)
            if key in allocation_keys:
                v.issues.append(f"duplicate allocation {ad_id}/{scope_id}")
                v.decision = "fail"
            allocation_keys.add(key)

            scope = scopes.get(scope_id)
            if ad_id not in campaign_ads:
                v.issues.append(f"{ad_id} not a campaign ad")
                v.evidence = "fail"
            if scope is None:
                v.issues.append(f"{scope_id} not in case")
                v.evidence = "fail"
                continue
            if not scope.is_eligible:
                v.issues.append(f"{scope_id} ineligible or exhausted")
                v.decision = "fail"

            amount = getattr(allocation, "allocation_usd", None)
            amount_f = float(amount) if _is_number(amount) else float("nan")
            if not math.isfinite(amount_f) or amount_f <= 0:
                v.issues.append("non-positive or non-finite allocation")
                v.decision = "fail"
            else:
                total += amount_f
                scope_totals[scope_id] += amount_f

            cap = self._cap(scope_id, ad_id, scope.max_spend_usd, request.as_of)
            if (
                cap is not None
                and math.isfinite(amount_f)
                and amount_f > cap + EPS
            ):
                v.issues.append(f"{ad_id}/{scope_id} exceeds cap {cap:g}")
                v.decision = "fail"

            delivery_ids = self._eligible_delivery_ids(scope_id, ad_id, request.as_of)
            outcomes, status, _ = self._raw_outcomes(request, delivery_ids)
            secondary, _, _, _ = self._raw_secondary(request, delivery_ids)
            if status != Status.CONFIRMED:
                v.issues.append(f"{ad_id}/{scope_id} primary {status.value}")
                v.reasoning = "fail"
                v.decision = "fail"
            if secondary.status != Status.CONFIRMED:
                v.issues.append(f"{ad_id}/{scope_id} secondary {secondary.status.value}")
                v.reasoning = "fail"
                v.decision = "fail"
            elif secondary.meets_limit is not True:
                v.issues.append(f"{ad_id}/{scope_id} breaches secondary limit")
                v.decision = "fail"

            if key not in index:
                v.issues.append(f"{ad_id}/{scope_id} missing from decision_metrics")
                v.reasoning = "fail"

        for scope_id, amount in sorted(scope_totals.items()):
            scope = scopes.get(scope_id)
            if scope is not None and scope.max_spend_usd is not None:
                if amount > float(scope.max_spend_usd) + EPS:
                    v.issues.append(
                        f"{scope_id} aggregate allocation {amount:.2f} exceeds scope cap "
                        f"{float(scope.max_spend_usd):.2f}"
                    )
                    v.decision = "fail"

        unallocated = getattr(plan, "unallocated_budget_usd", None)
        if not _is_number(unallocated) or not math.isfinite(float(unallocated)):
            v.issues.append("unallocated_budget_usd must be finite")
            v.decision = "fail"
        else:
            unallocated_f = float(unallocated)
            if unallocated_f < -EPS:
                v.issues.append("negative unallocated budget")
                v.decision = "fail"
            if abs((total + unallocated_f) - float(request.budget_usd)) > EPS:
                v.issues.append(
                    f"budget mismatch: alloc {total:.2f} + unalloc {unallocated_f:.2f} "
                    f"!= {float(request.budget_usd):.2f}"
                )
                v.decision = "fail"

        if not decision_metrics:
            v.issues.append("empty decision_metrics")
            v.reasoning = "fail"

        known_sources = self._known_sources(request, scopes, campaign_ads)
        ref_ids: set[str] = set()
        if not plan.evidence_refs:
            v.issues.append("empty evidence_refs")
            v.evidence = "fail"
        else:
            for ref in plan.evidence_refs:
                if not isinstance(ref, dict):
                    v.issues.append("malformed evidence ref")
                    v.evidence = "fail"
                    continue
                source_id = ref.get("source_id")
                detail = ref.get("detail")
                if not isinstance(source_id, str) or not source_id.strip():
                    v.issues.append("malformed evidence ref")
                    v.evidence = "fail"
                    continue
                if not isinstance(detail, str) or not detail.strip():
                    v.issues.append(f"evidence ref {source_id} has no detail")
                    v.evidence = "fail"
                if source_id in ref_ids:
                    v.issues.append(f"duplicate evidence ref {source_id}")
                    v.evidence = "fail"
                ref_ids.add(source_id)
                if source_id not in known_sources:
                    v.issues.append(f"evidence ref {source_id} is not an eligible source")
                    v.evidence = "fail"

        analysed = self._analysed_by_id(request)
        for comp in plan.comparisons:
            if not isinstance(comp, dict):
                v.issues.append("comparison is not an object")
                v.reasoning = "fail"
                continue
            status = comp.get("status")
            if status not in ("analyzed", "proposed"):
                v.issues.append("bad comparison status")
                v.reasoning = "fail"
                continue
            if not _string_list(comp.get("arms")):
                v.issues.append("comparison arms must be a string list")
                v.reasoning = "fail"
            if not _string_list(comp.get("varied")):
                v.issues.append("comparison varied must be a string list")
                v.reasoning = "fail"
            if not _string_list(comp.get("held_fixed")):
                v.issues.append("comparison held_fixed must be a string list")
                v.reasoning = "fail"
            if set(comp.get("varied") or []) & set(comp.get("held_fixed") or []):
                v.issues.append("comparison varies and holds the same element")
                v.reasoning = "fail"
            if status == "analyzed":
                comparison_id = comp.get("comparison_id")
                if not comparison_id:
                    v.issues.append("analyzed comparison missing id")
                    v.evidence = "fail"
                elif comparison_id not in analysed:
                    v.issues.append(f"comparison {comparison_id} has no eligible arms")
                    v.evidence = "fail"
                else:
                    recorded = sorted({row.arm_id for row in analysed[comparison_id]})
                    reported = sorted(str(arm) for arm in comp.get("arms") or [])
                    if recorded != reported:
                        v.issues.append(f"comparison {comparison_id} arm mismatch")
                        v.reasoning = "fail"
                    self._check_analyzed_results(
                        v, request, comp, comparison_id, analysed[comparison_id]
                    )
            else:
                if not str(comp.get("decision_rule") or "").strip():
                    v.issues.append("proposed comparison missing decision_rule")
                    v.reasoning = "fail"
                self._check_proposed_cost(v, comp, unallocated, request)

        for rec in plan.creative_recommendations:
            if not isinstance(rec, dict):
                v.issues.append("creative recommendation is not an object")
                v.reasoning = "fail"
                continue
            if not str(rec.get("element") or "").strip():
                v.issues.append("creative recommendation has no element")
                v.reasoning = "fail"
            if not str(rec.get("proposed_change") or "").strip():
                v.issues.append("creative recommendation has no proposed_change")
                v.reasoning = "fail"
            ad_id = rec.get("ad_variant_id")
            if ad_id is not None and ad_id not in campaign_ads:
                v.issues.append(f"creative target {ad_id} is not a campaign ad")
                v.evidence = "fail"
            elif ad_id is not None and not _surface_matches(
                rec.get("element", ""), self.store.ad_for(ad_id)
            ):
                v.issues.append(
                    f"creative element {rec.get('element')} does not match {ad_id}'s asset"
                )
                v.reasoning = "fail"
            source_id = rec.get("source_id")
            if not isinstance(source_id, str) or not source_id.strip():
                v.issues.append("creative recommendation has no source_id")
                v.evidence = "fail"
            elif source_id not in known_sources:
                v.issues.append(f"creative source {source_id} is not an eligible source")
                v.evidence = "fail"
            elif source_id not in ref_ids:
                v.issues.append(f"creative source {source_id} is not cited")
                v.evidence = "fail"

        rationale = getattr(plan, "rationale", "")
        if not isinstance(rationale, str) or not rationale.strip():
            v.issues.append("empty rationale")
            v.reasoning = "fail"
        else:
            for allocation in allocations:
                ad_id = str(getattr(allocation, "ad_variant_id", "") or "")
                scope_id = str(getattr(allocation, "scope_id", "") or "")
                if ad_id and ad_id not in rationale:
                    v.issues.append(f"rationale does not name {ad_id}")
                    v.reasoning = "fail"
                scope = scopes.get(scope_id)
                if scope is not None and scope.region and scope.region not in rationale:
                    v.issues.append(f"rationale does not name {scope.region}")
                    v.reasoning = "fail"
        return v

    def _check_metric_entry(
        self,
        v: CaseVerdict,
        request,
        key: tuple[str, str],
        reported: dict,
        candidate_keys: set[tuple[str, str]],
    ) -> None:
        ad_id, scope_id = key
        if key not in candidate_keys:
            v.issues.append(f"{ad_id}/{scope_id} decision metric is not an eligible candidate")
            v.evidence = "fail"
            v.reasoning = "fail"
            return

        delivery_ids = self._eligible_delivery_ids(scope_id, ad_id, request.as_of)
        spend = sum(
            float(delivery.spend_usd or 0.0)
            for delivery in (self.store.delivery_for(did) for did in delivery_ids)
            if delivery is not None
        )
        outcomes, status, _ = self._raw_outcomes(request, delivery_ids)
        secondary, _, _, _ = self._raw_secondary(request, delivery_ids)
        contribution = self._contribution(request, scope_id, ad_id)
        expected_primary = self._expected_primary(
            request, spend, outcomes, status, contribution
        )

        if not _close(reported.get("spend_usd"), round(spend, 2), 0.02):
            v.issues.append(f"{ad_id}/{scope_id} spend does not match eligible deliveries")
            v.reasoning = "fail"
        if not _same_count(reported.get("qualifying_outcomes"), outcomes):
            v.issues.append(f"{ad_id}/{scope_id} qualifying outcomes mismatch")
            v.reasoning = "fail"

        primary = reported.get("primary")
        if not isinstance(primary, dict):
            v.issues.append(f"{ad_id}/{scope_id} missing primary metric")
            v.reasoning = "fail"
        else:
            if primary.get("name") != expected_primary.name:
                v.issues.append(f"{ad_id}/{scope_id} primary name mismatch")
                v.reasoning = "fail"
            if primary.get("unit") != expected_primary.unit.value:
                v.issues.append(f"{ad_id}/{scope_id} primary unit mismatch")
                v.reasoning = "fail"
            if primary.get("status") != expected_primary.status.value:
                v.issues.append(f"{ad_id}/{scope_id} primary status mismatch")
                v.reasoning = "fail"
            if not _same_value(primary.get("value"), expected_primary.value):
                v.issues.append(f"{ad_id}/{scope_id} primary value mismatch")
                v.reasoning = "fail"

        sec = reported.get("secondary")
        if not isinstance(sec, dict):
            v.issues.append(f"{ad_id}/{scope_id} missing secondary metric")
            v.reasoning = "fail"
            return
        if sec.get("name") != request.secondary_metric:
            v.issues.append(f"{ad_id}/{scope_id} secondary name mismatch")
            v.reasoning = "fail"
        if sec.get("unit") != Unit.PERCENT.value:
            v.issues.append(f"{ad_id}/{scope_id} secondary unit mismatch")
            v.reasoning = "fail"
        if sec.get("status") != secondary.status.value:
            v.issues.append(f"{ad_id}/{scope_id} secondary status mismatch")
            v.reasoning = "fail"
        if sec.get("operator") != request.secondary_operator:
            v.issues.append(f"{ad_id}/{scope_id} secondary operator mismatch")
            v.reasoning = "fail"
        if not _close(sec.get("limit"), request.secondary_limit_pct, 0.001):
            v.issues.append(f"{ad_id}/{scope_id} secondary limit mismatch")
            v.reasoning = "fail"
        if not _same_value(sec.get("value"), secondary.value):
            v.issues.append(f"{ad_id}/{scope_id} secondary value mismatch")
            v.reasoning = "fail"
        if sec.get("meets_limit") != secondary.meets_limit:
            v.issues.append(f"{ad_id}/{scope_id} secondary limit flag mismatch")
            v.reasoning = "fail"

    def _check_analyzed_results(self, v, request, comp, comparison_id, rows) -> None:
        results = comp.get("arm_results")
        if not isinstance(results, list) or not results:
            v.issues.append(f"comparison {comparison_id} missing arm_results")
            v.reasoning = "fail"
            return
        by_arm: dict[str, list] = defaultdict(list)
        for row in rows:
            by_arm[row.arm_id].append(row)
        seen: set[str] = set()
        for result in results:
            if not isinstance(result, dict):
                v.issues.append(f"comparison {comparison_id} arm result is not an object")
                v.reasoning = "fail"
                continue
            arm_id = str(result.get("arm_id") or "")
            if arm_id in seen:
                v.issues.append(f"comparison {comparison_id} duplicate arm result {arm_id}")
                v.reasoning = "fail"
                continue
            seen.add(arm_id)
            if arm_id not in by_arm:
                v.issues.append(f"comparison {comparison_id} reports unknown arm {arm_id}")
                v.reasoning = "fail"
                continue
            if not str(result.get("label") or "").strip():
                v.issues.append(f"comparison {comparison_id} arm {arm_id} has no label")
                v.reasoning = "fail"
            eligible_ids = sorted(row.delivery_id for row in by_arm[arm_id])
            reported_ids = result.get("delivery_ids")
            if not _string_list(reported_ids) or sorted(reported_ids) != eligible_ids:
                v.issues.append(f"comparison {comparison_id} arm {arm_id} deliveries mismatch")
                v.reasoning = "fail"
                continue
            spend = sum(
                float(delivery.spend_usd or 0.0)
                for delivery in (self.store.delivery_for(did) for did in eligible_ids)
                if delivery is not None
            )
            outcomes, status, _ = self._raw_outcomes(request, eligible_ids)
            secondary, num, den, _ = self._raw_secondary(request, eligible_ids)
            first = self.store.delivery_for(eligible_ids[0]) if eligible_ids else None
            contribution = self._contribution(
                request,
                first.scope_id if first is not None else "",
                first.ad_id if first is not None else "",
            )
            expected = self._expected_primary(request, spend, outcomes, status, contribution)
            if not _close(result.get("spend_usd"), round(spend, 2), 0.02):
                v.issues.append(f"comparison {comparison_id} arm {arm_id} spend mismatch")
                v.reasoning = "fail"
            if not _same_count(result.get("qualifying_outcomes"), outcomes):
                v.issues.append(f"comparison {comparison_id} arm {arm_id} outcomes mismatch")
                v.reasoning = "fail"
            primary = result.get("primary")
            if not isinstance(primary, dict):
                v.issues.append(f"comparison {comparison_id} arm {arm_id} missing primary")
                v.reasoning = "fail"
            else:
                for name, want in (
                    ("name", expected.name),
                    ("unit", expected.unit.value),
                    ("status", expected.status.value),
                ):
                    if primary.get(name) != want:
                        v.issues.append(
                            f"comparison {comparison_id} arm {arm_id} primary {name} mismatch"
                        )
                        v.reasoning = "fail"
                if not _same_value(primary.get("value"), expected.value):
                    v.issues.append(f"comparison {comparison_id} arm {arm_id} primary value mismatch")
                    v.reasoning = "fail"
            sec = result.get("secondary")
            if not isinstance(sec, dict):
                v.issues.append(f"comparison {comparison_id} arm {arm_id} missing secondary")
                v.reasoning = "fail"
            else:
                if sec.get("status") != secondary.status.value:
                    v.issues.append(f"comparison {comparison_id} arm {arm_id} secondary status mismatch")
                    v.reasoning = "fail"
                if not _same_value(sec.get("value"), secondary.value):
                    v.issues.append(f"comparison {comparison_id} arm {arm_id} secondary value mismatch")
                    v.reasoning = "fail"
                if sec.get("meets_limit") != secondary.meets_limit:
                    v.issues.append(f"comparison {comparison_id} arm {arm_id} secondary limit mismatch")
                    v.reasoning = "fail"
            if not _same_count(result.get("secondary_numerator"), num):
                v.issues.append(f"comparison {comparison_id} arm {arm_id} secondary numerator mismatch")
                v.reasoning = "fail"
            if not _same_count(result.get("secondary_denominator"), den):
                v.issues.append(f"comparison {comparison_id} arm {arm_id} secondary denominator mismatch")
                v.reasoning = "fail"
        missing = sorted(set(by_arm) - seen)
        if missing:
            v.issues.append(f"comparison {comparison_id} missing arm results {', '.join(missing)}")
            v.reasoning = "fail"

        difference = comp.get("experiment_difference")
        if difference is not None:
            if not isinstance(difference, dict):
                v.issues.append(f"comparison {comparison_id} experiment_difference is not an object")
                v.reasoning = "fail"
                return
            if difference.get("comparison_id") != comparison_id:
                v.issues.append(f"comparison {comparison_id} experiment difference id mismatch")
                v.reasoning = "fail"
            if sorted({difference.get("arm_a"), difference.get("arm_b")}) != sorted(by_arm):
                v.issues.append(f"comparison {comparison_id} experiment difference arms mismatch")
                v.reasoning = "fail"
            if difference.get("randomization_status") not in ("randomized", "compromised", "unknown"):
                v.issues.append(f"comparison {comparison_id} invalid randomization status")
                v.reasoning = "fail"
            for field in ("changed_dimensions", "held_fixed_dimensions", "unknown_dimensions", "limitations"):
                if not _string_list(difference.get(field)):
                    v.issues.append(f"comparison {comparison_id} experiment {field} must be strings")
                    v.reasoning = "fail"
            text = str(difference.get("practical_significance") or "").lower()
            if any(word in text for word in ("significant", "proven", "guaranteed")):
                v.issues.append(f"comparison {comparison_id} overstates experiment certainty")
                v.reasoning = "fail"

    def _check_proposed_cost(self, v: CaseVerdict, comp: dict, unallocated, request) -> None:
        estimated = comp.get("estimated_cost_usd")
        available = comp.get("available_for_test_usd")
        fits = comp.get("fits_budget")
        if estimated is not None:
            if not _is_number(estimated) or not math.isfinite(float(estimated)):
                v.issues.append("proposed test cost must be finite")
                v.reasoning = "fail"
        if available is not None:
            if not _is_number(available) or not math.isfinite(float(available)):
                v.issues.append("proposed test budget must be finite")
                v.reasoning = "fail"
            elif _is_number(unallocated) and abs(float(available) - float(unallocated)) > EPS:
                v.issues.append("proposed test budget does not match unallocated budget")
                v.reasoning = "fail"
        if fits is not None:
            if not isinstance(fits, bool):
                v.issues.append("fits_budget must be boolean")
                v.reasoning = "fail"
            elif _is_number(estimated) and _is_number(available):
                expected = float(estimated) <= float(available) + 1e-9
                if fits != expected:
                    v.issues.append("fits_budget does not match test cost")
                    v.reasoning = "fail"
        intent = self._intent_parser.parse(request)
        if intent.per_arm_usd is not None and _is_number(estimated):
            expected_cost = round(2 * float(intent.per_arm_usd) + float(intent.one_time_fee_usd or 0.0), 2)
            if not _close(estimated, expected_cost, 0.02):
                v.issues.append("proposed test cost does not match quoted per-arm price")
                v.reasoning = "fail"

        test_date = parse_flexible_date(comp.get("test_deadline"))
        as_of = parse_flexible_date(request.as_of)
        decision_date = parse_flexible_date(comp.get("decision_deadline") or request.decision_deadline)
        kind = comp.get("test_deadline_kind") or intent.test_deadline_kind
        expected_timing = None
        result_deadline = kind == "result" and bool(comp.get("test_deadline"))
        if result_deadline:
            if (
                comp.get("delivery_duration_status") != "unknown"
                or comp.get("delivery_duration_days") is not None
                or comp.get("required_delivery_days") is not None
            ):
                v.issues.append("unsupported future delivery duration was reported")
                v.reasoning = "fail"
            target = None
            for arm_text in comp.get("arms") or []:
                match = re.search(r"\b(ad_[A-Za-z0-9_-]+)\b", str(arm_text))
                if match:
                    target = match.group(1)
                    break
            days = self._reporting_days(request, target) if target else None
            status = comp.get("timing_status")
            if test_date is None or as_of is None or days is None:
                if (
                    status != "unknown"
                    or "fits_deadline" in comp
                    or "timing_feasible" in comp
                ):
                    v.issues.append("result feasibility must remain unknown without complete timing evidence")
                    v.reasoning = "fail"
            else:
                available_days = (test_date - as_of).days
                if not _same_count(comp.get("available_days_before_result"), available_days):
                    v.issues.append("available result days do not match the request dates")
                    v.reasoning = "fail"
                if not _same_count(comp.get("required_reporting_days"), days):
                    v.issues.append("required_reporting_days does not match source windows")
                    v.reasoning = "fail"
                if available_days < days:
                    expected_timing = False
                    if status != "infeasible":
                        v.issues.append("result deadline is infeasible even before delivery time")
                        v.reasoning = "fail"
                elif (
                    status != "unknown"
                    or "fits_deadline" in comp
                    or "timing_feasible" in comp
                ):
                    v.issues.append("result feasibility cannot be confirmed without delivery duration")
                    v.reasoning = "fail"
        elif test_date is not None and as_of is not None and decision_date is not None:
            expected_timing = as_of <= test_date <= decision_date
        timing_status = comp.get("timing_status")
        if timing_status is not None and timing_status not in (
            "feasible", "infeasible", "start_feasible", "start_infeasible", "start_only", "unknown"
        ):
            v.issues.append("invalid timing_status")
            v.reasoning = "fail"
        if "fits_deadline" in comp:
            feasible = comp.get("fits_deadline")
            if not isinstance(feasible, bool):
                v.issues.append("fits_deadline must be boolean")
                v.reasoning = "fail"
            elif expected_timing is not None and feasible != expected_timing:
                v.issues.append("fits_deadline does not match deadlines")
                v.reasoning = "fail"
        if "timing_feasible" in comp:
            feasible = comp.get("timing_feasible")
            if not isinstance(feasible, bool):
                v.issues.append("timing_feasible must be boolean")
                v.reasoning = "fail"
            elif expected_timing is not None and feasible != expected_timing:
                v.issues.append("timing_feasible does not match deadlines")
                v.reasoning = "fail"

    def _reporting_days(self, request, ad_id: str | None) -> int | None:
        if not ad_id:
            return None
        windows: set[int] = set()
        for scope in self.store.scopes_for(request.case_id):
            for delivery in self.store.deliveries_for(scope.scope_id, ad_id):
                if not on_or_before(delivery.delivery_date, request.as_of):
                    continue
                rows = [
                    row for row in self.store.secondary_for(delivery.delivery_id)
                    if row.metric == request.secondary_metric
                    and on_or_before(row.reported_on, request.as_of)
                ]
                rows.sort(key=lambda row: parse_date(row.reported_on), reverse=True)
                if rows and rows[0].window_days:
                    windows.add(int(rows[0].window_days))
        return next(iter(windows)) if len(windows) == 1 else None

    # --------------------------------------------------------------- evidence
    def _candidate_keys(self, request) -> set[tuple[str, str]]:
        keys: set[tuple[str, str]] = set()
        campaigns = self.store.campaign_ad_list(request.campaign_id)
        for scope in self.store.scopes_for(request.case_id):
            if not scope.advertisable:
                continue
            for ad in campaigns:
                if self._eligible_delivery_ids(scope.scope_id, ad.ad_id, request.as_of):
                    keys.add((ad.ad_id, scope.scope_id))
        return keys

    def _eligible_delivery_ids(self, scope_id: str, ad_id: str, as_of: str) -> list[str]:
        return [
            delivery.delivery_id
            for delivery in self.store.deliveries_for(scope_id, ad_id)
            if on_or_before(delivery.delivery_date, as_of)
        ]

    def _known_sources(self, request, scopes: dict, campaign_ads: set[str]) -> set[str]:
        known = {request.case_id}
        known.update(scopes)
        known.update(campaign_ads)
        known.update(ad.ad_id for ad in self.store.peer_ad_list(request.campaign_id))

        for scope_id in scopes:
            for ad_id in campaign_ads:
                for row in self.store.limits_for(scope_id, ad_id):
                    if not on_or_before(row.effective_on, request.as_of):
                        continue
                    if not on_or_before(row.reported_on, request.as_of):
                        continue
                    reason = (row.reason or "").lower()
                    if "not approved" in reason or "next-cycle" in reason:
                        continue
                    known.add(row.limit_id)
                for delivery in self.store.deliveries_for(scope_id, ad_id):
                    if not on_or_before(delivery.delivery_date, request.as_of):
                        continue
                    known.add(delivery.delivery_id)
                    for outcome in self.store.outcomes_for(delivery.delivery_id):
                        if on_or_before(outcome.reported_on, request.as_of):
                            known.add(outcome.report_id)
                    for secondary in self.store.secondary_for(delivery.delivery_id):
                        if on_or_before(secondary.reported_on, request.as_of):
                            known.add(secondary.report_id)
                    for segment in self.store.segments_for(delivery.delivery_id):
                        if on_or_before(segment.reported_on, request.as_of):
                            known.add(segment.segment_report_id)

        for row in self.store.ab_for(request.case_id):
            delivery = self.store.delivery_for(row.delivery_id)
            if delivery is None:
                continue
            if not on_or_before(delivery.delivery_date, request.as_of):
                continue
            if not on_or_before(row.reported_on, request.as_of):
                continue
            known.add(row.comparison_id)
        return known

    def _analysed_by_id(self, request) -> dict[str, list]:
        out: dict[str, list] = defaultdict(list)
        for row in self.store.ab_for(request.case_id):
            delivery = self.store.delivery_for(row.delivery_id)
            if delivery is None:
                continue
            if not on_or_before(delivery.delivery_date, request.as_of):
                continue
            if not on_or_before(row.reported_on, request.as_of):
                continue
            out[row.comparison_id].append(row)
        return out

    # ---------------------------------------------------------- raw metrics
    def _raw_outcomes(self, request, delivery_ids: list[str]):
        """Recompute outcomes independently of the planner's MetricEngine."""
        total = 0
        pending = False
        saw_report = False
        report_ids: list[str] = []
        for delivery_id in delivery_ids:
            rows = [
                row
                for row in self.store.outcomes_for(delivery_id)
                if row.event == request.success_event
                and on_or_before(row.reported_on, request.as_of)
            ]
            if not rows:
                continue
            rows.sort(
                key=lambda row: (
                    (row.stage or "") == "outcome",
                    parse_date(row.reported_on),
                ),
                reverse=True,
            )
            row = rows[0]
            saw_report = True
            report_ids.append(row.report_id)
            if row.count is None or (
                row.settles_on and after(row.settles_on, request.as_of)
            ):
                pending = True
            else:
                total += int(row.count)
        if not saw_report:
            return None, Status.UNAVAILABLE, report_ids
        if pending and total == 0:
            return None, Status.PENDING, report_ids
        if pending:
            return None, Status.PARTIAL_WINDOW, report_ids
        return total, Status.CONFIRMED, report_ids

    def _raw_secondary(self, request, delivery_ids: list[str]):
        """Recompute the secondary metric independently of the planner."""
        numerator = 0
        denominator = 0
        pending = False
        saw_report = False
        report_ids: list[str] = []
        windows: set[int] = set()
        for delivery_id in delivery_ids:
            rows = [
                row
                for row in self.store.secondary_for(delivery_id)
                if row.metric == request.secondary_metric
                and on_or_before(row.reported_on, request.as_of)
            ]
            if not rows:
                continue
            rows.sort(
                key=lambda row: parse_date(row.reported_on), reverse=True
            )
            row = rows[0]
            saw_report = True
            report_ids.append(row.report_id)
            if row.window_days:
                windows.add(int(row.window_days))
            if (
                row.numerator is None
                or row.denominator in (None, 0)
                or (row.settles_on and after(row.settles_on, request.as_of))
            ):
                pending = True
            else:
                numerator += int(row.numerator)
                denominator += int(row.denominator)
        if not saw_report:
            status = Status.UNAVAILABLE
        elif len(windows) > 1:
            status = Status.UNAVAILABLE
        elif pending and denominator == 0:
            status = Status.PENDING
        elif pending:
            status = Status.PARTIAL_WINDOW
        elif denominator == 0:
            status = Status.UNAVAILABLE
        else:
            status = Status.CONFIRMED
        value = (
            numerator / denominator * 100.0
            if status == Status.CONFIRMED and denominator > 0
            else None
        )
        meets = None
        if status == Status.CONFIRMED and value is not None:
            meets = (
                value <= request.secondary_limit_pct
                if request.secondary_operator == "<="
                else value >= request.secondary_limit_pct
            )
        return (
            MetricValue(
                name=request.secondary_metric,
                value=value,
                unit=Unit.PERCENT,
                status=status,
                operator=request.secondary_operator,
                limit=request.secondary_limit_pct,
                meets_limit=meets,
            ),
            numerator,
            denominator,
            report_ids,
        )

    # --------------------------------------------------------------- expected
    def _expected_primary(
        self,
        request,
        spend: float,
        outcomes,
        status: Status,
        contribution,
    ) -> MetricValue:
        name = request.objective.value
        value = None
        unit = Unit.USD
        result_status = status
        if status == Status.CONFIRMED and outcomes is not None:
            if name == "cost_per_outcome":
                value = (spend / outcomes) if outcomes > 0 else None
                if value is None:
                    result_status = Status.UNAVAILABLE
            elif name == "max_confirmed_outcomes":
                value = float(outcomes)
                unit = Unit.COUNT
            elif name == "net_value":
                value = (outcomes * contribution - spend) if contribution is not None else None
                if value is None:
                    result_status = Status.UNAVAILABLE
        return MetricValue(name=name, value=value, unit=unit, status=result_status)

    def _contribution(self, request, scope_id: str, ad_id: str):
        if request.objective.value != "net_value":
            return None
        intent = self._intent_parser.parse(request)
        explicit = intent.explicit_contributions.get(ad_id)
        if explicit is not None:
            return float(explicit)
        if request.outcome_value_usd is not None:
            return float(request.outcome_value_usd)
        rows = [
            row for row in self.store.limits_for(scope_id, ad_id)
            if on_or_before(row.effective_on, request.as_of)
            and on_or_before(row.reported_on, request.as_of)
            and "not approved" not in (row.reason or "").lower()
            and "next-cycle" not in (row.reason or "").lower()
        ]
        rows.sort(key=lambda row: (row.effective_on, row.reported_on), reverse=True)
        if rows:
            match = _CONTRIBUTION.search(rows[0].reason or "")
            if match:
                return float(match.group(1))
        return None

    def _metric_key(self, metric: dict) -> tuple[str, str] | None:
        scope = metric.get("scope")
        if not isinstance(scope, dict):
            return None
        ad_id = metric.get("ad_variant_id")
        scope_id = scope.get("scope_id")
        if not isinstance(ad_id, str) or not ad_id:
            return None
        if not isinstance(scope_id, str) or not scope_id:
            return None
        return ad_id, scope_id

    def _cap(self, scope_id, ad_id, scope_cap, as_of):
        rows = [
            r for r in self.store.limits_for(scope_id, ad_id)
            if on_or_before(r.effective_on, as_of)
            and on_or_before(r.reported_on, as_of)
            and "not approved" not in r.reason.lower()
            and "next-cycle" not in r.reason.lower()
        ]
        rows.sort(key=lambda r: (r.effective_on, r.reported_on), reverse=True)
        if rows and rows[0].max_spend_usd <= 0:
            return 0.0
        caps = [float(x) for x in [scope_cap, rows[0].max_spend_usd if rows else None] if x is not None]
        return min(caps) if caps else None

    # ----------------------------------------------------------------- report
    def write_report(self, verdicts: list[CaseVerdict], path: Path) -> None:
        n = len(verdicts)
        overall = sum(v.overall == "pass" for v in verdicts)
        evidence = sum(v.evidence == "pass" for v in verdicts)
        reasoning = sum(v.reasoning == "pass" for v in verdicts)
        decision = sum(v.decision == "pass" for v in verdicts)
        fail_cases = [v for v in verdicts if v.overall != "pass"]
        lines = [
            "# Evaluator Report",
            "",
            f"Generated: {datetime.now(timezone.utc).isoformat()}",
            "",
            "## What this evaluator checks",
            "",
            "The evaluator rebuilds eligibility, spend caps, qualifying outcomes, and",
            "secondary rates directly from the SQLite sources at each case's `as_of`",
            "cutoff. It does not trust the agent's numbers. For every plan it verifies:",
            "",
            "- **Evidence**: allocations reference a campaign ad and a case-eligible scope;",
            "  decision metrics are real eligible candidates; evidence references name",
            "  eligible source records and are cited by the claims that use them.",
            "- **Reasoning**: reported spend, primary, and secondary values agree with an",
            "  independent recomputation; duplicate metrics and malformed comparisons fail.",
            "- **Decision**: spend caps, aggregate scope caps, the request budget",
            "  (allocations + unallocated == budget), and the client's secondary limit are",
            "  respected.",
            "- **Batch shape**: missing, duplicate, and extra plan rows fail.",
            "",
            "## Summary",
            "",
            f"- Cases evaluated: {n}",
            f"- Overall pass: {overall} ({_pct(overall, n)})",
            f"- Evidence pass: {evidence} ({_pct(evidence, n)})",
            f"- Reasoning pass: {reasoning} ({_pct(reasoning, n)})",
            f"- Decision pass: {decision} ({_pct(decision, n)})",
            f"- Cases with issues: {len(fail_cases)}",
            "",
        ]
        if fail_cases:
            lines += ["### Issue counts", ""]
            counts: dict[str, int] = {}
            for v in fail_cases:
                for issue in v.issues:
                    key = issue.split(":")[0]
                    counts[key] = counts.get(key, 0) + 1
            for key, count in sorted(counts.items(), key=lambda kv: -kv[1]):
                lines.append(f"- {key}: {count}")
            lines.append("")
        lines += [
            "## Per-case verdicts",
            "",
            "| case_id | evidence | reasoning | decision | overall | issues |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for v in verdicts:
            issues = "; ".join(v.issues[:3]) if v.issues else ""
            lines.append(
                f"| {v.case_id} | {v.evidence} | {v.reasoning} | {v.decision} | {v.overall} | {_md(issues)} |"
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _pct(part: int, total: int) -> str:
    return f"{(100.0 * part / total):.2f}%" if total else "0.00%"


def _md(text: str) -> str:
    return (text or "").replace("|", "\\|")


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _close(expected, actual, tolerance: float = 0.02) -> bool:
    if expected is None and actual is None:
        return True
    if not _is_number(expected) or not _is_number(actual):
        return False
    return abs(float(expected) - float(actual)) <= tolerance


def _same_value(expected, actual) -> bool:
    if expected is None and actual is None:
        return True
    if not _is_number(expected) or not _is_number(actual):
        return False
    return abs(float(expected) - float(actual)) <= 0.02


def _same_count(expected, actual) -> bool:
    if expected is None and actual is None:
        return True
    if not _is_number(expected) or not _is_number(actual):
        return False
    return int(expected) == int(actual) and abs(float(expected) - float(actual)) <= 1e-6


def _string_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _surface_matches(element: str, ad) -> bool:
    if ad is None:
        return False
    text = (element or "").lower()
    media = (ad.media_path or "").lower()
    if "video" in text or "opening" in text or "shot" in text:
        return media.endswith((".mp4", ".mov", ".m4v", ".webm"))
    if "image" in text or "still" in text or "product image" in text:
        return media.endswith((".jpg", ".jpeg", ".png", ".gif", ".webp"))
    return True
