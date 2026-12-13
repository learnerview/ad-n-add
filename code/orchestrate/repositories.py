"""Read-only data access layer.

The dataset lives in several SQLite files plus CSVs and markdown briefs. Joins
across files are done here, once, into an in-memory store. Every downstream
service depends on this store through narrow accessor methods, so business
logic never issues SQL or knows about file layouts (SRP + DIP).
"""
from __future__ import annotations

import csv
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Optional

from .config import Config
from .domain import (
    ABTestRow,
    Ad,
    AdLimitRow,
    Delivery,
    Objective,
    OutcomeRow,
    Request,
    Scope,
    SecondaryRow,
    VideoSegmentRow,
)
from .temporal import parse_date


def _f(value) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _i(value) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class DataStore:
    """Immutable snapshot of every supplied evidence source."""

    def __init__(self, config: Config):
        self.config = config
        self.dataset: Path = config.dataset_dir
        self.requests: list[Request] = []
        self.requests_by_case: dict[str, Request] = {}
        self.sample_case_ids: set[str] = set()
        self.scope_by_id: dict[str, Scope] = {}
        self.scopes_by_case: dict[str, list[Scope]] = defaultdict(list)
        self.ad_by_id: dict[str, Ad] = {}
        self.campaign_ads: dict[str, list[Ad]] = defaultdict(list)
        self.peer_ads: dict[str, list[Ad]] = defaultdict(list)
        self.delivery_by_id: dict[str, Delivery] = {}
        self.deliveries_by_scope_ad: dict[tuple[str, str], list[Delivery]] = defaultdict(list)
        self.deliveries_by_scope: dict[str, list[Delivery]] = defaultdict(list)
        self.deliveries_by_ad: dict[str, list[Delivery]] = defaultdict(list)
        self.outcomes_by_delivery: dict[str, list[OutcomeRow]] = defaultdict(list)
        self.outcome_by_report: dict[str, OutcomeRow] = {}
        self.secondary_by_delivery: dict[str, list[SecondaryRow]] = defaultdict(list)
        self.secondary_by_report: dict[str, SecondaryRow] = {}
        self.limits_by_scope_ad: dict[tuple[str, str], list[AdLimitRow]] = defaultdict(list)
        self.ab_rows: list[ABTestRow] = []
        self.ab_by_case: dict[str, list[ABTestRow]] = defaultdict(list)
        self.segments_by_delivery: dict[str, list[VideoSegmentRow]] = defaultdict(list)
        self.briefs_by_campaign: dict[str, str] = {}
        self.brand_by_campaign: dict[str, str] = {}
        self.delivery_scope: dict[str, str] = {}
        self.scope_case: dict[str, str] = {}
        self._load()

    # ------------------------------------------------------------------ load
    def _load(self) -> None:
        self._load_requests()
        self._load_scopes()
        self._load_ads()
        self._load_deliveries()
        self._load_outcomes()
        self._load_secondary()
        self._load_limits()
        self._load_ab_tests()
        self._load_video_segments()
        self._load_briefs()

    def _load_requests(self) -> None:
        for name, is_sample in (("marketing_requests.csv", False), ("sample_marketing_requests.csv", True)):
            path = self.dataset / name
            if not path.exists():
                continue
            with open(path, newline="", encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    req = Request(
                        case_id=row["case_id"].strip(),
                        campaign_id=row["campaign_id"].strip(),
                        question=row["question"].strip(),
                        as_of=row["as_of"].strip(),
                        decision_deadline=row["decision_deadline"].strip(),
                        budget_usd=float(row["budget_usd"]),
                        objective=Objective.parse(row["objective"]),
                        success_event=row["success_event"].strip(),
                        outcome_value_usd=_f(row["outcome_value_usd"]),
                        incentive_cost_usd=_f(row["incentive_cost_usd"]),
                        secondary_metric=row["secondary_metric"].strip(),
                        secondary_operator=row["secondary_operator"].strip(),
                        secondary_limit_pct=float(row["secondary_limit_pct"]),
                    )
                    self.requests_by_case[req.case_id] = req
                    if is_sample:
                        self.sample_case_ids.add(req.case_id)
                    else:
                        self.requests.append(req)

    def _query(self, db: str, sql: str):
        path = self.dataset / db
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            con.row_factory = sqlite3.Row
            yield from con.execute(sql)
        finally:
            con.close()

    def _load_scopes(self) -> None:
        for r in self._query("case_scopes.sqlite", "SELECT * FROM case_scopes"):
            scope = Scope(
                scope_id=r["scope_id"], case_id=r["case_id"], country=r["country"] or "",
                region=r["region"] or "", audience=r["audience"] or "", platform=r["platform"] or "",
                channel=r["channel"] or "", device=r["device"] or "", os=r["os"] or "",
                language=r["language"] or "", age_band=r["age_band"] or "",
                eligible=r["eligible"] if r["eligible"] is not None else 0,
                max_spend_usd=_f(r["max_spend_usd"]),
            )
            self.scope_by_id[scope.scope_id] = scope
            self.scopes_by_case[scope.case_id].append(scope)
            self.scope_case[scope.scope_id] = scope.case_id

    def _load_ads(self) -> None:
        for r in self._query("ads.sqlite", "SELECT * FROM ads"):
            ad = Ad(
                ad_id=r["ad_id"], campaign_id=r["campaign_id"], ad_copy=r["ad_copy"] or "",
                cta=r["cta"] or "", media_path=r["media_path"] or "", ad_source=r["ad_source"] or "",
                brand=r["brand"] or "",
            )
            self.ad_by_id[ad.ad_id] = ad
            if ad.is_campaign_ad:
                self.campaign_ads[ad.campaign_id].append(ad)
                self.brand_by_campaign.setdefault(ad.campaign_id, ad.brand)
            else:
                self.peer_ads[ad.campaign_id].append(ad)

    def _load_deliveries(self) -> None:
        for r in self._query("delivery_report.sqlite", "SELECT * FROM delivery_report"):
            d = Delivery(
                delivery_id=r["delivery_id"], scope_id=r["scope_id"], delivery_date=r["delivery_date"],
                impressions=_i(r["impressions"]) or 0, clicks=_i(r["clicks"]) or 0,
                interactions=_i(r["interactions"]) or 0, video_starts=_i(r["video_starts"]),
                spend_usd=_f(r["spend_usd"]) or 0.0, ad_id=r["ad_id"],
            )
            self.delivery_by_id[d.delivery_id] = d
            self.deliveries_by_scope_ad[(d.scope_id, d.ad_id)].append(d)
            self.deliveries_by_scope[d.scope_id].append(d)
            self.deliveries_by_ad[d.ad_id].append(d)
            self.delivery_scope[d.delivery_id] = d.scope_id

    def _load_outcomes(self) -> None:
        for r in self._query("outcome_reports.sqlite", "SELECT * FROM outcome_reports"):
            row = OutcomeRow(
                report_id=r["report_id"], delivery_id=r["delivery_id"], event=r["event"] or "",
                stage=r["stage"] or "", count=_i(r["count"]), reported_on=r["reported_on"] or "",
                settles_on=r["settles_on"], measurement_definition=r["measurement_definition"],
            )
            self.outcomes_by_delivery[row.delivery_id].append(row)
            self.outcome_by_report[row.report_id] = row

    def _load_secondary(self) -> None:
        for r in self._query("secondary_reports.sqlite", "SELECT * FROM secondary_reports"):
            row = SecondaryRow(
                report_id=r["report_id"], delivery_id=r["delivery_id"], metric=r["metric"] or "",
                numerator=_i(r["numerator"]), denominator=_i(r["denominator"]),
                window_days=_i(r["window_days"]), reported_on=r["reported_on"] or "",
                settles_on=r["settles_on"],
            )
            self.secondary_by_delivery[row.delivery_id].append(row)
            self.secondary_by_report[row.report_id] = row

    def _load_limits(self) -> None:
        for r in self._query("ad_limits.sqlite", "SELECT * FROM ad_limits"):
            row = AdLimitRow(
                limit_id=r["limit_id"], scope_id=r["scope_id"], ad_id=r["ad_id"],
                max_spend_usd=_f(r["max_spend_usd"]) or 0.0,
                remaining_capacity=_i(r["remaining_capacity"]),
                effective_on=r["effective_on"] or "", reported_on=r["reported_on"] or "",
                reason=r["reason"] or "",
            )
            self.limits_by_scope_ad[(row.scope_id, row.ad_id)].append(row)

    def _load_ab_tests(self) -> None:
        for r in self._query("ab_tests.sqlite", "SELECT * FROM ab_tests"):
            row = ABTestRow(
                comparison_id=r["comparison_id"], arm_id=r["arm_id"], delivery_id=r["delivery_id"],
                assignment_method=r["assignment_method"] or "", changed_element=r["changed_element"] or "",
                held_fixed=r["held_fixed"] or "", reported_on=r["reported_on"] or "",
            )
            self.ab_rows.append(row)
            case_id = self.scope_case.get(self.delivery_scope.get(row.delivery_id, ""), "")
            if case_id:
                self.ab_by_case[case_id].append(row)

    def _load_video_segments(self) -> None:
        for r in self._query("video_segment_metrics.sqlite", "SELECT * FROM video_segment_metrics"):
            self.segments_by_delivery[r["delivery_id"]].append(VideoSegmentRow(
                segment_report_id=r["segment_report_id"], delivery_id=r["delivery_id"],
                segment_start_ms=_i(r["segment_start_ms"]) or 0, segment_end_ms=_i(r["segment_end_ms"]) or 0,
                playbacks_at_start=_i(r["playbacks_at_start"]) or 0,
                playbacks_at_end=_i(r["playbacks_at_end"]) or 0,
                cta_clicks=_i(r["cta_clicks"]) or 0, reported_on=r["reported_on"] or "",
            ))

    def _load_briefs(self) -> None:
        folder = self.dataset / "campaign_briefs"
        if not folder.exists():
            return
        for path in sorted(folder.glob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                if "Campaign ID" in line:
                    campaign = line.replace("`", " ").split()[-1].strip()
                    if campaign.startswith("campaign_"):
                        self.briefs_by_campaign[campaign] = text
                    break

    # -------------------------------------------------------------- accessors
    def ORM(self) -> None:  # pragma: no cover - documentation only
        return None

    def scopes_for(self, case_id: str) -> list[Scope]:
        return self.scopes_by_case.get(case_id, [])

    def campaign_ad_list(self, campaign_id: str) -> list[Ad]:
        return self.campaign_ads.get(campaign_id, [])

    def peer_ad_list(self, campaign_id: str) -> list[Ad]:
        return self.peer_ads.get(campaign_id, [])

    def deliveries_for(self, scope_id: str, ad_id: str) -> list[Delivery]:
        return self.deliveries_by_scope_ad.get((scope_id, ad_id), [])

    def deliveries_for_ad(self, ad_id: str) -> list[Delivery]:
        return self.deliveries_by_ad.get(ad_id, [])

    def delivery_for(self, delivery_id: str) -> Delivery | None:
        return self.delivery_by_id.get(delivery_id)

    def ad_for(self, ad_id: str) -> Ad | None:
        return self.ad_by_id.get(ad_id)

    def outcomes_for(self, delivery_id: str) -> list[OutcomeRow]:
        return self.outcomes_by_delivery.get(delivery_id, [])

    def secondary_for(self, delivery_id: str) -> list[SecondaryRow]:
        return self.secondary_by_delivery.get(delivery_id, [])

    def limits_for(self, scope_id: str, ad_id: str) -> list[AdLimitRow]:
        return self.limits_by_scope_ad.get((scope_id, ad_id), [])

    def segments_for(self, delivery_id: str) -> list[VideoSegmentRow]:
        return self.segments_by_delivery.get(delivery_id, [])

    def ab_for(self, case_id: str) -> list[ABTestRow]:
        return self.ab_by_case.get(case_id, [])

    def brief_for(self, campaign_id: str) -> str:
        return self.briefs_by_campaign.get(campaign_id, "")

    def media_path(self, relative_path: str) -> Path:
        return self.dataset / relative_path

    def brand_for(self, campaign_id: str) -> str:
        return self.brand_by_campaign.get(campaign_id, "")

    def delivery_rank(self, delivery_id: str) -> str:
        return self.delivery_by_id[delivery_id].delivery_date if delivery_id in self.delivery_by_id else ""


def sort_deliveries_by_date(deliveries: list[Delivery]) -> list[Delivery]:
    return sorted(deliveries, key=lambda d: (parse_date(d.delivery_date) or parse_date("1900-01-01"), d.delivery_id))
