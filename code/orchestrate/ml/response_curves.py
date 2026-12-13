"""Empirical spend-response curves with an explicit non-causal label.

The supplied panel has essentially no within-cell spend variation. These
curves describe observed outcome rates across delivery spend levels; they are
not incremental response curves and must not be presented as causal.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .uncertainty import bootstrap_mean_ci


@dataclass
class CurvePoint:
    spend_low: float
    spend_high: float
    mean_spend: float
    mean_outcomes: float
    mean_outcomes_per_dollar: float
    lower_outcomes_per_dollar: float
    upper_outcomes_per_dollar: float
    n: int


@dataclass
class EmpiricalResponseCurve:
    points: list[CurvePoint] = field(default_factory=list)
    causal_identified: bool = False
    caveat: str = (
        "Observed cross-sectional spend/outcome association. No within-cell "
        "spend variation is available, so this is not an incremental response "
        "curve and must not be used for causal claims."
    )

    @classmethod
    def fit(
        cls,
        frame: pd.DataFrame,
        *,
        spend_column: str = "spend_usd",
        outcome_column: str = "label_outcome_count",
        bins: int = 10,
    ) -> "EmpiricalResponseCurve":
        work = frame[
            (frame[spend_column] > 0)
            & frame[outcome_column].notna()
            & frame["is_eligible"].eq(1)
        ].copy()
        work["outcomes_per_dollar"] = work[outcome_column] / work[spend_column]
        work = work[np.isfinite(work["outcomes_per_dollar"])]
        if work.empty:
            return cls()
        unique = work[spend_column].nunique()
        bin_count = max(1, min(bins, unique))
        if bin_count == 1:
            work["spend_bin"] = 0
        else:
            work["spend_bin"] = pd.qcut(
                work[spend_column], q=bin_count, duplicates="drop"
            )
        points: list[CurvePoint] = []
        for index, (interval, group) in enumerate(
            work.groupby("spend_bin", observed=True)
        ):
            if group.empty:
                continue
            lower, upper = bootstrap_mean_ci(
                group["outcomes_per_dollar"].to_numpy(), seed=index
            )
            points.append(
                CurvePoint(
                    spend_low=float(group[spend_column].min()),
                    spend_high=float(group[spend_column].max()),
                    mean_spend=float(group[spend_column].mean()),
                    mean_outcomes=float(group[outcome_column].mean()),
                    mean_outcomes_per_dollar=float(
                        group["outcomes_per_dollar"].mean()
                    ),
                    lower_outcomes_per_dollar=lower,
                    upper_outcomes_per_dollar=upper,
                    n=int(len(group)),
                )
            )
        points.sort(key=lambda point: point.mean_spend)
        return cls(points=points)

    def rate_at_spend(self, spend: float) -> float:
        if not self.points or spend <= 0:
            return 0.0
        x = np.array([point.mean_spend for point in self.points], dtype=float)
        y = np.array(
            [point.mean_outcomes_per_dollar for point in self.points], dtype=float
        )
        return float(np.interp(spend, x, y))

    def outcomes_at_spend(self, spend: float) -> float:
        return max(0.0, float(spend) * self.rate_at_spend(float(spend)))

    def observed_increment_association(
        self, current_spend: float, added_spend: float
    ) -> float:
        """Describe the observed curve difference; this is not incremental lift."""
        if self.causal_identified:
            raise AssertionError("observed curves cannot be flagged causal")
        return self.outcomes_at_spend(current_spend + added_spend) - self.outcomes_at_spend(
            current_spend
        )

    def to_dict(self) -> dict:
        return {
            "causal_identified": self.causal_identified,
            "caveat": self.caveat,
            "points": [
                {
                    "spend_low": point.spend_low,
                    "spend_high": point.spend_high,
                    "mean_spend": point.mean_spend,
                    "mean_outcomes": point.mean_outcomes,
                    "mean_outcomes_per_dollar": point.mean_outcomes_per_dollar,
                    "lower_outcomes_per_dollar": point.lower_outcomes_per_dollar,
                    "upper_outcomes_per_dollar": point.upper_outcomes_per_dollar,
                    "n": point.n,
                }
                for point in self.points
            ],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "EmpiricalResponseCurve":
        points = [CurvePoint(**point) for point in payload.get("points", [])]
        return cls(
            points=points,
            causal_identified=bool(payload.get("causal_identified", False)),
            caveat=str(payload.get("caveat", "")),
        )


__all__ = ["CurvePoint", "EmpiricalResponseCurve"]
