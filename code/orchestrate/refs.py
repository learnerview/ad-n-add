"""Evidence reference builder.

Produces the ``evidence_refs_json`` array. Every recommendation must point at
the concrete records (deliveries, outcome reports, secondary reports, limits,
scopes, comparisons, video segments) that support it.
"""
from __future__ import annotations

from .domain import Allocation, EvidenceBundle, Status
from .repositories import DataStore


class EvidenceRefBuilder:
    def __init__(self, store: DataStore):
        self.store = store

    def build(
        self,
        bundle: EvidenceBundle,
        allocations: list[Allocation],
        comparisons: list[dict],
        creative: list[dict],
    ) -> list[dict]:
        request = bundle.request
        refs: dict[str, str] = {}

        def add(source_id: str, detail: str) -> None:
            if not source_id:
                return
            if source_id not in refs:
                refs[source_id] = detail

        add(
            request.case_id,
            f"Budget ${request.budget_usd:g}; evidence cutoff {request.as_of}; "
            f"objective {request.objective.value}; protect {request.secondary_metric} "
            f"{request.secondary_operator} {request.secondary_limit_pct:g}%.",
        )

        allocated = {(a.ad_variant_id, a.scope_id) for a in allocations}
        seen_scopes: set[str] = set()
        for cand in bundle.candidates:
            ad = bundle.ads_by_id.get(cand.ad_id)
            scope = bundle.scopes_by_id.get(cand.scope_id)
            if scope and cand.scope_id not in seen_scopes:
                seen_scopes.add(cand.scope_id)
                cap = "no fixed cap" if scope.max_spend_usd is None else f"cap ${scope.max_spend_usd:g}"
                add(cand.scope_id, f"Eligible placement in {scope.region}: {cap}.")

            for did in cand.delivery_ids:
                d = self.store.delivery_by_id.get(did)
                if not d:
                    continue
                add(
                    did,
                    f"{cand.ad_id} ran in {scope.region if scope else d.scope_id} on {d.delivery_date}: "
                    f"${d.spend_usd:g} spent, {d.impressions} impressions, {d.clicks} clicks.",
                )

            for oid in cand.outcome_report_ids:
                if cand.primary.status == Status.CONFIRMED:
                    add(
                        oid,
                        f"{cand.outcomes} qualifying {request.success_event.replace('_', ' ')} "
                        f"for {cand.ad_id} in {scope.region if scope else cand.scope_id}.",
                    )
                else:
                    add(
                        oid,
                        f"Qualifying outcome review for {cand.ad_id} in "
                        f"{scope.region if scope else cand.scope_id} is {cand.primary.status.value}.",
                    )

            for sid in cand.secondary_report_ids:
                num = cand.context.get("secondary_numerator")
                den = cand.context.get("secondary_denominator")
                if cand.secondary.status == Status.CONFIRMED and den:
                    add(
                        sid,
                        f"{request.secondary_metric} {num} of {den} for {cand.ad_id} in "
                        f"{scope.region if scope else cand.scope_id} "
                        f"({cand.secondary.value:.2f}%).",
                    )
                else:
                    add(
                        sid,
                        f"{request.secondary_metric} for {cand.ad_id} in "
                        f"{scope.region if scope else cand.scope_id} is {cand.secondary.status.value}.",
                    )

            for lid in cand.ad_limit_ids:
                row = next((r for r in self.store.limits_for(cand.scope_id, cand.ad_id) if r.limit_id == lid), None)
                if row:
                    add(lid, f"Spend cap for {cand.ad_id} in {scope.region if scope else cand.scope_id}: "
                             f"${row.max_spend_usd:g}. {row.reason}".strip())

            if (cand.ad_id, cand.scope_id) in allocated and ad:
                add(ad.ad_id, f"Creative for {ad.ad_id}: \"{_snippet(ad.ad_copy)}\" CTA: {ad.cta or 'none'}.")

        for comp in comparisons:
            cid = comp.get("comparison_id")
            if cid:
                add(cid, f"Completed comparison: {_snippet(comp.get('finding', ''))}")
        for rec in creative:
            sid = rec.get("source_id")
            if sid:
                add(sid, f"Creative evidence: {_snippet(rec.get('proposed_change', ''))}")

        return [{"source_id": sid, "detail": detail} for sid, detail in refs.items()]


def _snippet(text: str, limit: int = 180) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"
