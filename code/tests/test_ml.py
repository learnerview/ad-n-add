"""Stage 1 ML foundation regression tests."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from orchestrate.config import Config
from orchestrate.metrics import MetricEngine
from orchestrate.ml.dataset import REQUIRED_TABLES, build_training_frame
from orchestrate.ml.features import FEATURES, POST_DELIVERY_FEATURES
from orchestrate.ml.prediction import OutcomePredictor
from orchestrate.ml.response_curves import EmpiricalResponseCurve
from orchestrate.ml.training import train_and_evaluate
from orchestrate.ml.validation import campaign_holdout, case_holdout
from orchestrate.repositories import DataStore

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "dataset"


def test_dataset_respects_cutoff_and_has_no_future_labels() -> None:
    frame = build_training_frame(DATASET)
    assert len(frame) > 1000
    assert frame["delivery_id"].is_unique
    assert frame["case_id"].nunique() == 500
    assert (frame["delivery_date"] <= frame["as_of"]).all()
    labelled = frame[frame["label_outcome_count"].notna()]
    assert not labelled.empty
    assert (labelled["label_outcome_reported_on"] <= labelled["as_of"]).all()
    secondary = frame[frame["label_secondary_meets_limit"].notna()]
    assert not secondary.empty
    assert (secondary["label_secondary_reported_on"] <= secondary["as_of"]).all()
    assert not any(name.startswith("label_") for name in FEATURES)
    assert frame[frame["is_eligible"].eq(1)]["label_outcome_count"].notna().sum() > 900


def test_holdouts_do_not_share_campaigns_or_cases() -> None:
    frame = build_training_frame(DATASET)
    training = frame[
        frame["is_eligible"].eq(1)
        & frame["label_outcome_count"].notna()
        & (frame["spend_usd"] > 0)
    ]
    campaign_train, campaign_test = campaign_holdout(training)
    assert not set(campaign_train["campaign_id"]) & set(campaign_test["campaign_id"])

    case_train, case_test = case_holdout(training)
    assert not set(case_train["case_id"]) & set(case_test["case_id"])
    assert set(case_train["campaign_id"]) & set(case_test["campaign_id"])


def test_response_curve_is_explicitly_non_causal() -> None:
    frame = build_training_frame(DATASET)
    curve = EmpiricalResponseCurve.fit(frame)
    assert curve.causal_identified is False
    assert curve.points
    assert "not" in curve.caveat.lower()
    assert np.isfinite(curve.outcomes_at_spend(100.0))
    assert np.isfinite(curve.observed_increment_association(100.0, 25.0))
    assert not hasattr(curve, "marginal_outcomes")


def test_training_artifacts_and_predictor_smoke(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    report = tmp_path / "ml_validation.md"
    metadata, metrics = train_and_evaluate(
        DATASET, artifacts, report, include_samples=False
    )

    assert metadata["target"] == "label_outcome_count"
    assert metadata["training_rows"] > 900
    assert metadata["selected_model"] in metrics["campaign_holdout"]["models"]
    assert "mae" in metrics["campaign_holdout"]["models"][metadata["selected_model"]]
    assert metrics["uncertainty"]["conformal"]["coverage"] >= 0.8
    assert metrics["response_curve"]["causal_identified"] is False

    for name in (
        "outcome_model.joblib",
        "outcome_interval.joblib",
        "outcome_lower.joblib",
        "outcome_upper.joblib",
        "metadata.json",
        "metrics.json",
        "response_curve.json",
    ):
        assert (artifacts / name).exists(), name
    assert report.exists()
    assert "not causal" in report.read_text(encoding="utf-8").lower()

    saved = json.loads((artifacts / "metadata.json").read_text(encoding="utf-8"))
    assert saved["model_version"] == metadata["model_version"]

    predictor = OutcomePredictor.load(artifacts)
    frame = build_training_frame(DATASET).head(5)
    prediction = predictor.predict_frame(frame)
    assert len(prediction) == 5
    assert prediction["predicted_outcome_count"].ge(0).all()
    assert (
        prediction["predicted_outcome_lower"]
        <= prediction["predicted_outcome_count"]
    ).all()
    assert (
        prediction["predicted_outcome_count"]
        <= prediction["predicted_outcome_upper"]
    ).all()
    assert prediction["model_version"].eq(metadata["model_version"]).all()

    rows = predictor.predict_rows(frame.to_dict(orient="records")[:2])
    assert len(rows) == 2
    assert all(np.isfinite(row.outcome_count) for row in rows)

def _copy_ml_dataset(target: Path) -> None:
    for name in [f"{table}.sqlite" for table in REQUIRED_TABLES] + [
        "marketing_requests.csv"
    ]:
        shutil.copy2(DATASET / name, target / name)


def test_outcome_and_secondary_labels_match_production_metric_engine() -> None:
    frame = build_training_frame(DATASET)
    store = DataStore(Config.load(ROOT))
    engine = MetricEngine(store)
    for row in frame.itertuples(index=False):
        request = store.requests_by_case[row.case_id]
        outcomes, status, _ = engine.outcomes(request, [row.delivery_id])
        assert row.label_outcome_status == status.value
        if status.value == "confirmed":
            assert row.label_outcome_count == outcomes
        else:
            assert pd.isna(row.label_outcome_count)
        secondary, _, _, _ = engine.secondary(request, [row.delivery_id])
        assert row.label_secondary_status == secondary.status.value
        if secondary.status.value == "confirmed":
            assert row.label_secondary_rate_pct == secondary.value
        else:
            assert pd.isna(row.label_secondary_rate_pct)


def test_future_reports_cannot_change_historical_features(tmp_path: Path) -> None:
    _copy_ml_dataset(tmp_path)
    baseline = build_training_frame(tmp_path)
    target = baseline[
        baseline["has_ab"].eq(0) & baseline["has_video_segments"].eq(0)
    ].iloc[0]
    capped = baseline[baseline["ad_cap_usd"].notna()].iloc[0]
    request = DataStore(Config.load(ROOT)).requests_by_case[target["case_id"]]

    with sqlite3.connect(tmp_path / "ab_tests.sqlite") as conn:
        conn.execute(
            "INSERT INTO ab_tests VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "future_comparison",
                "future_arm",
                target["delivery_id"],
                "randomized",
                "future element",
                "offer",
                "2099-01-01",
            ),
        )
    with sqlite3.connect(tmp_path / "video_segment_metrics.sqlite") as conn:
        conn.execute(
            "INSERT INTO video_segment_metrics VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "future_segment",
                target["delivery_id"],
                0,
                1000,
                1,
                1,
                1_000_000,
                "2099-01-01",
            ),
        )
    with sqlite3.connect(tmp_path / "outcome_reports.sqlite") as conn:
        conn.execute(
            "INSERT INTO outcome_reports VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "future_outcome",
                target["delivery_id"],
                request.success_event,
                "outcome",
                999,
                "2099-01-01",
                None,
                "future",
            ),
        )
    with sqlite3.connect(tmp_path / "ad_limits.sqlite") as conn:
        conn.execute(
            "INSERT INTO ad_limits VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "future_limit",
                capped["scope_id"],
                capped["ad_id"],
                1.0,
                None,
                "2099-01-01",
                "2099-01-01",
                "future unapproved change",
            ),
        )

    mutated = build_training_frame(tmp_path)
    pd.testing.assert_frame_equal(
        baseline.sort_values("delivery_id").reset_index(drop=True),
        mutated.sort_values("delivery_id").reset_index(drop=True),
        check_dtype=False,
    )


def test_post_delivery_features_are_declared_historical_only() -> None:
    assert "spend_usd" in POST_DELIVERY_FEATURES
    assert "impressions" in POST_DELIVERY_FEATURES
    frame = build_training_frame(DATASET)
    assert frame["label_outcome_status"].isin(
        {"confirmed", "pending", "unavailable"}
    ).all()
    assert frame.loc[
        frame["label_outcome_status"].ne("confirmed"), "label_outcome_count"
    ].isna().all()
