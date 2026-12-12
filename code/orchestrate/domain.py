"""Domain model: immutable value objects shared across the pipeline.

These types carry data only. Business rules live in services (metrics,
allocator, evidence) so this module has a single responsibility.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Status(str, Enum):
    CONFIRMED = "confirmed"
    PENDING = "pending"
    UNAVAILABLE = "unavailable"
    PARTIAL_WINDOW = "partial_window"
    PROJECTED = "projected"


class Objective(str, Enum):
    COST_PER_OUTCOME = "cost_per_outcome"
    MAX_CONFIRMED_OUTCOMES = "max_confirmed_outcomes"
    NET_VALUE = "net_value"

    @classmethod
    def parse(cls, value: str) -> "Objective":
        try:
            return cls(value.strip())
        except ValueError:
            return cls.COST_PER_OUTCOME


class Unit(str, Enum):
    USD = "USD"
    PERCENT = "percent"
    COUNT = "count"


@dataclass
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: Objective
    success_event: str
    outcome_value_usd: Optional[float]
    incentive_cost_usd: Optional[float]
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float


@dataclass
class Scope:
    scope_id: str
    case_id: str
    country: str
    region: str
    audience: str
    platform: str
    channel: str
    device: str
    os: str
    language: str
    age_band: str
    eligible: int
    max_spend_usd: Optional[float]

    @property
    def advertisable(self) -> bool:
        """Eligible for measurement/decision reporting (even at zero cap)."""
        return self.eligible == 1

    @property
    def is_eligible(self) -> bool:
        """Eligible and fundable (has non-zero spend headroom)."""
        return self.eligible == 1 and (self.max_spend_usd is None or self.max_spend_usd > 0)


@dataclass
class Ad:
    ad_id: str
    campaign_id: str
    ad_copy: str
    cta: str
    media_path: str
    ad_source: str
    brand: str

    @property
    def is_campaign_ad(self) -> bool:
        return self.ad_source == "campaign"


@dataclass
class Delivery:
    delivery_id: str
    scope_id: str
    delivery_date: str
    impressions: int
    clicks: int
    interactions: int
    video_starts: Optional[int]
    spend_usd: float
    ad_id: str


@dataclass
class OutcomeRow:
    report_id: str
    delivery_id: str
    event: str
    stage: str
    count: Optional[int]
    reported_on: str
    settles_on: Optional[str]
    measurement_definition: Optional[str]


@dataclass
class SecondaryRow:
    report_id: str
    delivery_id: str
    metric: str
    numerator: Optional[int]
    denominator: Optional[int]
    window_days: Optional[int]
    reported_on: str
    settles_on: Optional[str]


@dataclass
class AdLimitRow:
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: float
    remaining_capacity: Optional[int]
    effective_on: str
    reported_on: str
    reason: str


@dataclass
class ABTestRow:
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: str


@dataclass
class VideoSegmentRow:
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int
    reported_on: str


@dataclass
class MetricValue:
    """A single reported metric with provenance and limit status."""

    name: str
    value: Optional[float]
    unit: Unit
    status: Status
    operator: Optional[str] = None
    limit: Optional[float] = None
    meets_limit: Optional[bool] = None

    def to_dict(self) -> dict:
        d = {"name": self.name, "value": _clean(self.value), "unit": self.unit.value, "status": self.status.value}
        if self.operator is not None:
            d["operator"] = self.operator
        if self.limit is not None:
            d["limit"] = _clean(self.limit)
        if self.meets_limit is not None or (self.operator is not None and self.value is None):
            d["meets_limit"] = self.meets_limit
        return d


@dataclass
class Candidate:
    """One (ad, scope) observational candidate with computed evidence."""

    ad_id: str
    scope_id: str
    spend_usd: float
    outcomes: Optional[int]
    primary: MetricValue
    secondary: MetricValue
    cap_usd: Optional[float]
    efficiency: float
    projected_outcomes: Optional[int] = None
    projected_net_usd: Optional[float] = None
    delivery_ids: list[str] = field(default_factory=list)
    outcome_report_ids: list[str] = field(default_factory=list)
    secondary_report_ids: list[str] = field(default_factory=list)
    ad_limit_ids: list[str] = field(default_factory=list)
    context: dict = field(default_factory=dict)

    @property
    def fundable(self) -> bool:
        return (
            self.primary.status == Status.CONFIRMED
            and self.primary.value is not None
            and self.secondary.status == Status.CONFIRMED
            and self.secondary.meets_limit is True
            and (self.cap_usd is None or self.cap_usd > 0)
            and (self.outcomes or 0) > 0
            and self.spend_usd > 0
        )


@dataclass
class Allocation:
    ad_variant_id: str
    scope_id: str
    allocation_usd: float


@dataclass
class EvidenceBundle:
    request: Request
    brief_text: str
    eligible_scopes: list[Scope]
    campaign_ads: list[Ad]
    peer_ads: list[Ad]
    candidates: list[Candidate]
    scopes_by_id: dict[str, Scope]
    ads_by_id: dict[str, Ad]
    notes: list[str] = field(default_factory=list)

    def candidate_index(self) -> dict[tuple[str, str], Candidate]:
        return {(c.ad_id, c.scope_id): c for c in self.candidates}


@dataclass
class Plan:
    case_id: str
    allocations: list[Allocation]
    unallocated_budget_usd: float
    decision_metrics: list[dict]
    creative_recommendations: list[dict]
    comparisons: list[dict]
    evidence_refs: list[dict]
    rationale: str
    intent: dict = field(default_factory=dict)
    trace: dict = field(default_factory=dict)


def _clean(value):
    """Normalise numbers for the output contract (2 dp; ints stay ints)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    f = round(float(value), 2)
    return f
