"""Typed contracts for agent context, observations, claims, and decisions."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class EvidenceClaim:
    claim_id: str
    claim_text: str
    source_ids: list[str]
    source_type: str
    observed_value: Any = None
    relevant_dimensions: dict[str, Any] = field(default_factory=dict)
    as_of: Optional[str] = None
    supporting_calculation: Optional[str] = None
    confidence: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CreativeObservation:
    ad_id: str
    asset_id: str
    asset_type: str
    observed_elements: list[str] = field(default_factory=list)
    visible_text: list[str] = field(default_factory=list)
    objects: list[str] = field(default_factory=list)
    people_or_subjects: list[str] = field(default_factory=list)
    composition: Optional[str] = None
    background: Optional[str] = None
    dominant_visual_hierarchy: Optional[str] = None
    opening_scene: Optional[str] = None
    scene_transitions: list[str] = field(default_factory=list)
    audio_observations: Optional[str] = None
    cta: Optional[str] = None
    language: Optional[str] = None
    timestamps: list[float] = field(default_factory=list)
    relevant_facts: dict[str, Any] = field(default_factory=dict)
    confidence: Optional[float] = None
    source_reference: Optional[str] = None
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExperimentDifference:
    comparison_id: str
    arm_a: str
    arm_b: str
    changed_dimensions: list[str] = field(default_factory=list)
    held_fixed_dimensions: list[str] = field(default_factory=list)
    unknown_dimensions: list[str] = field(default_factory=list)
    randomization_status: str = "unknown"
    sample_sizes: dict[str, Optional[int]] = field(default_factory=dict)
    primary_effect: Optional[float] = None
    secondary_effect: Optional[float] = None
    confidence_interval: Optional[dict[str, float]] = None
    practical_significance: str = "unknown"
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PredictionResult:
    prediction_type: str
    predicted_value: Optional[float]
    lower_bound: Optional[float]
    upper_bound: Optional[float]
    confidence: Optional[float]
    training_cutoff: Optional[str]
    model_version: str
    feature_support: str = "unknown"
    extrapolation_warning: bool = False
    baseline_comparison: dict[str, Any] = field(default_factory=dict)
    decision_use: str = "diagnostic_only"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DecisionIssue:
    severity: str
    category: str
    affected_decision: str
    explanation: str
    evidence_refs: list[str] = field(default_factory=list)
    required_action: str = ""

    @property
    def critical(self) -> bool:
        return self.severity.lower() == "critical"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DecisionProposal:
    objective: str
    allocations: list[dict]
    unallocated_budget_usd: float
    binding_constraints: list[str] = field(default_factory=list)
    evidence_class: str = "historical"
    uncertainty_policy: str = "none"
    expected_outcomes: Optional[float] = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AgentAdvice:
    mode: str
    priorities: list[tuple[str, str]] = field(default_factory=list)
    priority_evidence: list[dict[str, Any]] = field(default_factory=list)
    deferred: list[dict[str, Any]] = field(default_factory=list)
    decision_summary: str = ""
    tools_used: list[dict[str, Any]] = field(default_factory=list)
    model_calls: int = 0
    fallback_reason: Optional[str] = None

    @property
    def deferred_keys(self) -> set[tuple[str, str]]:
        return {
            (item["ad_id"], item["scope_id"])
            for item in self.deferred
        }

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "priorities": [
                {"ad_id": ad_id, "scope_id": scope_id}
                for ad_id, scope_id in self.priorities
            ],
            "priority_evidence": self.priority_evidence,
            "deferred": self.deferred,
            "decision_summary": self.decision_summary,
            "tools_used": self.tools_used,
            "model_calls": self.model_calls,
            "fallback_reason": self.fallback_reason,
        }


@dataclass
class ValidationResult:
    case_id: str
    evidence: str = "pass"
    reasoning: str = "pass"
    decision: str = "pass"
    issues: list[str] = field(default_factory=list)
    details: list[dict] = field(default_factory=list)

    @property
    def overall(self) -> str:
        return "pass" if not self.issues else "fail"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["overall"] = self.overall
        return data


@dataclass
class EvidenceInventory:
    case_id: str
    as_of: str
    eligible_scopes: list[str] = field(default_factory=list)
    campaign_ads: list[str] = field(default_factory=list)
    peer_ads: list[str] = field(default_factory=list)
    candidates: int = 0
    comparison_ids: list[str] = field(default_factory=list)
    video_segment_delivery_ids: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExecutionContext:
    case_id: str
    request: dict
    intent: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    agents_invoked: list[dict] = field(default_factory=list)
    claims: list[dict] = field(default_factory=list)
    observations: list[dict] = field(default_factory=list)
    experiment_differences: list[dict] = field(default_factory=list)
    predictions: list[dict] = field(default_factory=list)
    decision: dict = field(default_factory=dict)
    critic_issues: list[dict] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    iterations: int = 0

    def invoke(self, agent: str, reason: str, **details: Any) -> None:
        self.agents_invoked.append({"agent": agent, "reason": reason, **details})

    def to_dict(self) -> dict:
        return asdict(self)


__all__ = [
    "AgentAdvice",
    "CreativeObservation",
    "DecisionIssue",
    "DecisionProposal",
    "EvidenceClaim",
    "EvidenceInventory",
    "ExecutionContext",
    "ExperimentDifference",
    "PredictionResult",
    "ValidationResult",
]
