"""Evidence builder.

For one request, assemble the exact observational candidates available at the
``as_of`` cutoff: eligible scopes, campaign ads, delivery spend, qualifying
outcomes, secondary metrics, and effective spend caps. No allocation happens
here; this module only establishes facts.
"""
from __future__ import annotations

import math
import re
from typing import Optional

from .domain import Candidate, EvidenceBundle, Objective, Request
from .intent import Intent
from .metrics import MetricEngine
from .ports import EvidenceCatalog
from .temporal import on_or_before

_CONTRIB_IN_REASON = re.compile(r"contribution\s+is\s+\$([0-9]+(?:\.[0-9]+)?)\s+per\s+qualifying", re.IGNORECASE)


def contribution_from_reason(reason: str | None) -> Optional[float]:
    """Parse only an explicit per-qualifying-outcome contribution."""
    match = _CONTRIB_IN_REASON.search(reason or "")
    return float(match.group(1)) if match else None


class EvidenceBuilder:
    def __init__(self, store: EvidenceCatalog, metrics: MetricEngine):
        self.store = store
        self.metrics = metrics

    def build(self, request: Request, intent: Intent) -> EvidenceBundle:
        # Report every advertisable scope (eligible == 1), even zero-cap ones, so
        # decision_metrics mirrors the full evidence base. Fundability is enforced
        # later by Candidate.fundable.
        eligible_scopes = [s for s in self.store.scopes_for(request.case_id) if s.advertisable]
        scopes_by_id = {s.scope_id: s for s in eligible_scopes}
        campaign_ads = self.store.campaign_ad_list(request.campaign_id)
        peer_ads = self.store.peer_ad_list(request.campaign_id)

        candidates: list[Candidate] = []
        for scope in eligible_scopes:
            for ad in campaign_ads:
                deliveries = [
                    d for d in self.store.deliveries_for(scope.scope_id, ad.ad_id)
                    if on_or_before(d.delivery_date, request.as_of)
                ]
                if not deliveries:
                    continue
                candidates.append(self._build_candidate(request, intent, scope, ad, deliveries))

        return EvidenceBundle(
            request=request,
            brief_text=self.store.brief_for(request.campaign_id),
            eligible_scopes=eligible_scopes,
            campaign_ads=campaign_ads,
            peer_ads=peer_ads,
            candidates=candidates,
            scopes_by_id=scopes_by_id,
            ads_by_id={a.ad_id: a for a in campaign_ads},
        )

    # ------------------------------------------------------------------ core
    def _build_candidate(self, request, intent, scope, ad, deliveries) -> Candidate:
        delivery_ids = [d.delivery_id for d in deliveries]
        spend = sum(float(d.spend_usd or 0.0) for d in deliveries)
        outcomes, out_status, outcome_ids = self.metrics.outcomes(request, delivery_ids)
        secondary, sec_num, sec_den, sec_ids = self.metrics.secondary(request, delivery_ids)

        limit_row, cap = self._effective_cap(scope.scope_id, ad.ad_id, request.as_of, scope.max_spend_usd)
        contribution = self._contribution(request, intent, ad.ad_id, limit_row)

        primary = self.metrics.primary(request, spend, outcomes, out_status, contribution)

        projected_outcomes = None
        projected_net = None
        efficiency = 0.0
        if request.objective in (Objective.COST_PER_OUTCOME, Objective.MAX_CONFIRMED_OUTCOMES):
            efficiency = (outcomes / spend) if outcomes and spend > 0 else 0.0
        elif request.objective == Objective.NET_VALUE:
            if intent.reservation and outcomes and spend > 0 and contribution is not None:
                feasible_budget = float(request.budget_usd)
                if cap is not None:
                    feasible_budget = min(feasible_budget, float(cap))
                feasible_budget = max(0.0, feasible_budget)
                projected_outcomes = int(math.floor(feasible_budget * (outcomes / spend)))
                per_unit = contribution - (request.incentive_cost_usd or 0.0)
                projected_net = projected_outcomes * per_unit - feasible_budget
                efficiency = projected_net
            elif outcomes is not None and contribution is not None and spend > 0:
                efficiency = (outcomes * contribution - spend) / spend

        return Candidate(
            ad_id=ad.ad_id,
            scope_id=scope.scope_id,
            spend_usd=spend,
            outcomes=outcomes,
            primary=primary,
            secondary=secondary,
            cap_usd=cap,
            efficiency=efficiency,
            projected_outcomes=projected_outcomes,
            projected_net_usd=projected_net,
            delivery_ids=delivery_ids,
            outcome_report_ids=outcome_ids,
            secondary_report_ids=sec_ids,
            ad_limit_ids=[limit_row.limit_id] if limit_row else [],
            context={
                "region": scope.region,
                "audience": scope.audience,
                "secondary_numerator": sec_num,
                "secondary_denominator": sec_den,
                "contribution": contribution,
                "rejected_cap": cap == 0.0,
            },
        )

    def _effective_cap(self, scope_id, ad_id, as_of, scope_cap):
        rows = [
            r for r in self.store.limits_for(scope_id, ad_id)
            if on_or_before(r.effective_on, as_of)
            and on_or_before(r.reported_on, as_of)
            and "not approved" not in r.reason.lower()
            and "next-cycle" not in r.reason.lower()
        ]
        row = None
        if rows:
            rows.sort(key=lambda r: (r.effective_on, r.reported_on), reverse=True)
            row = rows[0]
        if row is not None and row.max_spend_usd <= 0:
            return row, 0.0
        caps = []
        if scope_cap is not None:
            caps.append(float(scope_cap))
        if row is not None:
            caps.append(float(row.max_spend_usd))
        return row, (min(caps) if caps else None)

    @staticmethod
    def _contribution(request, intent, ad_id, limit_row) -> Optional[float]:
        if request.objective != Objective.NET_VALUE:
            return None
        if intent.explicit_contributions.get(ad_id) is not None:
            return intent.explicit_contributions[ad_id]
        if request.outcome_value_usd is not None:
            return float(request.outcome_value_usd)
        if limit_row is not None:
            value = contribution_from_reason(limit_row.reason)
            if value is not None:
                return value
        return None
