"""Completed and proposed comparison construction.

Completed tests use the recorded arms and their delivery records; we never
attribute an effect to a single element unless the design isolates it. Proposed
tests state arms, what changes, what stays fixed, a decision rule, and cost /
budget fit when the request supplies prices.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .domain import Allocation, EvidenceBundle, Objective
from .evidence import contribution_from_reason
from .experiment import ExperimentAnalyzer
from .media import media_label
from .metrics import MetricEngine
from .ports import EvidenceCatalog
from .temporal import on_or_before, parse_flexible_date

_PRIMARY_LABEL = {
    Objective.COST_PER_OUTCOME: "cost per qualifying outcome",
    Objective.MAX_CONFIRMED_OUTCOMES: "number of confirmed outcomes",
    Objective.NET_VALUE: "net contribution",
}


@dataclass
class ComparisonBuilder:
    store: EvidenceCatalog
    metrics: MetricEngine

    def build(
        self,
        bundle: EvidenceBundle,
        intent,
        allocations: list[Allocation],
        unallocated: float,
        creative: list[dict],
    ) -> list[dict]:
        results: list[dict] = []
        results.extend(self._analysed(bundle, intent))
        if intent.needs_proposal:
            results.append(self._proposed(bundle, intent, allocations, unallocated, creative))
        return results

    # ------------------------------------------------------------- completed
    def _analysed(self, bundle: EvidenceBundle, intent) -> list[dict]:
        request = bundle.request
        rows = []
        for row in self.store.ab_for(request.case_id):
            delivery = self.store.delivery_for(row.delivery_id)
            if delivery is None:
                continue
            if not on_or_before(row.reported_on, request.as_of):
                continue
            if not on_or_before(delivery.delivery_date, request.as_of):
                continue
            rows.append(row)
        groups: dict[str, list] = {}
        for r in rows:
            groups.setdefault(r.comparison_id, []).append(r)

        out: list[dict] = []
        for comparison_id, group in sorted(groups.items()):
            arms = sorted({r.arm_id for r in group})
            if len(arms) < 2:
                continue
            varied = _change_elements(group)
            held = _remove_varied_overlaps(
                _held_fixed(" ".join(r.held_fixed for r in group)), varied
            )
            arm_results = []
            for arm in arms:
                delivery_ids = [r.delivery_id for r in group if r.arm_id == arm]
                arm_results.append(self._arm_result(bundle, intent, arm, delivery_ids))
            finding = self._finding(varied, arm_results)
            difference = ExperimentAnalyzer(self.store, self.metrics).analyse(
                bundle, comparison_id, group, arm_results
            )
            out.append({
                "status": "analyzed",
                "comparison_id": comparison_id,
                "arms": arms,
                "varied": varied,
                "held_fixed": held,
                "finding": finding,
                "arm_results": arm_results,
                "experiment_difference": difference,
            })
        return out

    def _arm_result(
        self, bundle: EvidenceBundle, intent, arm_id: str, delivery_ids: list[str]
    ) -> dict:
        request = bundle.request
        delivery_ids = sorted(
            (
                delivery_id for delivery_id in delivery_ids
                if (delivery := self.store.delivery_for(delivery_id)) is not None
                and on_or_before(delivery.delivery_date, request.as_of)
            ),
            key=lambda d: (
                self.store.delivery_for(d).delivery_date if self.store.delivery_for(d) else "",
                d,
            ),
        )
        spend = sum(
            float(delivery.spend_usd)
            for delivery in (self.store.delivery_for(d) for d in delivery_ids)
            if delivery is not None
        )
        outcomes, status, _ = self.metrics.outcomes(request, delivery_ids)
        contribution = self._arm_contribution(bundle, intent, delivery_ids)
        primary = self.metrics.primary(request, spend, outcomes, status, contribution)
        secondary, num, den, _ = self.metrics.secondary(request, delivery_ids)
        label = self._arm_label(delivery_ids, arm_id)
        return {
            "arm_id": arm_id,
            "label": label,
            "delivery_ids": delivery_ids,
            "spend_usd": round(spend, 2),
            "qualifying_outcomes": outcomes,
            "primary": primary.to_dict(),
            "secondary": secondary.to_dict(),
            "secondary_numerator": num,
            "secondary_denominator": den,
        }

    def _arm_contribution(self, bundle: EvidenceBundle, intent, delivery_ids: list[str]):
        request = bundle.request
        if request.objective != Objective.NET_VALUE:
            return None
        deliveries = [
            delivery
            for delivery in (self.store.delivery_for(did) for did in delivery_ids)
            if delivery is not None
        ]
        ad_ids = sorted({delivery.ad_id for delivery in deliveries})
        if len(ad_ids) == 1 and intent.explicit_contributions.get(ad_ids[0]) is not None:
            return float(intent.explicit_contributions[ad_ids[0]])
        if request.outcome_value_usd is not None:
            return request.outcome_value_usd

        values: set[float] = set()
        for scope_ad in sorted({(d.scope_id, d.ad_id) for d in deliveries}):
            rows = [
                row
                for row in self.store.limits_for(*scope_ad)
                if on_or_before(row.effective_on, request.as_of)
                and on_or_before(row.reported_on, request.as_of)
                and "not approved" not in (row.reason or "").lower()
                and "next-cycle" not in (row.reason or "").lower()
            ]
            rows.sort(
                key=lambda row: (row.effective_on, row.reported_on), reverse=True
            )
            if rows:
                value = contribution_from_reason(rows[0].reason)
                if value is not None:
                    values.add(value)
        return values.pop() if len(values) == 1 else None

    def _arm_label(self, delivery_ids: list[str], arm_id: str) -> str:
        labels: set[str] = set()
        for did in delivery_ids:
            d = self.store.delivery_for(did)
            ad = self.store.ad_for(d.ad_id) if d else None
            if ad and ad.media_path:
                labels.add(media_label(ad.media_path))
        if "video and image" in labels:
            return f"{arm_id} (video and image)"
        if "video" in labels:
            return f"{arm_id} (video)"
        if "image" in labels:
            return f"{arm_id} (image)"
        return f"{arm_id} (text)"

    def _finding(self, varied: list[str], arm_results: list[dict]) -> str:
        parts = []
        for arm in arm_results:
            p = arm["primary"]
            s = arm["secondary"]
            if arm["qualifying_outcomes"] is None:
                chunk = (
                    f"{arm['label']} has no confirmed primary total on "
                    f"${arm['spend_usd']:g} spend ({p.get('status')})"
                )
            else:
                chunk = (
                    f"{arm['label']} produced {arm['qualifying_outcomes']} qualifying "
                    f"outcomes on ${arm['spend_usd']:g} spend"
                )
            if len(arm.get("delivery_ids") or []) > 1:
                chunk += f" (pooled {', '.join(arm['delivery_ids'])})"
            if p.get("value") is not None and p.get("name") == "cost_per_outcome":
                chunk += f" (${p['value']:.2f} each)"
            elif p.get("value") is not None and p.get("name") == "net_value":
                chunk += f" (net contribution ${p['value']:.2f})"
            if s.get("value") is not None:
                verdict = "meets" if s.get("meets_limit") else "misses"
                chunk += f"; {s['name']} {s['value']:.2f}% ({arm['secondary_numerator']}/{arm['secondary_denominator']}) {verdict} the {s.get('operator','<=')} {s.get('limit')}% limit"
            else:
                chunk += f"; {s['name']} is {s.get('status')}"
            parts.append(chunk)
        if len(varied) == 1:
            lead = f"The test varied {varied[0]}. "
        elif varied:
            lead = f"The test varied {', '.join(varied[:-1])} and {varied[-1]}. "
        else:
            lead = ""
        if "presentation" in varied and len(varied) > 1:
            lead += "The result compares the full ads, not one isolated element. "
        compliant = [a for a in arm_results if a["secondary"].get("meets_limit") is True and a["primary"].get("value") is not None]
        best = ""
        if compliant:
            name = compliant[0]["primary"].get("name")
            if name == "cost_per_outcome":
                compliant.sort(key=lambda a: a["primary"]["value"])
            else:
                compliant.sort(key=lambda a: a["primary"]["value"], reverse=True)
            best = f" Best compliant arm: {compliant[0]['label']}."
        return lead + "; ".join(parts) + "." + best

    # -------------------------------------------------------------- proposed
    def _proposed(self, bundle, intent, allocations, unallocated, creative) -> dict:
        request = bundle.request
        creative_target = (
            creative[0].get("ad_variant_id") if creative else None
        )
        ad_id = (
            creative_target
            if creative_target in bundle.ads_by_id
            else self._focus_ad(bundle, allocations)
        )
        element = (creative[0].get("element") if creative else None)
        if not element:
            element = self._default_element(bundle, ad_id)
        noun = _surface_noun(element)
        arms = [f"Current {ad_id} {noun}", f"{ad_id} with a revised {element}"]
        held = ["audience", "placement", "offer", "delivery dates"]
        for keep in ("copy", "CTA", "caption"):
            if keep.lower() not in element.lower() and keep.lower() != noun:
                held.append(keep)
        primary_label = _PRIMARY_LABEL.get(request.objective, request.objective.value)
        rule = (
            f"Switch if the edit lowers {primary_label} and {request.secondary_metric} stays "
            f"{request.secondary_operator} {request.secondary_limit_pct:g}% after both arms settle."
            if request.objective != Objective.MAX_CONFIRMED_OUTCOMES
            else f"Switch if the edit raises confirmed outcomes and {request.secondary_metric} stays "
                 f"{request.secondary_operator} {request.secondary_limit_pct:g}% after both arms settle."
        )
        proposed = {
            "status": "proposed",
            "comparison_id": None,
            "arms": arms,
            "varied": [element],
            "held_fixed": held,
            "decision_rule": rule,
        }
        if intent.per_arm_usd is not None:
            fee = intent.one_time_fee_usd or 0.0
            estimated = round(2 * intent.per_arm_usd + fee, 2)
            proposed["estimated_cost_usd"] = estimated
            proposed["available_for_test_usd"] = round(unallocated, 2)
            proposed["fits_budget"] = estimated <= unallocated + 1e-9
        if intent.test_deadline:
            self._add_timing(proposed, bundle, intent, ad_id)
        return proposed

    def _add_timing(self, proposed: dict, bundle, intent, ad_id: str) -> None:
        request = bundle.request
        as_of = parse_flexible_date(request.as_of)
        test_date = parse_flexible_date(
            intent.test_deadline, default_year=as_of.year if as_of else None
        )
        proposed["test_deadline"] = intent.test_deadline
        proposed["test_deadline_kind"] = intent.test_deadline_kind
        if intent.test_deadline_kind != "result":
            decision_date = parse_flexible_date(request.decision_deadline)
            fits = bool(
                as_of is not None
                and test_date is not None
                and decision_date is not None
                and as_of <= test_date <= decision_date
            )
            proposed["fits_deadline"] = fits
            proposed["timing_feasible"] = fits
            proposed["timing_status"] = "start_feasible" if fits else "start_infeasible"
            proposed["timing_note"] = (
                "The request names a test-start date, not a result or reporting date."
                if fits
                else "The test-start date falls outside the request's cutoff-to-decision window."
            )
            return
        proposed["delivery_duration_days"] = None
        proposed["delivery_duration_status"] = "unknown"
        proposed["required_delivery_days"] = None
        windows = self._reporting_windows(bundle, ad_id, request)
        if as_of is None or test_date is None:
            proposed["timing_status"] = "unknown"
            proposed["timing_note"] = (
                "The result date could not be normalized, and future delivery duration "
                "cannot be estimated from the available request data."
            )
            return
        if not windows:
            proposed["timing_status"] = "unknown"
            proposed["timing_note"] = (
                "No settled reporting-window length is available for the target metric, "
                "and future delivery duration cannot be estimated from the available data."
            )
            return
        if len(windows) > 1:
            proposed["timing_status"] = "unknown"
            proposed["timing_note"] = (
                "The target deliveries use different reporting windows, and future delivery "
                "duration cannot be estimated; overall timing is unresolved."
            )
            return
        days = next(iter(windows))
        available_days = (test_date - as_of).days
        proposed["required_reporting_days"] = days
        proposed["available_days_before_result"] = available_days
        if available_days < days:
            proposed["fits_deadline"] = False
            proposed["timing_status"] = "infeasible"
            proposed["timing_note"] = (
                f"Even with zero delivery days, only {available_days} days are available "
                f"before the result date and the target metric needs {days} reporting days "
                "after final delivery. Future delivery duration is unknown."
            )
        else:
            proposed["timing_status"] = "unknown"
            proposed["timing_note"] = (
                f"The target metric needs {days} reporting days after final delivery, but "
                "the request does not specify a test sample size or pacing and the dataset "
                "cannot estimate future delivery duration. Confirm both delivery and "
                "reporting time before committing to this result date."
            )

    def _reporting_windows(self, bundle, ad_id: str, request) -> set[int]:
        windows: set[int] = set()
        for scope in bundle.eligible_scopes:
            for delivery in self.store.deliveries_for(scope.scope_id, ad_id):
                if not on_or_before(delivery.delivery_date, request.as_of):
                    continue
                rows = [
                    row for row in self.store.secondary_for(delivery.delivery_id)
                    if row.metric == request.secondary_metric
                    and on_or_before(row.reported_on, request.as_of)
                ]
                rows.sort(key=lambda row: row.reported_on, reverse=True)
                if rows and rows[0].window_days:
                    windows.add(int(rows[0].window_days))
        return windows

    @staticmethod
    def _default_element(bundle, ad_id: str) -> str:
        label = media_label(bundle.ads_by_id[ad_id].media_path) if ad_id in bundle.ads_by_id else "text"
        if label == "video":
            return "video opening"
        if label == "image":
            return "product image"
        if label == "video and image":
            return "video opening"
        return "primary copy"

    def _focus_ad(self, bundle, allocations) -> str:
        if allocations:
            return max(allocations, key=lambda a: a.allocation_usd).ad_variant_id
        fundable = [c for c in bundle.candidates if c.fundable]
        if fundable:
            return max(fundable, key=lambda c: c.efficiency).ad_id
        if bundle.campaign_ads:
            return bundle.campaign_ads[0].ad_id
        return "ad_unknown"


def _surface_noun(element: str) -> str:
    text = (element or "").lower()
    if "video" in text or "opening" in text or "shot" in text:
        return "video"
    if "image" in text or "still" in text:
        return "image"
    if "copy" in text or "sentence" in text or "delivery" in text or "message" in text:
        return "copy"
    return "creative"


def _change_elements(group: list) -> list[str]:
    """Extract the recorded change from the AB rows, not incidental copy.

    ``changed_element`` also describes the control creative, its caption, and
    its CTA. Those setup details are context; only the explicit change cue
    belongs in ``varied``. If a design changes more than one thing, list each
    so the finding can avoid giving one element sole credit.
    """
    text = " ".join((r.changed_element or "") for r in group)
    low = text.lower()
    out: list[str] = []
    if re.search(r"primary ad copy language from\s+.*?\s+to\s+", low):
        out.append("ad copy language")
    if "attachment changed from video to text" in low:
        out.append("video attached versus text only")
    if "product image changed" in low:
        if "flavor" in low:
            out.append("flavor")
        if "composition" in low or "cup" in low:
            out.append("composition")
        if not any(x in out for x in ("flavor", "composition")):
            out.append("product image")
    if "cta changed" in low:
        out.append("CTA label")
    if "added an opening line to the existing ad copy" in low:
        out.append("opening line")
    if re.search(r"the caption adds .*? before the original first sentence", low):
        out.append("opening line")
    if "two captions are written in different languages" in low:
        out.append("caption language")
    if "different advertised pdf edition and destination" in low:
        out.extend(["advertised PDF edition", "destination"])
    if "planned comparison changed the presentation" in low:
        out.append("presentation")
        if "cta difference" in low:
            out.append("CTA label")
    if not out:
        out.append("creative element")
    return list(dict.fromkeys(out))


def _held_fixed(held: str) -> list[str]:
    text = (held or "").lower()
    out: list[str] = []
    checks = [
        ("audience", ("audience", "qualifying cohort")),
        ("placement", ("placement",)),
        ("copy", ("original body copy", "same copy", "copy structure")),
        ("caption", ("caption",)),
        ("CTA", ("cta", "button", "cta label")),
        ("offer", ("offer",)),
        ("spend", ("spend", "budget")),
        ("delivery dates", ("delivery dates", "delivery window")),
        ("platform", ("platform",)),
        ("market", ("market",)),
        ("channel", ("channel",)),
        ("destination", ("destination",)),
        ("media", ("media", "asset")),
    ]
    for label, keys in checks:
        if any(k in text for k in keys):
            out.append(label)
    return out or ["audience", "placement", "offer"]


def _remove_varied_overlaps(held: list[str], varied: list[str]) -> list[str]:
    aliases = {
        "CTA label": ("CTA",),
        "opening line": ("copy", "caption"),
        "copy": ("copy", "caption"),
        "caption": ("caption", "copy"),
        "caption language": ("caption", "copy"),
        "ad copy language": ("copy",),
        "video opening": ("media", "video"),
        "opening shot": ("media", "video"),
        "product image": ("media", "image"),
        "offer": ("offer",),
        "destination": ("destination",),
    }
    drop = {item for label in varied for item in aliases.get(label, ())}
    return [label for label in held if label not in drop]
