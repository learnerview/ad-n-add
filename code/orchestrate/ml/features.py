"""Feature definitions and preprocessing shared by training and prediction."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

CATEGORICAL_FEATURES = [
    "objective",
    "platform",
    "channel",
    "country",
    "region",
    "audience",
    "device",
    "os",
    "language",
    "age_band",
    "cta",
    "media_kind",
    "campaign_id",
    "brand",
]

NUMERIC_FEATURES = [
    "impressions",
    "clicks",
    "interactions",
    "video_starts",
    "spend_usd",
    "ctr",
    "cpc",
    "cpm",
    "interaction_rate",
    "video_start_rate",
    "scope_cap_usd",
    "ad_cap_usd",
    "effective_cap_usd",
    "budget_usd",
    "outcome_value_usd",
    "incentive_cost_usd",
    "secondary_limit_pct",
    "days_delivery_to_asof",
    "delivery_month",
    "delivery_dow",
    "as_of_ordinal",
    "ad_copy_len",
    "media_count",
    "is_eligible",
    "has_ab",
    "has_video_segments",
    "video_segment_count",
    "video_segment_cta_clicks",
    "video_segment_playbacks",
    "video_segment_completions",
]

FEATURES = CATEGORICAL_FEATURES + NUMERIC_FEATURES

TARGET_OUTCOME = "label_outcome_count"
TARGET_SECONDARY_PASS = "label_secondary_meets_limit"


def feature_columns() -> list[str]:
    return list(FEATURES)


def build_preprocessor() -> ColumnTransformer:
    categorical = Pipeline(
        steps=[
            (
                "impute",
                SimpleImputer(strategy="constant", fill_value="missing"),
            ),
            (
                "encode",
                OneHotEncoder(
                    handle_unknown="ignore",
                    min_frequency=2,
                    sparse_output=False,
                    dtype=np.float32,
                ),
            ),
        ]
    )
    numeric = Pipeline(
        steps=[
            ("impute", SimpleImputer(strategy="median")),
        ]
    )
    return ColumnTransformer(
        transformers=[
            ("categorical", categorical, CATEGORICAL_FEATURES),
            ("numeric", numeric, NUMERIC_FEATURES),
        ],
        remainder="drop",
        sparse_threshold=0.0,
    )


def make_pipeline(estimator: Any, *, scale: bool = False) -> Pipeline:
    steps: list[tuple[str, Any]] = [
        ("preprocess", build_preprocessor()),
    ]
    if scale:
        steps.append(("scale", StandardScaler(with_mean=False)))
    steps.append(("model", estimator))
    return Pipeline(steps=steps)


def model_frame(frame: pd.DataFrame) -> pd.DataFrame:
    missing = [column for column in FEATURES if column not in frame.columns]
    if missing:
        raise ValueError(f"missing feature columns: {missing}")
    return frame[FEATURES].copy()


__all__ = [
    "CATEGORICAL_FEATURES",
    "NUMERIC_FEATURES",
    "FEATURES",
    "TARGET_OUTCOME",
    "TARGET_SECONDARY_PASS",
    "build_preprocessor",
    "feature_columns",
    "make_pipeline",
    "model_frame",
]
