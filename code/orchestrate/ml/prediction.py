"""Read-only inference API for the Stage 1 delivery outcome model.

The predictor is intentionally not connected to the planner. A caller must
still apply deterministic eligibility, caps, deadlines, and the output
contract. Predictions are observed-outcome associations, not causal lift.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from .features import model_frame
from .models import ConformalIntervalModel
from .response_curves import EmpiricalResponseCurve


@dataclass(frozen=True)
class Prediction:
    outcome_count: float
    lower: float
    upper: float
    secondary_pass_probability: float | None
    model_version: str


class OutcomePredictor:
    def __init__(
        self,
        point_model: Any,
        interval_model: ConformalIntervalModel,
        secondary_model: Any | None,
        metadata: dict[str, Any],
        response_curve: EmpiricalResponseCurve | None = None,
    ) -> None:
        self.point_model = point_model
        self.interval_model = interval_model
        self.secondary_model = secondary_model
        self.metadata = metadata
        self.response_curve = response_curve
        self.model_version = str(metadata.get("model_version", "unknown"))

    @classmethod
    def load(cls, artifacts_dir: str | Path = "code/orchestrate/ml/artifacts") -> "OutcomePredictor":
        directory = Path(artifacts_dir)
        point_path = directory / "outcome_model.joblib"
        interval_path = directory / "outcome_interval.joblib"
        metadata_path = directory / "metadata.json"
        if not point_path.exists():
            raise FileNotFoundError(f"missing point model: {point_path}")
        if not metadata_path.exists():
            raise FileNotFoundError(f"missing model metadata: {metadata_path}")
        point_model = joblib.load(point_path)
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        interval_model = (
            joblib.load(interval_path)
            if interval_path.exists()
            else ConformalIntervalModel(point_model, width=0.0, alpha=0.2)
        )
        secondary_path = directory / "secondary_model.joblib"
        secondary_model = joblib.load(secondary_path) if secondary_path.exists() else None
        curve_path = directory / "response_curve.json"
        curve = (
            EmpiricalResponseCurve.from_dict(
                json.loads(curve_path.read_text(encoding="utf-8"))
            )
            if curve_path.exists()
            else None
        )
        return cls(
            point_model=point_model,
            interval_model=interval_model,
            secondary_model=secondary_model,
            metadata=metadata,
            response_curve=curve,
        )

    def predict_frame(self, frame: pd.DataFrame) -> pd.DataFrame:
        if frame.empty:
            return pd.DataFrame(
                columns=[
                    "predicted_outcome_count",
                    "predicted_outcome_lower",
                    "predicted_outcome_upper",
                    "predicted_secondary_pass_probability",
                    "predicted_cost_per_outcome",
                    "predicted_outcome_rate_per_1k_impressions",
                    "model_version",
                ]
            )
        features = model_frame(frame)
        point = np.clip(
            np.asarray(self.point_model.predict(features), dtype=float), 0.0, None
        )
        lower, upper = self.interval_model.predict_interval(features)
        upper = np.maximum(upper, point)
        lower = np.minimum(lower, point)
        result = pd.DataFrame(
            {
                "predicted_outcome_count": point,
                "predicted_outcome_lower": lower,
                "predicted_outcome_upper": upper,
            },
            index=frame.index,
        )
        if self.secondary_model is not None:
            result["predicted_secondary_pass_probability"] = self.secondary_model.predict_proba(
                features
            )[:, 1]
        else:
            result["predicted_secondary_pass_probability"] = np.nan
        spend = frame["spend_usd"].to_numpy(dtype=float)
        impressions = frame["impressions"].to_numpy(dtype=float)
        result["predicted_cost_per_outcome"] = np.where(
            point > 0, spend / np.maximum(point, 1e-9), np.nan
        )
        result["predicted_outcome_rate_per_1k_impressions"] = np.where(
            impressions > 0, 1000.0 * point / impressions, np.nan
        )
        result["model_version"] = self.model_version
        return result

    def predict_rows(self, rows: list[dict[str, Any]]) -> list[Prediction]:
        frame = pd.DataFrame(rows)
        result = self.predict_frame(frame)
        predictions: list[Prediction] = []
        for _, row in result.iterrows():
            probability = row["predicted_secondary_pass_probability"]
            predictions.append(
                Prediction(
                    outcome_count=float(row["predicted_outcome_count"]),
                    lower=float(row["predicted_outcome_lower"]),
                    upper=float(row["predicted_outcome_upper"]),
                    secondary_pass_probability=(
                        None if pd.isna(probability) else float(probability)
                    ),
                    model_version=self.model_version,
                )
            )
        return predictions


__all__ = ["OutcomePredictor", "Prediction"]
