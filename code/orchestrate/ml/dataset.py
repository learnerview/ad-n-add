"""Build a cutoff-safe delivery-level modelling dataset.

The unit of observation is a campaign delivery: one ad, one scope, one
delivery date. Features are taken from the request, scope, ad, delivery,
A/B assignment, and video segments. Labels are the latest non-null report
visible on or before the request's ``as_of`` date.

Important limitation: this dataset supports predictive modelling of observed
delivery outcomes. It does not identify incremental or causal spend effects,
because the supplied data has almost no within-cell spend variation.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

REQUEST_FILENAME = "marketing_requests.csv"
SAMPLE_REQUEST_FILENAME = "sample_marketing_requests.csv"

REQUIRED_TABLES = (
    "ads",
    "case_scopes",
    "delivery_report",
    "outcome_reports",
    "secondary_reports",
    "ad_limits",
    "ab_tests",
    "video_segment_metrics",
)


def _read_sqlite(dataset_dir: Path, table: str) -> pd.DataFrame:
    path = dataset_dir / f"{table}.sqlite"
    if not path.exists():
        raise FileNotFoundError(f"missing dataset table: {path}")
    with sqlite3.connect(path) as conn:
        return pd.read_sql_query(f'SELECT * FROM "{table}"', conn)


def _read_requests(dataset_dir: Path, include_samples: bool) -> pd.DataFrame:
    paths = [dataset_dir / REQUEST_FILENAME]
    if include_samples:
        paths.append(dataset_dir / SAMPLE_REQUEST_FILENAME)
    frames = []
    for path in paths:
        if not path.exists():
            raise FileNotFoundError(f"missing request file: {path}")
        frame = pd.read_csv(path, encoding="utf-8-sig")
        frame["request_source"] = "sample" if "sample" in path.name else "scored"
        frames.append(frame)
    requests = pd.concat(frames, ignore_index=True)
    if requests["case_id"].duplicated().any():
        raise ValueError("duplicate case_id across request files")
    for column in ("as_of", "decision_deadline"):
        requests[column] = pd.to_datetime(requests[column], errors="coerce")
    numeric = (
        "budget_usd",
        "outcome_value_usd",
        "incentive_cost_usd",
        "secondary_limit_pct",
    )
    for column in numeric:
        requests[column] = pd.to_numeric(requests[column], errors="coerce")
    return requests


def _latest_before(
    frame: pd.DataFrame,
    *,
    date_column: str,
    cutoff_column: str,
    sort_columns: Iterable[str],
    subset: Iterable[str],
    non_null_column: str | None = None,
) -> pd.DataFrame:
    """Return one row per subset key, using reports visible by the cutoff."""
    work = frame.copy()
    work = work[work[date_column] <= work[cutoff_column]]
    if work.empty:
        return work
    if non_null_column is not None:
        work = work[work[non_null_column].notna()]
    sort_list = list(sort_columns)
    work = work.sort_values(sort_list, kind="mergesort")
    return work.drop_duplicates(subset=list(subset), keep="last")


def _media_kind(paths: str | float | None) -> str:
    if not isinstance(paths, str) or not paths.strip():
        return "none"
    extensions = {
        segment.rsplit(".", 1)[-1].lower()
        for segment in paths.split("\n")
        if "." in segment
    }
    if extensions & {"mp4", "mov", "m4v", "webm"} and extensions & {
        "jpg",
        "jpeg",
        "png",
        "gif",
        "webp",
    }:
        return "mixed"
    if extensions & {"mp4", "mov", "m4v", "webm"}:
        return "video"
    if extensions & {"jpg", "jpeg", "png", "gif", "webp"}:
        return "image"
    return "other"


def _secondary_meets_limit(
    rate_pct: pd.Series, operator: pd.Series, limit_pct: pd.Series
) -> pd.Series:
    passes = pd.Series(np.nan, index=rate_pct.index, dtype="float64")
    valid = rate_pct.notna() & limit_pct.notna()
    op = operator.astype("string").str.strip()
    passes.loc[valid & op.eq("<=")] = (
        rate_pct.loc[valid & op.eq("<=")]
        <= limit_pct.loc[valid & op.eq("<=")]
    ).astype(float)
    passes.loc[valid & op.eq("<")] = (
        rate_pct.loc[valid & op.eq("<")] < limit_pct.loc[valid & op.eq("<")]
    ).astype(float)
    passes.loc[valid & op.eq(">=")] = (
        rate_pct.loc[valid & op.eq(">=")]
        >= limit_pct.loc[valid & op.eq(">=")]
    ).astype(float)
    passes.loc[valid & op.eq(">")] = (
        rate_pct.loc[valid & op.eq(">")] > limit_pct.loc[valid & op.eq(">")]
    ).astype(float)
    return passes


def _build_outcomes(
    requests: pd.DataFrame,
    outcomes: pd.DataFrame,
    delivery_cases: pd.DataFrame,
) -> pd.DataFrame:
    work = outcomes[outcomes["stage"].eq("outcome")].copy()
    work["reported_on"] = pd.to_datetime(work["reported_on"], errors="coerce")
    work["count"] = pd.to_numeric(work["count"], errors="coerce")
    work = work.merge(delivery_cases, on="delivery_id", how="inner")
    label_map = requests[["case_id", "success_event", "as_of"]]
    work = work.merge(label_map, on="case_id", how="inner")
    work = work[work["event"].eq(work["success_event"])]
    work = work.rename(columns={"as_of": "cutoff"})
    latest = _latest_before(
        work,
        date_column="reported_on",
        cutoff_column="cutoff",
        sort_columns=("reported_on", "report_id"),
        subset=("delivery_id",),
        non_null_column="count",
    )
    if latest.empty:
        return pd.DataFrame(
            columns=[
                "delivery_id",
                "label_outcome_count",
                "label_outcome_reported_on",
                "label_outcome_settles_on",
                "label_outcome_definition",
            ]
        )
    return latest[
        [
            "delivery_id",
            "count",
            "reported_on",
            "settles_on",
            "measurement_definition",
        ]
    ].rename(
        columns={
            "count": "label_outcome_count",
            "reported_on": "label_outcome_reported_on",
            "settles_on": "label_outcome_settles_on",
            "measurement_definition": "label_outcome_definition",
        }
    )


def _build_secondary(
    requests: pd.DataFrame,
    secondary: pd.DataFrame,
    delivery_cases: pd.DataFrame,
) -> pd.DataFrame:
    work = secondary.copy()
    work["reported_on"] = pd.to_datetime(work["reported_on"], errors="coerce")
    for column in ("numerator", "denominator", "window_days"):
        work[column] = pd.to_numeric(work[column], errors="coerce")
    work = work.merge(delivery_cases, on="delivery_id", how="inner")
    metric_map = requests[
        [
            "case_id",
            "secondary_metric",
            "secondary_operator",
            "secondary_limit_pct",
            "as_of",
        ]
    ]
    work = work.merge(metric_map, on="case_id", how="inner")
    work = work[work["metric"].eq(work["secondary_metric"])]
    work = work.rename(columns={"as_of": "cutoff"})
    work = work[work["denominator"].fillna(0) > 0]
    latest = _latest_before(
        work,
        date_column="reported_on",
        cutoff_column="cutoff",
        sort_columns=("reported_on", "report_id"),
        subset=("delivery_id",),
        non_null_column="numerator",
    )
    if latest.empty:
        return pd.DataFrame(
            columns=[
                "delivery_id",
                "label_secondary_rate_pct",
                "label_secondary_meets_limit",
                "label_secondary_reported_on",
                "label_secondary_window_days",
                "label_secondary_numerator",
                "label_secondary_denominator",
            ]
        )
    latest = latest.copy()
    latest["label_secondary_rate_pct"] = (
        100.0 * latest["numerator"] / latest["denominator"]
    )
    latest["label_secondary_meets_limit"] = _secondary_meets_limit(
        latest["label_secondary_rate_pct"],
        latest["secondary_operator"],
        latest["secondary_limit_pct"],
    )
    return latest[
        [
            "delivery_id",
            "label_secondary_rate_pct",
            "label_secondary_meets_limit",
            "reported_on",
            "window_days",
            "numerator",
            "denominator",
        ]
    ].rename(
        columns={
            "reported_on": "label_secondary_reported_on",
            "window_days": "label_secondary_window_days",
            "numerator": "label_secondary_numerator",
            "denominator": "label_secondary_denominator",
        }
    )

def _build_limits(limits: pd.DataFrame) -> pd.DataFrame:
    work = limits.copy()
    work["effective_on"] = pd.to_datetime(work["effective_on"], errors="coerce")
    work["reported_on"] = pd.to_datetime(work["reported_on"], errors="coerce")
    work["max_spend_usd"] = pd.to_numeric(work["max_spend_usd"], errors="coerce")
    work = work.sort_values(
        ["scope_id", "ad_id", "effective_on", "reported_on", "limit_id"],
        kind="mergesort",
    )
    return work.drop_duplicates(subset=["scope_id", "ad_id"], keep="last")[
        ["scope_id", "ad_id", "max_spend_usd", "effective_on", "reported_on", "reason"]
    ].rename(
        columns={
            "max_spend_usd": "ad_cap_usd",
            "effective_on": "ad_cap_effective_on",
            "reported_on": "ad_cap_reported_on",
            "reason": "ad_cap_reason",
        }
    )


def _build_ab(ab_tests: pd.DataFrame) -> pd.DataFrame:
    work = ab_tests.copy()
    work["reported_on"] = pd.to_datetime(work["reported_on"], errors="coerce")
    grouped = (
        work.groupby("delivery_id", as_index=False)
        .agg(
            ab_comparison_id=("comparison_id", "first"),
            ab_changed_element=("changed_element", "first"),
            ab_assignment_method=("assignment_method", "first"),
            ab_reported_on=("reported_on", "max"),
        )
    )
    grouped["has_ab"] = 1
    return grouped


def _build_video(video: pd.DataFrame) -> pd.DataFrame:
    work = video.copy()
    work["reported_on"] = pd.to_datetime(work["reported_on"], errors="coerce")
    work = work.sort_values(["reported_on", "segment_report_id"], kind="mergesort")
    work = work.drop_duplicates(
        subset=["delivery_id", "segment_start_ms", "segment_end_ms"], keep="last"
    )
    grouped = (
        work.groupby("delivery_id", as_index=False)
        .agg(
            video_segment_count=("segment_report_id", "size"),
            video_segment_cta_clicks=("cta_clicks", lambda values: values.fillna(0).sum()),
            video_segment_playbacks=("playbacks_at_start", "max"),
            video_segment_completions=("playbacks_at_end", "min"),
            video_reported_on=("reported_on", "max"),
        )
    )
    grouped["has_video_segments"] = 1
    return grouped


def build_training_frame(
    dataset_dir: str | Path = "dataset", *, include_samples: bool = False
) -> pd.DataFrame:
    """Return one row per cutoff-visible campaign delivery.

    Rows are not filtered to eligible scopes so that callers can inspect the
    full eligible/ineligible distribution. ``eligible`` is retained as a
    feature and as a filter for model training.
    """
    root = Path(dataset_dir)
    requests = _read_requests(root, include_samples=include_samples)
    tables = {name: _read_sqlite(root, name) for name in REQUIRED_TABLES}

    requests = requests.reset_index(drop=True)
    request_columns = [
        "case_id",
        "campaign_id",
        "as_of",
        "decision_deadline",
        "budget_usd",
        "objective",
        "success_event",
        "outcome_value_usd",
        "incentive_cost_usd",
        "secondary_metric",
        "secondary_operator",
        "secondary_limit_pct",
        "request_source",
    ]
    requests = requests[request_columns]

    scopes = tables["case_scopes"].copy()
    scopes = scopes[scopes["case_id"].notna()]
    scopes = scopes.merge(requests, on="case_id", how="inner")

    deliveries = tables["delivery_report"].copy()
    deliveries["delivery_date"] = pd.to_datetime(
        deliveries["delivery_date"], errors="coerce"
    )
    deliveries = deliveries.merge(scopes, on="scope_id", how="inner")
    deliveries = deliveries[deliveries["delivery_date"] <= deliveries["as_of"]]
    if deliveries.empty:
        return pd.DataFrame()

    ads = tables["ads"].copy()
    ads = ads[ads["ad_source"].eq("campaign")]
    deliveries = deliveries.merge(
        ads, on="ad_id", how="inner", suffixes=("", "_ad")
    )
    deliveries = deliveries[deliveries["campaign_id"].eq(deliveries["campaign_id_ad"])]
    deliveries = deliveries.drop(columns=["campaign_id_ad"])

    limits = _build_limits(tables["ad_limits"])
    scope_cutoff = deliveries.drop_duplicates("scope_id").set_index("scope_id")["as_of"]
    limit_cutoff = limits["scope_id"].map(scope_cutoff)
    limits = limits[
        (limits["ad_cap_reported_on"] <= limit_cutoff)
        & (limits["ad_cap_effective_on"] <= limit_cutoff)
    ]
    deliveries = deliveries.merge(limits, on=("scope_id", "ad_id"), how="left")

    delivery_columns = [
        "delivery_id",
        "scope_id",
        "ad_id",
        "campaign_id",
        "case_id",
        "as_of",
        "delivery_date",
        "impressions",
        "clicks",
        "interactions",
        "video_starts",
        "spend_usd",
        "ad_copy",
        "cta",
        "media_path",
        "brand",
        "objective",
        "success_event",
        "outcome_value_usd",
        "incentive_cost_usd",
        "secondary_metric",
        "secondary_operator",
        "secondary_limit_pct",
        "budget_usd",
        "decision_deadline",
        "request_source",
        "country",
        "region",
        "audience",
        "platform",
        "channel",
        "device",
        "os",
        "language",
        "age_band",
        "eligible",
        "max_spend_usd",
        "ad_cap_usd",
        "ad_cap_effective_on",
        "ad_cap_reported_on",
        "ad_cap_reason",
    ]
    frame = deliveries[delivery_columns].copy()

    delivery_cases = frame[["delivery_id", "case_id"]].drop_duplicates("delivery_id")
    outcomes = _build_outcomes(
        requests, tables["outcome_reports"], delivery_cases
    )
    frame = frame.merge(outcomes, on="delivery_id", how="left")
    secondary = _build_secondary(
        requests, tables["secondary_reports"], delivery_cases
    )
    frame = frame.merge(secondary, on="delivery_id", how="left")
    frame = frame.merge(_build_ab(tables["ab_tests"]), on="delivery_id", how="left")
    frame = frame.merge(_build_video(tables["video_segment_metrics"]), on="delivery_id", how="left")
    frame["has_video_segments"] = frame["has_video_segments"].fillna(0).astype(int)
    frame["has_ab"] = frame["has_ab"].fillna(0).astype(int)
    frame["is_sample"] = frame["request_source"].eq("sample").astype(int)
    frame["is_eligible"] = frame["eligible"].fillna(0).astype(int)

    frame["impressions"] = pd.to_numeric(frame["impressions"], errors="coerce").fillna(0)
    frame["clicks"] = pd.to_numeric(frame["clicks"], errors="coerce").fillna(0)
    frame["interactions"] = pd.to_numeric(frame["interactions"], errors="coerce")
    frame["video_starts"] = pd.to_numeric(frame["video_starts"], errors="coerce")
    frame["spend_usd"] = pd.to_numeric(frame["spend_usd"], errors="coerce").fillna(0)
    frame["scope_cap_usd"] = pd.to_numeric(frame["max_spend_usd"], errors="coerce")
    frame["ad_cap_usd"] = pd.to_numeric(frame["ad_cap_usd"], errors="coerce")

    cap_candidates = frame[["scope_cap_usd", "ad_cap_usd"]].copy()
    cap_candidates["scope_cap_usd"] = cap_candidates["scope_cap_usd"].fillna(np.inf)
    cap_candidates["ad_cap_usd"] = cap_candidates["ad_cap_usd"].fillna(np.inf)
    effective_cap = cap_candidates.min(axis=1).replace(np.inf, np.nan)
    frame["effective_cap_usd"] = effective_cap

    frame["ctr"] = np.where(
        frame["impressions"] > 0, frame["clicks"] / frame["impressions"], np.nan
    )
    frame["cpc"] = np.where(
        frame["clicks"] > 0, frame["spend_usd"] / frame["clicks"], np.nan
    )
    frame["cpm"] = np.where(
        frame["impressions"] > 0, 1000.0 * frame["spend_usd"] / frame["impressions"], np.nan
    )
    frame["interaction_rate"] = np.where(
        frame["impressions"] > 0,
        frame["interactions"] / frame["impressions"],
        np.nan,
    )
    frame["video_start_rate"] = np.where(
        frame["impressions"] > 0,
        frame["video_starts"] / frame["impressions"],
        np.nan,
    )
    frame["ad_copy_len"] = frame["ad_copy"].fillna("").astype(str).str.len()
    frame["media_count"] = (
        frame["media_path"].fillna("").astype(str).apply(
            lambda value: len([part for part in value.split("\n") if part.strip()])
        )
    )
    frame["media_kind"] = frame["media_path"].apply(_media_kind)
    frame["days_delivery_to_asof"] = (
        frame["as_of"] - frame["delivery_date"]
    ).dt.days
    frame["delivery_month"] = frame["delivery_date"].dt.month
    frame["delivery_dow"] = frame["delivery_date"].dt.dayofweek
    frame["delivery_date_ordinal"] = frame["delivery_date"].map(
        lambda value: value.toordinal() if pd.notna(value) else np.nan
    )
    frame["as_of_ordinal"] = frame["as_of"].map(
        lambda value: value.toordinal() if pd.notna(value) else np.nan
    )

    frame["label_outcome_count"] = pd.to_numeric(
        frame["label_outcome_count"], errors="coerce"
    )
    frame["label_cost_per_outcome"] = np.where(
        frame["label_outcome_count"] > 0,
        frame["spend_usd"] / frame["label_outcome_count"],
        np.nan,
    )
    frame["label_outcome_rate_per_1k_impressions"] = np.where(
        frame["impressions"] > 0,
        1000.0 * frame["label_outcome_count"] / frame["impressions"],
        np.nan,
    )
    frame["label_outcome_reported_on"] = pd.to_datetime(
        frame["label_outcome_reported_on"], errors="coerce"
    )
    frame["label_secondary_reported_on"] = pd.to_datetime(
        frame["label_secondary_reported_on"], errors="coerce"
    )
    frame["report_lag_days"] = (
        frame["label_outcome_reported_on"] - frame["delivery_date"]
    ).dt.days

    for column in (
        "objective",
        "success_event",
        "secondary_metric",
        "secondary_operator",
        "country",
        "region",
        "audience",
        "platform",
        "channel",
        "device",
        "os",
        "language",
        "age_band",
        "cta",
        "media_kind",
        "campaign_id",
        "brand",
        "case_id",
        "scope_id",
        "delivery_id",
        "ad_id",
        "request_source",
    ):
        frame[column] = frame[column].astype("string").fillna("missing")

    for column in (
        "eligible",
        "is_eligible",
        "has_ab",
        "has_video_segments",
        "video_segment_count",
        "video_segment_cta_clicks",
        "video_segment_playbacks",
        "video_segment_completions",
    ):
        if column in frame:
            frame[column] = pd.to_numeric(frame[column], errors="coerce").fillna(0)

    frame = frame.sort_values(
        ["campaign_id", "delivery_date", "delivery_id"], kind="mergesort"
    ).reset_index(drop=True)
    return frame


__all__ = ["REQUIRED_TABLES", "build_training_frame"]
