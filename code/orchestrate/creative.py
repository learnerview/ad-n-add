"""Creative recommendation builder.

Uses the ad catalog, copy, and video-segment engagement (reported by ``as_of``)
to recommend what to keep or test next. Timestamps and quoted lines are cited
verbatim so the recommendation is grounded. An optional vision model can add
image descriptions; without it, copy and segment metrics drive the brief.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Optional

from .domain import Allocation, EvidenceBundle, Objective
from .repositories import DataStore
from .temporal import on_or_before


@dataclass
class CreativeBuilder:
    store: DataStore
    llm: object | None = None

    def build(
        self,
        bundle: EvidenceBundle,
        intent,
        allocations: list[Allocation],
    ) -> list[dict]:
        if not intent.needs_creative:
            return []
        surface = self._surface(bundle.request.question)
        ad, scope_id = self._focus(bundle, intent, allocations, surface)
        if ad is None:
            return []
        recs: list[dict] = []
        media = (ad.media_path or "").lower()
        if surface == "video":
            rec = self._video_rec(bundle, ad.ad_id, scope_id)
        elif surface == "image":
            rec = self._image_rec(bundle, ad.ad_id, ad.media_path, ad.ad_copy, ad.cta)
        elif surface in ("copy", "delivery"):
            rec = self._copy_rec(bundle, ad.ad_id, ad.ad_copy, ad.cta)
        elif media.endswith(".mp4"):
            rec = self._video_rec(bundle, ad.ad_id, scope_id)
        elif media.endswith((".jpg", ".jpeg", ".png")):
            rec = self._image_rec(bundle, ad.ad_id, ad.media_path, ad.ad_copy, ad.cta)
        else:
            rec = self._copy_rec(bundle, ad.ad_id, ad.ad_copy, ad.cta)
        if rec:
            recs.append(rec)

        if not recs and re.search(r"(new creative|creative concept)", bundle.request.question, re.IGNORECASE) and bundle.peer_ads:
            recs.append(self._peer_rec(bundle))
        return recs

    # ---------------------------------------------------------------- context
    @staticmethod
    def _surface(question: str) -> Optional[str]:
        low = question.lower()
        if re.search(r"delivery[\s-]?(?:message|copy)", low):
            return "delivery"
        if re.search(r"(opening|shot|scene|frame|video)", low):
            return "video"
        if re.search(r"\b(still|image|photo|visual|poster)\b", low):
            return "image"
        if re.search(r"\b(sentence|copy|message|headline|cta|call to action|framing|wording)\b", low):
            return "copy"
        return None

    def _focus(
        self, bundle: EvidenceBundle, intent, allocations, surface: Optional[str] = None
    ) -> tuple[Optional[object], Optional[str]]:
        campaign_ads = {a.ad_id: a for a in bundle.campaign_ads}
        scope_ids = {s.scope_id for s in bundle.eligible_scopes}
        ranked: list[tuple[str, Optional[str]]] = [
            (a.ad_variant_id, a.scope_id) for a in sorted(allocations, key=lambda a: -a.allocation_usd)
        ]
        fundable = sorted((c for c in bundle.candidates if c.fundable), key=lambda c: -c.efficiency)
        ranked += [(c.ad_id, c.scope_id) for c in fundable]
        ranked += [(ad_id, None) for ad_id in intent.mentioned_ad_ids]
        for ad_id, scope_id in ranked:
            ad = campaign_ads.get(ad_id)
            if ad is not None and self._matches(ad, surface, scope_ids):
                return ad, scope_id
        for ad in bundle.campaign_ads:
            if self._matches(ad, surface, scope_ids):
                scope = next((c.scope_id for c in bundle.candidates if c.ad_id == ad.ad_id), None)
                return ad, scope
        if bundle.campaign_ads:
            ad = bundle.campaign_ads[0]
            scope = next((c.scope_id for c in bundle.candidates if c.ad_id == ad.ad_id), None)
            return ad, scope
        return None, None

    def _matches(self, ad, surface: Optional[str], scope_ids: set[str]) -> bool:
        deliveries = [
            d for d in self.store.delivery_by_id.values()
            if d.ad_id == ad.ad_id and (not scope_ids or d.scope_id in scope_ids)
        ]
        if not deliveries:
            return False
        if surface in (None, "copy", "delivery"):
            return True
        media = (ad.media_path or "").lower()
        if surface == "image":
            return media.endswith((".jpg", ".jpeg", ".png"))
        if surface == "video":
            if media.endswith(".mp4"):
                return True
            return any(self.store.segments_for(d.delivery_id) for d in deliveries)
        return True

    # ------------------------------------------------------------------ video
    def _video_rec(self, bundle: EvidenceBundle, ad_id: str, scope_id: Optional[str]) -> Optional[dict]:
        request = bundle.request
        delivery_ids: list[str] = []
        if scope_id:
            delivery_ids = [d.delivery_id for d in self.store.deliveries_for(scope_id, ad_id)]
        if not delivery_ids:
            for scope in bundle.eligible_scopes:
                delivery_ids.extend(d.delivery_id for d in self.store.deliveries_for(scope.scope_id, ad_id))
        segments = []
        for did in delivery_ids:
            segments.extend(s for s in self.store.segments_for(did) if on_or_before(s.reported_on, request.as_of))
        if not segments:
            return self._copy_rec(bundle, ad_id, bundle.ads_by_id[ad_id].ad_copy, bundle.ads_by_id[ad_id].cta)

        segments.sort(
            key=lambda s: (s.cta_clicks, s.cta_clicks / max(s.playbacks_at_start, 1)),
            reverse=True,
        )
        seg = segments[0]
        ref = f"{_fmt_ms(seg.segment_start_ms)}\u2013{_fmt_ms(seg.segment_end_ms)}"
        own = bundle.ads_by_id.get(ad_id)
        proposed = (
            f"Open with the {ref} segment; it drew {seg.cta_clicks} CTA clicks from "
            f"{seg.playbacks_at_start} playbacks at that point. Keep the offer and CTA fixed."
        )
        return {
            "ad_variant_id": ad_id,
            "element": "video opening",
            "reference": ref,
            "proposed_change": proposed,
            "reason": (
                f"The {ref} window carried the strongest CTA engagement in the linked delivery "
                f"({seg.cta_clicks} clicks / {seg.playbacks_at_start} playbacks)."
            ),
            "source_id": seg.segment_report_id,
        }

    # ------------------------------------------------------------------ image
    def _image_rec(self, bundle, ad_id: str, media_path: str, ad_copy: str, cta: str) -> dict:
        request = bundle.request
        desc = None
        if self.llm is not None and getattr(self.llm, "enabled", False):
            try:
                desc = self.llm.describe_image(os.path.join(self.store.dataset, media_path), request.question)
            except Exception:
                desc = None
        reference = desc or f"The {os.path.basename(media_path)} product image."
        change = (
            "Test a variant that makes the featured product the hero and keeps the current offer text; "
            f"measure {_primary_label(request)} against the {request.secondary_metric} limit."
        )
        return {
            "ad_variant_id": ad_id,
            "element": "product image",
            "reference": _snippet(reference),
            "proposed_change": change,
            "reason": f"Current copy reads: \u201c{_snippet(ad_copy, 90)}\u201d with CTA {cta or 'none'}.",
            "source_id": ad_id,
        }

    # ------------------------------------------------------------------- copy
    def _copy_rec(self, bundle, ad_id: str, ad_copy: str, cta: str) -> dict:
        request = bundle.request
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", ad_copy or "") if s.strip()]
        reference = sentences[1] if len(sentences) > 1 else (sentences[0] if sentences else "current copy")
        delivery = bool(re.search(r"delivery[\s-]?(?:message|copy)", request.question, re.IGNORECASE))
        if delivery and bundle.peer_ads:
            reference = bundle.peer_ads[0].ad_copy
        if delivery:
            element = "delivery copy"
            change = (
                "Approve a delivery-message variant that keeps the current offer and CTA but states the "
                "delivery promise in one clear sentence; test it against the current copy in the same placement."
            )
        else:
            element = "second sentence of the copy" if len(sentences) > 1 else "primary copy"
            change = (
                f"Rewrite the charge so the next step is explicit in one sentence, then test it against the "
                f"current copy while holding the audience, placement, and offer fixed."
            )
        return {
            "ad_variant_id": ad_id,
            "element": element,
            "reference": _snippet(reference, 160),
            "proposed_change": change,
            "reason": f"Keep the CTA \u201c{cta or 'current CTA'}\u201d and measure {_primary_label(request)}.",
            "source_id": ad_id,
        }

    # ------------------------------------------------------------------- peer
    def _peer_rec(self, bundle) -> dict:
        peer = bundle.peer_ads[0]
        return {
            "ad_variant_id": None,
            "element": "new creative",
            "reference": _snippet(peer.ad_copy, 140),
            "proposed_change": (
                f"Borrow the peer angle from {peer.ad_id} ({peer.brand}) as a new concept, but keep the "
                f"client offer, audience, and measurement window fixed so the comparison is fair."
            ),
            "reason": "Peer performance is only a benchmark; the reported outcome windows differ.",
            "source_id": peer.ad_id,
        }


def _primary_label(request) -> str:
    return {
        Objective.COST_PER_OUTCOME: "cost per qualifying outcome",
        Objective.MAX_CONFIRMED_OUTCOMES: "confirmed outcomes",
        Objective.NET_VALUE: "net contribution",
    }.get(request.objective, "the primary metric")


def _fmt_ms(ms: int) -> str:
    sec = round(ms / 1000.0, 1)
    minutes = int(sec // 60)
    seconds = sec - minutes * 60
    if abs(seconds - round(seconds)) < 1e-6:
        return f"{minutes:02d}:{int(round(seconds)):02d}"
    return f"{minutes:02d}:{seconds:04.1f}"


def _snippet(text: str, limit: int = 180) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"
