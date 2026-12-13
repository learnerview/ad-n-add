"""Candidate predictive models and transparent spend-rate baselines."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    RandomForestRegressor,
)
from sklearn.linear_model import Ridge

from .features import TARGET_OUTCOME, make_pipeline


@dataclass
class GlobalRateBaseline:
    """Predict outcomes as spend times one pooled observed rate."""

    spend_column: str = "spend_usd"
    target_column: str = TARGET_OUTCOME
    rate: float = 0.0

    def fit(self, frame: pd.DataFrame) -> "GlobalRateBaseline":
        total_spend = float(frame[self.spend_column].sum())
        total_outcomes = float(frame[self.target_column].sum())
        self.rate = total_outcomes / total_spend if total_spend > 0 else 0.0
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        return np.maximum(0.0, frame[self.spend_column].to_numpy(dtype=float) * self.rate)


@dataclass
class PartialPoolingRateBaseline:
    """Shrink each campaign rate toward the global rate by prior spend.

    This is the cold-start baseline: campaigns with little history fall back
    to the global rate, while campaigns with substantial history keep their
    own rate. It is a prediction baseline, not a causal estimate.
    """

    spend_column: str = "spend_usd"
    target_column: str = TARGET_OUTCOME
    group_column: str = "campaign_id"
    prior_spend: float = 500.0
    global_rate: float = 0.0
    rates: dict[str, float] = field(default_factory=dict)

    def fit(self, frame: pd.DataFrame) -> "PartialPoolingRateBaseline":
        total_spend = float(frame[self.spend_column].sum())
        total_outcomes = float(frame[self.target_column].sum())
        self.global_rate = total_outcomes / total_spend if total_spend > 0 else 0.0
        grouped = frame.groupby(self.group_column, observed=True).agg(
            spend=(self.spend_column, "sum"),
            outcomes=(self.target_column, "sum"),
        )
        self.rates = {
            str(campaign): float(
                (row.outcomes + self.prior_spend * self.global_rate)
                / (row.spend + self.prior_spend)
            )
            for campaign, row in grouped.iterrows()
        }
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        rates = (
            frame[self.group_column]
            .astype(str)
            .map(self.rates)
            .fillna(self.global_rate)
            .to_numpy(dtype=float)
        )
        return np.maximum(0.0, frame[self.spend_column].to_numpy(dtype=float) * rates)


@dataclass
class ConformalIntervalModel:
    """A point model plus a split-conformal absolute-residual width."""

    point_model: object
    width: float
    alpha: float = 0.2

    def predict_interval(
        self, frame: "pd.DataFrame"
    ) -> tuple[np.ndarray, np.ndarray]:
        prediction = np.clip(
            np.asarray(self.point_model.predict(frame), dtype=float), 0.0, None
        )
        width = max(0.0, float(self.width))
        return np.clip(prediction - width, 0.0, None), prediction + width


def regression_models() -> dict[str, object]:
    return {
        "ridge": make_pipeline(Ridge(alpha=1.0), scale=True),
        "random_forest": make_pipeline(
            RandomForestRegressor(
                n_estimators=300,
                min_samples_leaf=3,
                max_features=0.5,
                random_state=0,
                n_jobs=-1,
            )
        ),
        "hist_gradient_boosting_poisson": make_pipeline(
            HistGradientBoostingRegressor(
                loss="poisson",
                max_iter=300,
                learning_rate=0.05,
                max_leaf_nodes=15,
                min_samples_leaf=20,
                l2_regularization=1.0,
                random_state=0,
            )
        ),
        "hist_gradient_boosting_squared": make_pipeline(
            HistGradientBoostingRegressor(
                loss="squared_error",
                max_iter=300,
                learning_rate=0.05,
                max_leaf_nodes=15,
                min_samples_leaf=20,
                l2_regularization=1.0,
                random_state=0,
            )
        ),
    }


def quantile_models() -> tuple[object, object]:
    common = dict(
        loss="quantile",
        max_iter=300,
        learning_rate=0.05,
        max_leaf_nodes=15,
        min_samples_leaf=20,
        l2_regularization=1.0,
        random_state=0,
    )
    lower = make_pipeline(HistGradientBoostingRegressor(quantile=0.1, **common))
    upper = make_pipeline(HistGradientBoostingRegressor(quantile=0.9, **common))
    return lower, upper


def secondary_classifier() -> object:
    return make_pipeline(
        HistGradientBoostingClassifier(
            max_iter=300,
            learning_rate=0.05,
            max_leaf_nodes=15,
            min_samples_leaf=20,
            l2_regularization=1.0,
            random_state=0,
        )
    )


__all__ = [
    "ConformalIntervalModel",
    "GlobalRateBaseline",
    "PartialPoolingRateBaseline",
    "quantile_models",
    "regression_models",
    "secondary_classifier",
]
