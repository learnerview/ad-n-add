"""Evidence reference builder.

Produces the ``evidence_refs_json`` array. Every recommendation must point at
the concrete records (deliveries, outcome reports, secondary reports, limits,
scopes, comparisons, video segments) that support it.
"""
from __future__ import annotations

from .domain import Allocation, EvidenceBundle, Status
from .ports import EvidenceCatalog


class EvidenceRefBuilder:
    def __init__(self, store: EvidenceCatalog):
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

        allocated = {(a.ad_variant_id, a.scope_id): a for a in allocations}
        rejected = self._selected_rejected(bundle, allocations)
        pending_requested = any(
            term in request.question.lower()
            for term in ("pending", "under review", "not settled", "unsettled")
        )
        for cand in bundle.candidates:
            scope = bundle.scopes_by_id.get(cand.scope_id)
            region = scope.region if scope else cand.scope_id
            allocation = allocated.get((cand.ad_id, cand.scope_id))
            if scope is not None:
                cap = (
                    f" Spend cap ${scope.max_spend_usd:g}."
                    if scope.max_spend_usd is not None
                    else ""
                )
                add(cand.scope_id, f"Eligible placement in {region}.{cap}")

            unresolved_alt = (cand.ad_id, cand.scope_id) in rejected and cand.secondary.status != Status.CONFIRMED
            if cand.primary.status == Status.CONFIRMED and (
                not unresolved_alt or (cand.ad_id, cand.scope_id) in rejected
            ):
                for oid in cand.outcome_report_ids:
                    add(
                        oid,
                        f"{cand.outcomes} qualifying {request.success_event.replace('_', ' ')} "
                        f"for {cand.ad_id} in {region}.",
                    )
            for sid in cand.secondary_report_ids:
                num = cand.context.get("secondary_numerator")
                den = cand.context.get("secondary_denominator")
                if cand.secondary.status == Status.CONFIRMED and den:
                    add(
                        sid,
                        f"{request.secondary_metric} {num} of {den} for {cand.ad_id} in "
                        f"{region} ({cand.secondary.value:.2f}%).",
                    )
                else:
                    add(
                        sid,
                        f"{request.secondary_metric} for {cand.ad_id} in "
                        f"{region} is {cand.secondary.status.value}.",
                    )

            if (
                pending_requested
                and (cand.ad_id, cand.scope_id) in rejected
                and cand.secondary.status != Status.CONFIRMED
            ):
                for did in cand.delivery_ids:
                    d = self.store.delivery_for(did)
                    if not d:
                        continue
                    add(
                        did,
                        f"{cand.ad_id} ran in {region} on {d.delivery_date}: "
                        f"${d.spend_usd:g} spent, {d.impressions} impressions, {d.clicks} clicks; "
                        f"{request.secondary_metric} is {cand.secondary.status.value}.",
                    )

            if allocation is None:
                if scope is not None and scope.max_spend_usd is not None and scope.max_spend_usd <= 0:
                    add(scope.scope_id, f"No approved spend for {region} at the cutoff.")
                continue
            for did in cand.delivery_ids:
                d = self.store.delivery_for(did)
                if not d:
                    continue
                add(
                    did,
                    f"{cand.ad_id} ran in {region} on {d.delivery_date}: "
                    f"${d.spend_usd:g} spent, {d.impressions} impressions, {d.clicks} clicks.",
                )
            scope_cap = scope.max_spend_usd if scope else None
            ad_cap = self._ad_limit_cap(cand)
            if (
                scope_cap is not None
                and allocation.allocation_usd >= scope_cap - 0.011
                and (ad_cap is None or scope_cap <= ad_cap + 0.011)
            ):
                add(
                    cand.scope_id,
                    f"Allocation reaches the {region} scope cap of ${scope_cap:g}.",
                )
            if ad_cap is not None and allocation.allocation_usd >= ad_cap - 0.011 and (
                scope_cap is None or ad_cap < scope_cap - 0.011
            ):
                for lid in cand.ad_limit_ids:
                    row = next(
                        (r for r in self.store.limits_for(cand.scope_id, cand.ad_id) if r.limit_id == lid),
                        None,
                    )
                    if row:
                        add(
                            lid,
                            f"Allocation reaches the approved ad cap for {cand.ad_id} in {region}: "
                            f"${row.max_spend_usd:g}. {row.reason}".strip(),
                        )

        for comp in comparisons:
            cid = comp.get("comparison_id")
            if cid:
                add(cid, f"Completed comparison: {_snippet(comp.get('finding', ''))}")
        for rec in creative:
            sid = rec.get("source_id")
            if sid:
                add(sid, self._creative_detail(bundle, sid, rec))
            aid = rec.get("ad_variant_id")
            if aid and not any(a.ad_variant_id == aid for a in allocations):
                add(aid, f"Creative recommendation targets {aid}: {_snippet(rec.get('proposed_change', ''))}")

        return [{"source_id": sid, "detail": detail} for sid, detail in refs.items()]

    def _creative_detail(self, bundle: EvidenceBundle, source_id: str, rec: dict) -> str:
        proposed = _snippet(rec.get("proposed_change", ""))
        for candidate in bundle.candidates:
            for delivery_id in candidate.delivery_ids:
                for segment in self.store.segments_for(delivery_id):
                    if segment.segment_report_id != source_id:
                        continue
                    start = _fmt_ms(segment.segment_start_ms)
                    end = _fmt_ms(segment.segment_end_ms)
                    return (
                        f"Creative evidence: segment {start}\u2013{end} drew "
                        f"{segment.cta_clicks} CTA clicks from "
                        f"{segment.playbacks_at_start} playbacks. Proposed: {proposed}"
                    )
        ad = self.store.ad_for(source_id) or bundle.ads_by_id.get(source_id)
        if ad is not None:
            media = (ad.media_path or "").replace("\n", ", ")
            return (
                f"Creative evidence: {ad.ad_id} copy reads \u201c{_snippet(ad.ad_copy, 120)}\u201d "
                f"with CTA {ad.cta or 'none'} and media {media or 'none'}. "
                f"Proposed: {proposed}"
            )
        return f"Creative evidence for {source_id}. Proposed: {proposed}"

    @staticmethod
    def _selected_rejected(bundle: EvidenceBundle, allocations: list[Allocation]) -> set[tuple[str, str]]:
        allocated = {(a.ad_variant_id, a.scope_id) for a in allocations}
        rejected = []
        for cand in bundle.candidates:
            if (cand.ad_id, cand.scope_id) in allocated:
                continue
            if cand.primary.status != Status.CONFIRMED:
                continue
            if cand.secondary.status == Status.CONFIRMED and cand.secondary.meets_limit is False:
                reason = "miss"
            elif cand.secondary.status in (Status.PENDING, Status.PARTIAL_WINDOW):
                reason = "pending"
            elif cand.fundable:
                reason = "cap"
            else:
                continue
            rejected.append((cand.efficiency, cand.ad_id, cand.scope_id, reason))
        rejected.sort(key=lambda item: (-item[0], item[1], item[2]))
        return {(ad_id, scope_id) for _, ad_id, scope_id, _ in rejected[:2]}

    def _ad_limit_cap(self, candidate) -> float | None:
        for lid in candidate.ad_limit_ids:
            row = next(
                (r for r in self.store.limits_for(candidate.scope_id, candidate.ad_id) if r.limit_id == lid),
                None,
            )
            if row:
                return float(row.max_spend_usd)
        return None


def _fmt_ms(milliseconds: int) -> str:
    seconds = (milliseconds or 0) / 1000.0
    minutes = int(seconds // 60)
    remainder = seconds - minutes * 60
    if abs(remainder - round(remainder)) < 1e-6:
        return f"{minutes:02d}:{int(round(remainder)):02d}"
    return f"{minutes:02d}:{remainder:04.1f}"


def _snippet(text: str, limit: int = 180) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"
