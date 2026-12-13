"""Small uncertainty helpers used by validation and response curves."""

from __future__ import annotations

import numpy as np


def bootstrap_mean_ci(
    values: np.ndarray,
    *,
    n_boot: int = 500,
    alpha: float = 0.1,
    seed: int = 0,
) -> tuple[float, float]:
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if values.size == 0:
        return float("nan"), float("nan")
    if values.size == 1:
        return float(values[0]), float(values[0])
    rng = np.random.default_rng(seed)
    samples = rng.choice(values, size=(n_boot, values.size), replace=True)
    means = samples.mean(axis=1)
    return float(np.quantile(means, alpha / 2)), float(np.quantile(means, 1 - alpha / 2))


def conformal_interval(
    residuals: np.ndarray, prediction: np.ndarray, *, alpha: float = 0.2
) -> tuple[np.ndarray, np.ndarray]:
    """Split-conformal style interval from absolute residual quantiles.

    The caller must fit the residual quantiles on data not used to fit the
    point model. This is deliberately conservative on small samples.
    """
    residuals = np.abs(np.asarray(residuals, dtype=float))
    residuals = residuals[np.isfinite(residuals)]
    prediction = np.asarray(prediction, dtype=float)
    if residuals.size == 0:
        return prediction, prediction
    width = float(np.quantile(residuals, 1 - alpha))
    return np.clip(prediction - width, 0, None), prediction + width


__all__ = ["bootstrap_mean_ci", "conformal_interval"]
