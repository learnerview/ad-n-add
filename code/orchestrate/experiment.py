"""Structured experiment reconstruction and uncertainty estimates."""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass
from statistics import NormalDist
from typing import Optional

from .domain import EvidenceBundle, MetricValue, Objective
from .ports import EvidenceCatalog

_DIMENSIONS = (
    "campaign ad",
    "ad copy",
    "CTA",
    "media asset",
    "country",
    "region",
    "audience",
    "placement",
    "platform",
    "device",
    "OS",
    "language",
    "age band",
    "delivery dates",
)
_COMPROMISED = re.compile(
    r"(unlinked roster|cannot be joined|cannot clear|overlap|expansion replenished|"
    r"never used|publisher check .* still open|repeat shoppers|no cross-list|"
    r"legacy CRM|migrated draft)",
    re.IGNORECASE,
)
_RANDOMIZED = re.compile(
    r"(random|mutually exclusive arms|disjoint subjects|distinct eligible keys|"
    r"passed deduplication|established before randomization|one eligible assignment)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ExperimentAnalyzer:
    store: EvidenceCatalog
    metrics: object

    def analyse(
        self,
        bundle: EvidenceBundle,
        comparison_id: str,
        rows: list,
        arm_results: list[dict],
    ) -> dict:
        arms = [arm["arm_id"] for arm in arm_results]
        if len(arms) < 2:
            return {}
        arm_a, arm_b = arms[0], arms[1]
        a_rows = [row for row in rows if row.arm_id == arm_a]
        b_rows = [row for row in rows if row.arm_id == arm_b]
        a = self._signature(bundle, arm_a, a_rows, arm_results)
        b = self._signature(bundle, arm_b, b_rows, arm_results)

        changed = [
            dim for dim in _DIMENSIONS
            if a["known"].get(dim) and b["known"].get(dim)
            and a["values"].get(dim) != b["values"].get(dim)
        ]
        declared = self._declared_dimensions(a_rows + b_rows)
        for dim in declared:
            if dim not in changed:
                changed.append(dim)
        held = [
            dim for dim in _DIMENSIONS
            if dim not in changed
            and a["known"].get(dim) and b["known"].get(dim)
            and a["values"].get(dim) == b["values"].get(dim)
        ]
        unknown = [
            dim for dim in _DIMENSIONS
            if not a["known"].get(dim) or not b["known"].get(dim)
        ]
        assignment = " ".join(
            str(getattr(row, "assignment_method", "") or "")
            for row in a_rows + b_rows
        )
        if _COMPROMISED.search(assignment):
            randomization = "compromised"
        elif _RANDOMIZED.search(assignment):
            randomization = "randomized"
        else:
            randomization = "unknown"

        arm_metrics = {arm["arm_id"]: arm for arm in arm_results}
        primary_effect = self._primary_effect(arm_metrics[arm_a], arm_metrics[arm_b])
        secondary_effect = self._secondary_effect(arm_metrics[arm_a], arm_metrics[arm_b])
        primary_ci = self._bootstrap_primary(bundle, a_rows, b_rows, arm_a, arm_b)
        secondary_ci = self._secondary_interval(arm_metrics[arm_a], arm_metrics[arm_b])

        limitations = [
            "Completed-delivery reconstruction; not a new randomized trial.",
            "Intervals are approximate and are not a substitute for a significance test.",
        ]
        if randomization == "compromised":
            limitations.append(
                "Assignment notes report roster, audience, or reconciliation defects; "
                "the comparison is observational or compromised, not clean causal evidence."
            )
        if len(changed) > 1:
            limitations.append(
                "Multiple dimensions differ; attribute the result to the full ad variant, "
                "not to one element."
            )
        if len(arms) > 2:
            limitations.append(
                f"The comparison has {len(arms)} arms; this summary compares "
                f"{arm_a} with {arm_b}."
            )
        if primary_ci is None:
            limitations.append("Primary cost/outcome interval could not be estimated.")
        if secondary_ci is None:
            limitations.append("Secondary-rate interval could not be estimated.")

        return {
            "comparison_id": comparison_id,
            "arm_a": arm_a,
            "arm_b": arm_b,
            "changed_dimensions": changed,
            "held_fixed_dimensions": held,
            "unknown_dimensions": unknown,
            "randomization_status": randomization,
            "sample_sizes": a["sample_sizes"] | b["sample_sizes"],
            "primary_effect": primary_effect,
            "secondary_effect": secondary_effect,
            "confidence_interval": {
                key: interval
                for key, interval in (("primary", primary_ci), ("secondary", secondary_ci))
                if interval is not None
            },
            "practical_significance": (
                "interval_excludes_zero"
                if primary_ci is not None
                and (primary_ci["lower"] > 0 or primary_ci["upper"] < 0)
                else "uncertain"
            ),
            "limitations": limitations,
            "primary_metric": arm_metrics[arm_a]["primary"].get("name"),
            "secondary_metric": arm_metrics[arm_a]["secondary"].get("name"),
        }

    def _signature(self, bundle, arm_id: str, rows: list, arm_results: list[dict]) -> dict:
        result = next(arm for arm in arm_results if arm["arm_id"] == arm_id)
        ads = []
        scopes = []
        dates = []
        known = {dim: False for dim in _DIMENSIONS}
        values: dict[str, set] = {dim: set() for dim in _DIMENSIONS}
        for delivery_id in result.get("delivery_ids") or []:
            delivery = self.store.delivery_for(delivery_id)
            if delivery is None:
                continue
            ad = self.store.ad_for(delivery.ad_id)
            scope = bundle.scopes_by_id.get(delivery.scope_id)
            if ad is not None:
                ads.append(ad)
                for dim, value in (
                    ("campaign ad", ad.ad_id),
                    ("ad copy", _norm(ad.ad_copy)),
                    ("CTA", _norm(ad.cta)),
                    ("media asset", _norm(ad.media_path)),
                ):
                    if value:
                        known[dim] = True
                        values[dim].add(value)
            if scope is not None:
                scopes.append(scope)
                for dim, value in (
                    ("country", scope.country),
                    ("region", scope.region),
                    ("audience", _norm(scope.audience)),
                    ("placement", scope.channel),
                    ("platform", scope.platform),
                    ("device", scope.device),
                    ("OS", scope.os),
                    ("language", scope.language),
                    ("age band", scope.age_band),
                ):
                    if value:
                        known[dim] = True
                        values[dim].add(_norm(value))
            if delivery.delivery_date:
                known["delivery dates"] = True
                dates.append(delivery.delivery_date)
        if dates:
            values["delivery dates"].add((min(dates), max(dates)))
        return {
            "known": known,
            "values": values,
            "ads": ads,
            "scopes": scopes,
            "sample_sizes": {
                f"{arm_id}_deliveries": len(result.get("delivery_ids") or []),
                f"{arm_id}_outcomes": result.get("qualifying_outcomes"),
                f"{arm_id}_secondary_denominator": result.get("secondary_denominator"),
            },
        }

    @staticmethod
    def _declared_dimensions(rows: list) -> list[str]:
        text = " ".join(str(getattr(row, "changed_element", "") or "") for row in rows).lower()
        found: list[str] = []
        checks = (
            ("ad copy", ("copy", "sentence", "line", "language", "caption")),
            ("CTA", ("cta", "button")),
            ("media asset", ("image", "video", "attachment", "presentation", "asset")),
            ("audience", ("audience", "targeting", "cohort")),
            ("placement", ("placement", "feed")),
            ("delivery dates", ("delivery date", "day of")),
        )
        for dim, tokens in checks:
            if any(token in text for token in tokens) and dim not in found:
                found.append(dim)
        return found

    @staticmethod
    def _primary_effect(a: dict, b: dict) -> Optional[float]:
        av = (a.get("primary") or {}).get("value")
        bv = (b.get("primary") or {}).get("value")
        if not isinstance(av, (int, float)) or not isinstance(bv, (int, float)):
            return None
        return round(float(bv) - float(av), 4)

    @staticmethod
    def _secondary_effect(a: dict, b: dict) -> Optional[float]:
        av = (a.get("secondary") or {}).get("value")
        bv = (b.get("secondary") or {}).get("value")
        if not isinstance(av, (int, float)) or not isinstance(bv, (int, float)):
            return None
        return round(float(bv) - float(av), 4)

    def _bootstrap_primary(
        self, bundle, a_rows: list, b_rows: list, arm_a: str, arm_b: str
    ) -> Optional[dict]:
        request = bundle.request
        if request.objective not in (
            Objective.COST_PER_OUTCOME,
            Objective.NET_VALUE,
            Objective.MAX_CONFIRMED_OUTCOMES,
        ):
            return None
        a_units = self._delivery_units(request, a_rows)
        b_units = self._delivery_units(request, b_rows)
        if not a_units or not b_units:
            return None
        effect = self._metric_from_units(a_units, request) - self._metric_from_units(b_units, request)
        if not math.isfinite(effect):
            return None
        rng = random.Random(73)
        draws = []
        for _ in range(400):
            a_sample = [a_units[rng.randrange(len(a_units))] for _ in a_units]
            b_sample = [b_units[rng.randrange(len(b_units))] for _ in b_units]
            value = self._metric_from_units(a_sample, request) - self._metric_from_units(b_sample, request)
            if math.isfinite(value):
                draws.append(value)
        if len(draws) < 20:
            return None
        draws.sort()
        return {
            "lower": round(draws[int(0.025 * (len(draws) - 1))], 4),
            "upper": round(draws[int(0.975 * (len(draws) - 1))], 4),
            "method": "delivery_bootstrap_percentile",
            "resamples": len(draws),
            "direction": f"{arm_a} minus {arm_b}",
        }

    def _delivery_units(self, request, rows: list) -> list[tuple[float, int, Optional[float]]]:
        units = []
        for row in rows:
            delivery = self.store.delivery_for(row.delivery_id)
            if delivery is None:
                continue
            outcomes, status, _ = self.metrics.outcomes(request, [row.delivery_id])
            if status.value != "confirmed" or outcomes is None:
                continue
            contribution = request.outcome_value_usd
            units.append((float(delivery.spend_usd or 0.0), int(outcomes), contribution))
        return units

    @staticmethod
    def _metric_from_units(units: list[tuple[float, int, Optional[float]]], request) -> float:
        spend = sum(unit[0] for unit in units)
        outcomes = sum(unit[1] for unit in units)
        if request.objective == Objective.MAX_CONFIRMED_OUTCOMES:
            return float(outcomes)
        if request.objective == Objective.NET_VALUE:
            contribution = units[0][2] if units and units[0][2] is not None else None
            if contribution is None:
                return float("nan")
            return outcomes * float(contribution) - spend
        if outcomes <= 0:
            return float("nan")
        return spend / outcomes

    @staticmethod
    def _secondary_interval(a: dict, b: dict) -> Optional[dict]:
        an, ad = a.get("secondary_numerator"), a.get("secondary_denominator")
        bn, bd = b.get("secondary_numerator"), b.get("secondary_denominator")
        if not all(isinstance(value, (int, float)) and value > 0 for value in (an, ad, bn, bd)):
            return None
        p1, p2 = float(an) / float(ad), float(bn) / float(bd)
        diff = p2 - p1
        se = math.sqrt(p1 * (1 - p1) / float(ad) + p2 * (1 - p2) / float(bd))
        z = NormalDist().inv_cdf(0.975)
        return {
            "lower": round((diff - z * se) * 100.0, 4),
            "upper": round((diff + z * se) * 100.0, 4),
            "method": "normal_approximation_risk_difference",
            "direction": "arm_b_minus_arm_a_percentage_points",
        }


def _norm(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


__all__ = ["ExperimentAnalyzer"]
