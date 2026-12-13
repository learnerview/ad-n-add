"""Train and validate the Stage 1 delivery outcome model.

Run from the repository root:

    python -m orchestrate.ml.training \
        --dataset-dir dataset \
        --artifacts code/orchestrate/ml/artifacts \
        --report code/evaluation/ml_validation.md

The script deliberately reports holdout error and calibration, not a claim of
causal lift. The saved model predicts observed delivery outcomes conditional
on the supplied features. It is not yet wired into allocation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import sklearn

from .dataset import build_training_frame
from .features import (
    CATEGORICAL_FEATURES,
    CAUSAL_IDENTIFIED,
    FEATURES,
    NUMERIC_FEATURES,
    POST_DELIVERY_FEATURES,
    PREDICTION_CONTEXT,
    PRE_DECISION_FEATURES,
    TARGET_OUTCOME,
    TARGET_SECONDARY_PASS,
    TARGET_SEMANTICS,
    model_frame,
)
from .models import (
    ConformalIntervalModel,
    GlobalRateBaseline,
    PartialPoolingRateBaseline,
    quantile_models,
    regression_models,
    secondary_classifier,
)
from .response_curves import EmpiricalResponseCurve
from .validation import (
    calibration_error,
    campaign_holdout,
    case_holdout,
    classification_metrics,
    interval_coverage,
    regression_metrics,
    temporal_holdout,
)

MODEL_VERSION = "stage1-delivery-outcome-1.1.0"
DEFAULT_ARTIFACTS = Path("code/orchestrate/ml/artifacts")
DEFAULT_REPORT = Path("code/evaluation/ml_validation.md")


def _training_rows(frame: pd.DataFrame) -> pd.DataFrame:
    return frame[
        frame["is_eligible"].eq(1)
        & frame[TARGET_OUTCOME].notna()
        & (frame["spend_usd"] > 0)
    ].copy()


def _campaign_metrics(
    train: pd.DataFrame, test: pd.DataFrame, target: str = TARGET_OUTCOME
) -> dict[str, Any]:
    if train.empty or test.empty:
        return {"skipped": True, "reason": "empty split"}
    train_x = model_frame(train)
    test_x = model_frame(test)
    y_train = train[target].to_numpy(dtype=float)
    y_test = test[target].to_numpy(dtype=float)
    results: dict[str, Any] = {}

    for name, baseline in (
        ("global_rate_baseline", GlobalRateBaseline(target_column=target)),
        ("partial_pooling_baseline", PartialPoolingRateBaseline(target_column=target)),
    ):
        baseline.fit(train)
        results[name] = regression_metrics(y_test, baseline.predict(test))

    median = float(np.median(y_train))
    results["median_baseline"] = regression_metrics(
        y_test, np.full_like(y_test, median, dtype=float)
    )

    for name, model in regression_models().items():
        model.fit(train_x, y_train)
        results[name] = regression_metrics(y_test, model.predict(test_x))

    return {
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
        "test_campaigns": sorted(test["campaign_id"].astype(str).unique().tolist()),
        "models": results,
    }


def _fit_model_by_name(train: pd.DataFrame, target: str, model_name: str) -> Any:
    models = regression_models()
    model = models.get(model_name, models["hist_gradient_boosting_poisson"])
    model.fit(model_frame(train), train[target].to_numpy(dtype=float))
    return model


def _conformal_width(
    frame: pd.DataFrame,
    model_name: str,
    *,
    alpha: float = 0.2,
    seed: int = 31,
) -> float:
    fit_frame, calibration = campaign_holdout(frame, test_size=0.25, seed=seed)
    if fit_frame.empty or calibration.empty:
        return 0.0
    model = _fit_model_by_name(fit_frame, TARGET_OUTCOME, model_name)
    prediction = np.clip(
        model.predict(model_frame(calibration)), 0.0, None
    )
    residual = np.abs(
        calibration[TARGET_OUTCOME].to_numpy(dtype=float) - prediction
    )
    residual = residual[np.isfinite(residual)]
    if residual.size == 0:
        return 0.0
    level = min(1.0, np.ceil((residual.size + 1) * (1 - alpha)) / residual.size)
    return float(np.quantile(residual, level))


def _uncertainty_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    train, test = campaign_holdout(frame, test_size=0.25, seed=17)
    if train.empty or test.empty:
        return {"skipped": True, "reason": "empty split"}

    lower_model, upper_model = quantile_models()
    train_x = model_frame(train)
    test_x = model_frame(test)
    y_train = train[TARGET_OUTCOME].to_numpy(dtype=float)
    y_test = test[TARGET_OUTCOME].to_numpy(dtype=float)
    lower_model.fit(train_x, y_train)
    upper_model.fit(train_x, y_train)
    lower = np.clip(lower_model.predict(test_x), 0, None)
    upper = np.clip(upper_model.predict(test_x), 0, None)
    upper = np.maximum(upper, lower)
    quantile = interval_coverage(y_test, lower, upper)
    quantile.update(
        {
            "method": "quantile_hist_gradient_boosting",
            "interval": "80%",
            "train_rows": int(len(train)),
            "test_rows": int(len(test)),
        }
    )

    fit_frame, calibration = campaign_holdout(train, test_size=0.25, seed=31)
    point = _fit_model_by_name(
        fit_frame, TARGET_OUTCOME, "hist_gradient_boosting_poisson"
    )
    calibration_prediction = np.clip(
        point.predict(model_frame(calibration)), 0.0, None
    )
    residuals = np.abs(
        calibration[TARGET_OUTCOME].to_numpy(dtype=float) - calibration_prediction
    )
    residuals = residuals[np.isfinite(residuals)]
    level = (
        min(1.0, np.ceil((residuals.size + 1) * 0.8) / residuals.size)
        if residuals.size
        else 0.0
    )
    width = float(np.quantile(residuals, level)) if residuals.size else 0.0
    test_prediction = np.clip(point.predict(test_x), 0.0, None)
    conformal = interval_coverage(
        y_test, np.clip(test_prediction - width, 0, None), test_prediction + width
    )
    conformal.update(
        {
            "method": "split_conformal_absolute_residual",
            "interval": "80%",
            "width": width,
            "fit_rows": int(len(fit_frame)),
            "calibration_rows": int(len(calibration)),
            "test_rows": int(len(test)),
        }
    )
    return {"quantile": quantile, "conformal": conformal}




def _secondary_metrics(frame: pd.DataFrame) -> dict[str, Any]:
    work = frame[
        frame["is_eligible"].eq(1) & frame[TARGET_SECONDARY_PASS].notna()
    ].copy()
    if work.empty:
        return {"skipped": True, "reason": "no secondary labels"}
    train, test = campaign_holdout(work, test_size=0.25, seed=23)
    if train.empty or test.empty:
        return {"skipped": True, "reason": "empty split"}
    model = secondary_classifier()
    try:
        model.fit(model_frame(train), train[TARGET_SECONDARY_PASS].to_numpy(dtype=int))
        probability = model.predict_proba(model_frame(test))[:, 1]
    except ValueError as exc:
        return {"skipped": True, "reason": str(exc)}
    y_test = test[TARGET_SECONDARY_PASS].to_numpy(dtype=float)
    majority_probability = np.full_like(
        y_test, 1.0 if float(np.mean(train[TARGET_SECONDARY_PASS])) >= 0.5 else 0.0
    )
    prior_probability = np.full_like(
        y_test, float(np.mean(train[TARGET_SECONDARY_PASS]))
    )
    majority = classification_metrics(y_test, majority_probability)
    majority.update(calibration_error(y_test, majority_probability))
    prior = classification_metrics(y_test, prior_probability)
    prior.update(calibration_error(y_test, prior_probability))

    result = classification_metrics(y_test, probability)
    result.update(calibration_error(y_test, probability))
    result.update(
        {
            "train_rows": int(len(train)),
            "test_rows": int(len(test)),
            "test_campaigns": sorted(
                test["campaign_id"].astype(str).unique().tolist()
            ),
            "baselines": {
                "majority_class": majority,
                "constant_prior": prior,
            },
            "beats_majority_brier": bool(result["brier"] < majority["brier"]),
            "beats_prior_brier": bool(result["brier"] < prior["brier"]),
            "beats_majority_accuracy": bool(
                result["accuracy"] > majority["accuracy"] + 1e-12
            ),
            "decision_use": "disabled_until_baselines_clearly_beaten",
        }
    )
    return result


def _select_model(metrics: dict[str, Any]) -> str:
    models = metrics.get("campaign_holdout", {}).get("models", {})
    ranked = [
        (name, values["mae"])
        for name, values in models.items()
        if "mae" in values and np.isfinite(values["mae"])
    ]
    if not ranked:
        return "hist_gradient_boosting_poisson"
    return min(ranked, key=lambda item: item[1])[0]


def _fit_final_model(
    frame: pd.DataFrame, model_name: str
) -> tuple[Any, ConformalIntervalModel, Any, Any]:
    train_x = model_frame(frame)
    y = frame[TARGET_OUTCOME].to_numpy(dtype=float)
    if model_name in regression_models():
        final = regression_models()[model_name]
    else:
        final = regression_models()["hist_gradient_boosting_poisson"]
    final.fit(train_x, y)
    width = _conformal_width(frame, model_name)
    interval = ConformalIntervalModel(
        point_model=final, width=width, alpha=0.2
    )
    lower_model, upper_model = quantile_models()
    lower_model.fit(train_x, y)
    upper_model.fit(train_x, y)
    return final, interval, lower_model, upper_model


def _save_artifacts(
    artifacts_dir: Path,
    point_model: Any,
    interval_model: ConformalIntervalModel,
    lower_model: Any,
    upper_model: Any,
    secondary_model: Any | None,
    curve: EmpiricalResponseCurve,
    metadata: dict[str, Any],
    metrics: dict[str, Any],
) -> None:
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(point_model, artifacts_dir / "outcome_model.joblib", compress=3)
    joblib.dump(interval_model, artifacts_dir / "outcome_interval.joblib", compress=3)
    joblib.dump(lower_model, artifacts_dir / "outcome_lower.joblib", compress=3)
    joblib.dump(upper_model, artifacts_dir / "outcome_upper.joblib", compress=3)
    if secondary_model is not None:
        joblib.dump(secondary_model, artifacts_dir / "secondary_model.joblib", compress=3)
    (artifacts_dir / "metadata.json").write_text(
        json.dumps(metadata, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    (artifacts_dir / "metrics.json").write_text(
        json.dumps(metrics, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    (artifacts_dir / "response_curve.json").write_text(
        json.dumps(curve.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        if not np.isfinite(value):
            return "n/a"
        return f"{value:.4f}"
    return str(value)


def _metric_table(results: dict[str, Any]) -> str:
    lines = [
        "| Model | MAE | Median AE | RMSE | R2 | Spearman | Mean bias |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, values in sorted(results.items()):
        lines.append(
            f"| {name} | {_fmt(values.get('mae', float('nan')))} | "
            f"{_fmt(values.get('median_ae', float('nan')))} | "
            f"{_fmt(values.get('rmse', float('nan')))} | "
            f"{_fmt(values.get('r2', float('nan')))} | "
            f"{_fmt(values.get('spearman', float('nan')))} | "
            f"{_fmt(values.get('mean_bias', float('nan')))} |"
        )
    return "\n".join(lines)


def write_report(
    path: Path, metadata: dict[str, Any], metrics: dict[str, Any]
) -> None:
    campaign = metrics.get("campaign_holdout", {})
    temporal = metrics.get("temporal_holdout", {})
    uncertainty = metrics.get("uncertainty", {})
    quantile = uncertainty.get("quantile", {})
    conformal = uncertainty.get("conformal", {})
    secondary = metrics.get("secondary", {})
    curve = metrics.get("response_curve", {})
    lines = [
        "# Stage 1 ML validation",
        "",
        f"Model version: `{metadata['model_version']}`  ",
        f"Selected model: `{metadata['selected_model']}`  ",
        f"Dataset rows: {metadata['dataset_rows']}  ",
        f"Training rows: {metadata['training_rows']}  ",
        f"Training campaigns: {metadata['training_campaigns']}  ",
        "",
        "## Scope and leakage controls",
        "",
        "The unit is a campaign delivery. Labels are produced by the production "
        "`MetricEngine`, so event matching, settlement, pending/partial-window "
        "handling, and latest-visible-report selection match the planner. Only "
        "confirmed snapshots become labels; pending or unsettled reports remain "
        "unlabelled. A/B, video, and ad-limit features are filtered to each "
        "request's `as_of` before aggregation. Peer ads, uncased scopes, and "
        "campaign ads outside their request case are excluded. Training uses "
        "eligible deliveries with a non-null outcome and positive spend.",
        "",
        "Campaign holdout keeps every test campaign out of training. A second "
        "temporal holdout trains before 2026-06-01 and tests later. The "
        "campaign/time confound in the supplied data means the temporal result "
        "must not be read as a clean generalization estimate.",
        "",
        "## Campaign holdout (cold start)",
        "",
        f"Train rows: {campaign.get('train_rows', 'n/a')}; test rows: "
        f"{campaign.get('test_rows', 'n/a')}; held-out campaigns: "
        f"{len(campaign.get('test_campaigns', []))}.",
        "",
    ]
    if campaign.get("models"):
        lines.extend([_metric_table(campaign["models"]), ""])
    case = metrics.get("case_holdout", {})
    lines.extend(
        [
            "## Warm-start case holdout",
            "",
            "Cases are held out while campaign history remains available. This "
            "tests a new request for an existing campaign and is where partial "
            "pooling can be evaluated; it is not an unseen-campaign result.",
            "",
            f"Train rows: {case.get('train_rows', 'n/a')}; test rows: "
            f"{case.get('test_rows', 'n/a')}; held-out campaigns represented: "
            f"{len(case.get('test_campaigns', []))}.",
            "",
        ]
    )
    if case.get("models"):
        lines.extend([_metric_table(case["models"]), ""])
    lines.extend(["## Temporal holdout", ""])
    if temporal.get("models"):
        lines.extend(
            [
                f"Train rows: {temporal.get('train_rows', 'n/a')}; test rows: "
                f"{temporal.get('test_rows', 'n/a')}; test campaigns: "
                f"{len(temporal.get('test_campaigns', []))}.",
                "",
                _metric_table(temporal["models"]),
                "",
            ]
        )
    else:
        lines.extend(["Temporal holdout could not be evaluated.", ""])
    lines.extend(
        [
            "## Uncertainty and secondary-risk model",
            "",
            f"80% quantile interval coverage: {_fmt(quantile.get('coverage', float('nan')))} "
            f"(mean width {_fmt(quantile.get('mean_width', float('nan')))}; "
            f"test rows {quantile.get('test_rows', 'n/a')}).",
            "",
            f"80% split-conformal interval coverage: {_fmt(conformal.get('coverage', float('nan')))} "
            f"(fixed width {_fmt(conformal.get('width', float('nan')))}; "
            f"calibration rows {conformal.get('calibration_rows', 'n/a')}; "
            f"test rows {conformal.get('test_rows', 'n/a')}).",
            "",
            f"Secondary-limit classifier ROC AUC: {_fmt(secondary.get('roc_auc', float('nan')))}; "
            f"Brier: {_fmt(secondary.get('brier', float('nan')))}; "
            f"ECE: {_fmt(secondary.get('ece', float('nan')))}; "
            f"accuracy: {_fmt(secondary.get('accuracy', float('nan')))}; "
            f"base rate: {_fmt(secondary.get('base_rate', float('nan')))}.",
            "",
            f"Majority-class baseline Brier: "
            f"{_fmt((secondary.get('baselines') or {}).get('majority_class', {}).get('brier', float('nan')))}; "
            f"constant-prior baseline Brier: "
            f"{_fmt((secondary.get('baselines') or {}).get('constant_prior', {}).get('brier', float('nan')))}. "
            f"Beats majority Brier: `{secondary.get('beats_majority_brier')}`; "
            f"beats prior Brier: `{secondary.get('beats_prior_brier')}`. "
            "The classifier remains disabled for financial decisions regardless "
            "of these diagnostics.",
            "",
            "## Observed spend response",
            "",
            f"Response-curve points: {curve.get('points', 0)}. "
            "`causal_identified` is `false`: the supplied data has no "
            "within-cell spend variation, so these are observed cross-sectional "
            "associations, not marginal or causal response estimates. This is "
            "not causal evidence.",
            "",
            "## Caveats",
            "",
            "- 30 synthetic campaigns and roughly one thousand eligible labelled "
            "deliveries cannot establish production generalization.",
            "- The point model uses observed delivery spend and engagement as "
            "features. It is historical performance estimation, not a future "
            "pre-delivery prediction, and it must not be interpreted as a "
            "structural spend-response or incremental-lift model.",
            "- A/B evidence is sparse relative to the 500 scored requests; the "
            "model cannot manufacture causal evidence where none exists.",
            "- The model is not connected to allocation in Stage 1. The "
            "deterministic planner and published output contract remain the "
            "source of truth.",
            "",
            "## Reproduction",
            "",
            "```text",
            "python -m orchestrate.ml.training --dataset-dir dataset "
            "--artifacts code/orchestrate/ml/artifacts "
            "--report code/evaluation/ml_validation.md",
            "```",
            "",
        ]
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def train_and_evaluate(
    dataset_dir: str | Path = "dataset",
    artifacts_dir: str | Path = DEFAULT_ARTIFACTS,
    report_path: str | Path | None = DEFAULT_REPORT,
    *,
    include_samples: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    frame = build_training_frame(dataset_dir, include_samples=include_samples)
    training = _training_rows(frame)
    if len(training) < 20:
        raise ValueError(f"too few training rows: {len(training)}")

    campaign_split = campaign_holdout(training, test_size=0.25, seed=7)
    case_split = case_holdout(training, test_size=0.25, seed=11)
    temporal_split = temporal_holdout(training, cutoff="2026-06-01")
    metrics: dict[str, Any] = {
        "dataset": {
            "rows": int(len(frame)),
            "deliveries": int(frame["delivery_id"].nunique()),
            "cases": int(frame["case_id"].nunique()),
            "campaigns": int(frame["campaign_id"].nunique()),
            "eligible_rows": int(frame["is_eligible"].sum()),
            "labelled_rows": int(frame[TARGET_OUTCOME].notna().sum()),
            "secondary_labelled_rows": int(frame[TARGET_SECONDARY_PASS].notna().sum()),
            "ab_rows": int(frame["has_ab"].sum()),
            "video_rows": int(frame["has_video_segments"].sum()),
            "outcome_report_max": str(frame["label_outcome_reported_on"].max()),
        },
        "campaign_holdout": _campaign_metrics(*campaign_split),
        "case_holdout": _campaign_metrics(*case_split),
        "temporal_holdout": _campaign_metrics(*temporal_split),
        "uncertainty": _uncertainty_metrics(training),
        "secondary": _secondary_metrics(frame),
    }

    selected_model = _select_model(metrics)
    metrics["selected_model"] = selected_model
    curve = EmpiricalResponseCurve.fit(training)
    metrics["response_curve"] = {
        "causal_identified": curve.causal_identified,
        "caveat": curve.caveat,
        "points": len(curve.points),
    }

    point_model, interval_model, lower_model, upper_model = _fit_final_model(
        training, selected_model
    )

    secondary_model = None
    secondary_work = frame[
        frame["is_eligible"].eq(1) & frame[TARGET_SECONDARY_PASS].notna()
    ]
    if not secondary_work.empty and secondary_work[TARGET_SECONDARY_PASS].nunique() >= 2:
        try:
            secondary_model = secondary_classifier()
            secondary_model.fit(
                model_frame(secondary_work),
                secondary_work[TARGET_SECONDARY_PASS].to_numpy(dtype=int),
            )
        except ValueError:
            secondary_model = None

    metadata = {
        "model_version": MODEL_VERSION,
        "artifact_schema_version": "2",
        "dataset_fingerprint": _fingerprint_files(
            sorted(Path(dataset_dir).glob("*.csv"))
        ),
        "code_fingerprint": _fingerprint_files(
            sorted(Path(__file__).resolve().parent.glob("*.py"))
        ),
        "training_frame_fingerprint": hashlib.sha256(
            json.dumps(
                {
                    "columns": list(frame.columns),
                    "rows": int(len(frame)),
                    "deliveries": int(frame["delivery_id"].nunique()) if "delivery_id" in frame else None,
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest(),
        "selected_model": selected_model,
        "target": TARGET_OUTCOME,
        "secondary_target": TARGET_SECONDARY_PASS,
        "target_semantics": TARGET_SEMANTICS,
        "prediction_context": PREDICTION_CONTEXT,
        "causal_identified": CAUSAL_IDENTIFIED,
        "decision_use": "historical_performance_only_not_future_incremental_allocation",
        "secondary_decision_use": "disabled_until_majority_and_prior_baselines_are_beaten",
        "feature_columns": list(FEATURES),
        "pre_decision_features": list(PRE_DECISION_FEATURES),
        "post_delivery_features": list(POST_DELIVERY_FEATURES),
        "categorical_features": list(CATEGORICAL_FEATURES),
        "numeric_features": list(NUMERIC_FEATURES),
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_rows": int(len(frame)),
        "training_rows": int(len(training)),
        "training_campaigns": int(training["campaign_id"].nunique()),
        "training_cases": int(training["case_id"].nunique()),
        "include_samples": bool(include_samples),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "sklearn": sklearn.__version__,
        "validation_design": {
            "campaign_holdout": "whole-campaign GroupShuffleSplit, test_size=0.25",
            "case_holdout": "whole-case GroupShuffleSplit, test_size=0.25; warm-start only",
            "temporal_holdout": "delivery_date < 2026-06-01 train; later test",
            "interval": "80% split-conformal interval, calibration campaigns disjoint from fit campaigns",
            "secondary": "campaign holdout classifier with calibration",
        },
        "interval_method": "split_conformal_absolute_residual",
        "interval_width": float(interval_model.width),
        "limitations": [
            "historical performance association, not future incremental lift",
            "uses realised delivery spend and engagement; not available before delivery",
            "no within-cell spend variation",
            "30 synthetic campaigns",
            "post-delivery features make this unsuitable for pre-decision allocation",
            "not wired into allocation or financial decisions",
        ],
    }

    artifacts = Path(artifacts_dir)
    _save_artifacts(
        artifacts,
        point_model,
        interval_model,
        lower_model,
        upper_model,
        secondary_model,
        curve,
        metadata,
        metrics,
    )
    if report_path is not None:
        write_report(Path(report_path), metadata, metrics)
    return metadata, metrics


def _fingerprint_files(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        if path.is_file():
            digest.update(path.name.encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", default="dataset")
    parser.add_argument("--artifacts", default=str(DEFAULT_ARTIFACTS))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--include-samples", action="store_true")
    args = parser.parse_args()
    metadata, metrics = train_and_evaluate(
        args.dataset_dir,
        args.artifacts,
        args.report,
        include_samples=args.include_samples,
    )
    print(
        json.dumps(
            {
                "model_version": metadata["model_version"],
                "selected_model": metadata["selected_model"],
                "training_rows": metadata["training_rows"],
                "campaign_mae": metrics["campaign_holdout"]
                .get("models", {})
                .get(metadata["selected_model"], {})
                .get("mae"),
                "interval_coverage": metrics["uncertainty"]
                .get("conformal", {})
                .get("coverage"),
                "secondary_auc": metrics["secondary"].get("roc_auc"),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

