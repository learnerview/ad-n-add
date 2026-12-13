"""Question-intent parsing.

The free-text request drives which extras to emit (analyzed comparison,
proposed test, creative recommendation) and surfaces ad-specific contribution
terms. Heuristics are the offline baseline; an optional LLM can refine them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .domain import Objective, Request
from .temporal import find_test_deadline


_CONTRIB = re.compile(r"\$\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
_AD_NEAR = re.compile(r"(ad_\d+)")
_PROPOSAL = re.compile(
    r"(propos|future test|follow[\s-]?up|a\s*/\s*b|ab test|split test|controlled test|"
    r"two[\s-]arm|testable|experiment|decision rule|switch if|what would change|design a test|"
    r"design\s+(?:a|an|the)?\s*(?:[\w-]+\s+){0,5}comparison|"
    r"recommend\s+(?:a|an|the)?\s*(?:[\w-]+\s+){0,5}(?:test|comparison|experiment)|"
    r"(?:wants?|run|launch|set\s+up)\s+(?:a|an|the)?\s*(?:[\w-]+\s+){0,5}(?:test|comparison|experiment)|"
    r"have\s+(?:a\s+)?(?:settled\s+)?result|both\s+arms)",
    re.IGNORECASE,
)
_STRONG_PROPOSAL = re.compile(
    r"(a\s*/\s*b|ab test|split test|controlled test|design\s+(?:a|an|the)?\s*(?:[\w-]+\s+){0,5}comparison|"
    r"recommend\s+(?:a|an|the)?\s*(?:[\w-]+\s+){0,5}(?:test|comparison|experiment)|"
    r"(?:run|launch|set\s+up)\s+(?:a|an|the)?\s*(?:[\w-]+\s+){0,5}(?:test|comparison|experiment)|"
    r"have\s+(?:a\s+)?(?:settled\s+)?result|both\s+arms|propos|future test)",
    re.IGNORECASE,
)
_CREATIVE = re.compile(
    r"(creative|opening|image|video|copy|headline|call to action|\bcta\b|scene|frame|still|"
    r"banner|re[\s-]?edit|timestamp|caption|visual|asset|creative brief|new creative|shot|"
    r"sentence|framing|message|element|\bline\b|\bcue\b|instructions?|prompt)",
    re.IGNORECASE,
)
_ACTION = r"(?:propose|recommend|draft|write|sketch|suggest|design|rewrite|re-?edit|edit|put|move|try|run)"
_SURFACE = (
    r"(?:creative|opening|image|video|copy|headline|call[\s-]?to[\s-]?action|\bcta\b|scene|"
    r"frame|still|shot|banner|sentence|framing|message|element|\bline\b|\bcue\b|instructions?|prompt)"
)
_CREATIVE_REQUEST = re.compile(
    rf"(?:{_ACTION}[^.!?\n]{{0,80}}{_SURFACE})"
    rf"|(?:(?:decide|pick|choose|select)\s+(?:which|what)\s+{_SURFACE})"
    r"|(?:creative\s+(?:test|edit|change|recommendation|concept))"
    r"|(?:new\s+creative)"
    r"|(?:design\s+(?:a|an|the)?\s*(?:[\w-]+\s+){0,5}comparison[^.!?\n]{0,100}(?:example|cue|copy|line|message))",
    re.IGNORECASE,
)
_PRICE = re.compile(
    r"\$\s*([0-9]+(?:\.[0-9]+)?)\s*(?:of\s+media|[\s-]*per[\s-]+arm|for\s+each\s+arm|each\s+arm)",
    re.IGNORECASE,
)
_FEE = re.compile(
    r"(?:one[\s-]?time\s+fee[s]?[^0-9$]{0,20}\$?\s*([0-9]+(?:\.[0-9]+)?))"
    r"|(?:(?:one[\s-]?time\s+)?\$\s*([0-9]+(?:\.[0-9]+)?)\s+(?:setup\s+)?fee[s]?)",
    re.IGNORECASE,
)
_TEST_CONTEXT = re.compile(r"(test\s*checkout|test\s*drive|test[\s-]?mode|sandbox|exercise)", re.IGNORECASE)


@dataclass
class Intent:
    needs_creative: bool = False
    needs_proposal: bool = False
    reservation: bool = False
    explicit_contributions: dict[str, float] = field(default_factory=dict)
    per_arm_usd: Optional[float] = None
    one_time_fee_usd: Optional[float] = None
    test_deadline: Optional[str] = None
    test_deadline_kind: Optional[str] = None
    creative_keywords: list[str] = field(default_factory=list)
    mentioned_ad_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "needs_creative": self.needs_creative,
            "needs_proposal": self.needs_proposal,
            "reservation": self.reservation,
            "explicit_contributions": self.explicit_contributions,
            "per_arm_usd": self.per_arm_usd,
            "one_time_fee_usd": self.one_time_fee_usd,
            "test_deadline": self.test_deadline,
            "test_deadline_kind": self.test_deadline_kind,
        }


class IntentParser:
    def parse(self, request: Request) -> Intent:
        q = request.question
        low = q.lower()
        intent = Intent()
        intent.mentioned_ad_ids = sorted(set(re.findall(r"ad_\d+", low)))
        intent.creative_keywords = sorted({m.group(0).lower() for m in _CREATIVE.finditer(q)})

        # Creative work is requested only when the question asks us to propose,
        # recommend, draft, or edit a concrete creative surface. Bare mentions of
        # a "video" or "image" are context, not a request.
        intent.needs_creative = bool(_CREATIVE_REQUEST.search(q))

        proposal = bool(_PROPOSAL.search(q))
        if _TEST_CONTEXT.search(low) and not _STRONG_PROPOSAL.search(q):
            proposal = False
        elif "test" in low and not re.search(r"(propos|follow[\s-]?up|a\s*/\s*b|ab test|controlled|two[\s-]arm|future|design)", low):
            # A bare "test" often means the Stripe checkout or a car test drive.
            proposal = proposal and "checkout" not in low and "drive" not in low
        intent.needs_proposal = proposal

        # Reservation-style net-value requests pick one full-budget alternative.
        # The authoritative signal is a per-unit incentive cost; the word
        # "reservation" also appears in ordinary product language, so ignore it.
        if request.objective == Objective.NET_VALUE and request.incentive_cost_usd is not None:
            intent.reservation = True

        # Explicit per-ad contribution terms, e.g.
        # "$22 per qualifying unit for ad_09 and $25 for ad_11".
        if request.objective == Objective.NET_VALUE and request.outcome_value_usd is None and not intent.reservation:
            intent.explicit_contributions = self._parse_contributions(q)

        m = _PRICE.search(q)
        if m:
            intent.per_arm_usd = float(m.group(1))
        f = _FEE.search(q)
        if f:
            intent.one_time_fee_usd = float(f.group(1) or f.group(2))
        intent.test_deadline, intent.test_deadline_kind = find_test_deadline(q)
        return intent

    @staticmethod
    def _parse_contributions(question: str) -> dict[str, float]:
        results: dict[str, float] = {}
        # Walk money tokens and attach each to the nearest following ad id.
        for money in _CONTRIB.finditer(question):
            tail = question[money.end(): money.end() + 60]
            ad = _AD_NEAR.search(tail)
            if ad:
                results.setdefault(ad.group(1), float(money.group(1)))
        return results
