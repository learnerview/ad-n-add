"""Validation splits and honest predictive metrics."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import GroupShuffleSplit


def campaign_holdout(
    frame: pd.DataFrame, *, test_size: float = 0.25, seed: int = 7
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hold out whole campaigns so no campaign appears in both sides."""
    groups = frame["campaign_id"].astype(str)
    splitter = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=seed)
    train_index, test_index = next(splitter.split(frame, groups=groups))
    train = frame.iloc[train_index].copy()
    test = frame.iloc[test_index].copy()
    overlap = set(train["campaign_id"]) & set(test["campaign_id"])
    if overlap:
        raise AssertionError(f"campaign leakage: {sorted(overlap)}")
    return train, test


def case_holdout(
    frame: pd.DataFrame, *, test_size: float = 0.25, seed: int = 11
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Hold out whole cases while allowing campaigns to appear on both sides.

    This is a warm-start check for an existing campaign receiving a new
    request. It is not a clean test of unseen-campaign generalization.
    """
    groups = frame["case_id"].astype(str)
    splitter = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=seed)
    train_index, test_index = next(splitter.split(frame, groups=groups))
    train = frame.iloc[train_index].copy()
    test = frame.iloc[test_index].copy()
    overlap = set(train["case_id"]) & set(test["case_id"])
    if overlap:
        raise AssertionError(f"case leakage: {sorted(overlap)}")
    return train, test


def temporal_holdout(
    frame: pd.DataFrame, *, cutoff: str = "2026-06-01"
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Train on deliveries before a date and test on later deliveries."""
    cutoff_ts = pd.Timestamp(cutoff)
    train = frame[frame["delivery_date"] < cutoff_ts].copy()
    test = frame[frame["delivery_date"] >= cutoff_ts].copy()
    return train, test


def regression_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.clip(np.asarray(y_pred, dtype=float), 0.0, None)
    mask = np.isfinite(y_true) & np.isfinite(y_pred)
    y_true = y_true[mask]
    y_pred = y_pred[mask]
    if y_true.size == 0:
        return {"n": 0}
    result = {
        "n": float(y_true.size),
        "mae": float(mean_absolute_error(y_true, y_pred)),
        "median_ae": float(np.median(np.abs(y_true - y_pred))),
        "rmse": float(np.sqrt(mean_squared_error(y_true, y_pred))),
        "mean_bias": float(np.mean(y_pred - y_true)),
        "mean_actual": float(np.mean(y_true)),
        "mean_predicted": float(np.mean(y_pred)),
    }
    if y_true.size >= 2 and np.var(y_true) > 0:
        result["r2"] = float(r2_score(y_true, y_pred))
    else:
        result["r2"] = float("nan")
    if y_true.size >= 3 and np.var(y_true) > 0 and np.var(y_pred) > 0:
        result["pearson"] = float(np.corrcoef(y_true, y_pred)[0, 1])
        true_rank = pd.Series(y_true).rank()
        pred_rank = pd.Series(y_pred).rank()
        result["spearman"] = (
            float(true_rank.corr(pred_rank))
            if true_rank.nunique() > 1 and pred_rank.nunique() > 1
            else float("nan")
        )
    else:
        result["pearson"] = float("nan")
        result["spearman"] = float("nan")
    return result


def classification_metrics(
    y_true: np.ndarray, probability: np.ndarray, *, threshold: float = 0.5
) -> dict[str, float]:
    y_true = np.asarray(y_true, dtype=float)
    probability = np.clip(np.asarray(probability, dtype=float), 0.0, 1.0)
    mask = np.isfinite(y_true) & np.isfinite(probability)
    y_true = y_true[mask]
    probability = probability[mask]
    if y_true.size == 0:
        return {"n": 0}
    predicted = (probability >= threshold).astype(int)
    actual = (y_true >= 0.5).astype(int)
    result = {
        "n": float(y_true.size),
        "base_rate": float(np.mean(actual)),
        "brier": float(brier_score_loss(actual, probability)),
        "accuracy": float(accuracy_score(actual, predicted)),
        "precision": float(precision_score(actual, predicted, zero_division=0)),
        "recall": float(recall_score(actual, predicted, zero_division=0)),
        "f1": float(f1_score(actual, predicted, zero_division=0)),
    }
    if len(np.unique(actual)) >= 2:
        result["roc_auc"] = float(roc_auc_score(actual, probability))
    else:
        result["roc_auc"] = float("nan")
    return result


def calibration_error(
    y_true: np.ndarray, probability: np.ndarray, *, bins: int = 10
) -> dict[str, float]:
    y_true = np.asarray(y_true, dtype=float)
    probability = np.clip(np.asarray(probability, dtype=float), 0.0, 1.0)
    mask = np.isfinite(y_true) & np.isfinite(probability)
    y_true = y_true[mask]
    probability = probability[mask]
    if y_true.size == 0:
        return {"n": 0, "ece": float("nan")}
    edges = np.linspace(0.0, 1.0, bins + 1)
    bin_ids = np.clip(np.digitize(probability, edges[1:-1]), 0, bins - 1)
    ece = 0.0
    for bin_id in range(bins):
        in_bin = bin_ids == bin_id
        if not np.any(in_bin):
            continue
        ece += float(np.mean(in_bin)) * abs(
            float(np.mean(probability[in_bin])) - float(np.mean(y_true[in_bin]))
        )
    return {"n": float(y_true.size), "ece": float(ece)}


def interval_coverage(
    y_true: np.ndarray, lower: np.ndarray, upper: np.ndarray
) -> dict[str, float]:
    y_true = np.asarray(y_true, dtype=float)
    lower = np.asarray(lower, dtype=float)
    upper = np.asarray(upper, dtype=float)
    mask = np.isfinite(y_true) & np.isfinite(lower) & np.isfinite(upper)
    y_true = y_true[mask]
    lower = lower[mask]
    upper = upper[mask]
    if y_true.size == 0:
        return {"n": 0}
    return {
        "n": float(y_true.size),
        "coverage": float(np.mean((y_true >= lower) & (y_true <= upper))),
        "mean_width": float(np.mean(upper - lower)),
    }


__all__ = [
    "calibration_error",
    "campaign_holdout",
    "case_holdout",
    "classification_metrics",
    "interval_coverage",
    "regression_metrics",
    "temporal_holdout",
]
