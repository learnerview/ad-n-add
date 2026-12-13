# Stage 1 ML validation

Model version: `stage1-delivery-outcome-1.1.0`  
Selected model: `hist_gradient_boosting_poisson`  
Dataset rows: 1584  
Training rows: 1085  
Training campaigns: 30  

## Scope and leakage controls

The unit is a campaign delivery. Labels are produced by the production `MetricEngine`, so event matching, settlement, pending/partial-window handling, and latest-visible-report selection match the planner. Only confirmed snapshots become labels; pending or unsettled reports remain unlabelled. A/B, video, and ad-limit features are filtered to each request's `as_of` before aggregation. Peer ads, uncased scopes, and campaign ads outside their request case are excluded. Training uses eligible deliveries with a non-null outcome and positive spend.

Campaign holdout keeps every test campaign out of training. A second temporal holdout trains before 2026-06-01 and tests later. The campaign/time confound in the supplied data means the temporal result must not be read as a clean generalization estimate.

## Campaign holdout (cold start)

Train rows: 794; test rows: 291; held-out campaigns: 8.

| Model | MAE | Median AE | RMSE | R2 | Spearman | Mean bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| global_rate_baseline | 33.5444 | 22.6362 | 47.2395 | 0.5890 | 0.8069 | -1.5432 |
| hist_gradient_boosting_poisson | 31.3766 | 19.6116 | 45.5557 | 0.6178 | 0.8324 | 1.8445 |
| hist_gradient_boosting_squared | 36.6157 | 24.8402 | 50.6777 | 0.5270 | 0.8098 | 10.1095 |
| median_baseline | 57.0893 | 52.0000 | 75.3280 | -0.0450 | n/a | -15.6392 |
| partial_pooling_baseline | 33.5444 | 22.6362 | 47.2395 | 0.5890 | 0.8069 | -1.5432 |
| random_forest | 31.9916 | 21.8366 | 45.1391 | 0.6247 | 0.8407 | 4.3546 |
| ridge | 51.7965 | 38.9601 | 68.8295 | 0.1275 | 0.5658 | -4.6825 |

## Warm-start case holdout

Cases are held out while campaign history remains available. This tests a new request for an existing campaign and is where partial pooling can be evaluated; it is not an unseen-campaign result.

Train rows: 818; test rows: 267; held-out campaigns represented: 30.

| Model | MAE | Median AE | RMSE | R2 | Spearman | Mean bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| global_rate_baseline | 36.0710 | 24.6585 | 52.1201 | 0.5379 | 0.7676 | -0.9674 |
| hist_gradient_boosting_poisson | 29.4887 | 18.4906 | 42.6721 | 0.6902 | 0.8517 | -4.0024 |
| hist_gradient_boosting_squared | 29.7411 | 17.3830 | 43.7403 | 0.6745 | 0.8527 | -2.3264 |
| median_baseline | 57.6067 | 43.0000 | 79.1786 | -0.0665 | n/a | -19.7715 |
| partial_pooling_baseline | 36.9005 | 25.3342 | 52.5403 | 0.5304 | 0.7749 | 0.0996 |
| random_forest | 31.1204 | 18.8735 | 46.0670 | 0.6390 | 0.8290 | -3.2134 |
| ridge | 32.8206 | 22.2714 | 45.7766 | 0.6435 | 0.8139 | -0.5949 |

## Temporal holdout

Train rows: 522; test rows: 563; test campaigns: 18.

| Model | MAE | Median AE | RMSE | R2 | Spearman | Mean bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| global_rate_baseline | 37.2782 | 27.0603 | 52.3874 | 0.5583 | 0.7869 | -4.9539 |
| hist_gradient_boosting_poisson | 36.1295 | 25.7065 | 51.7628 | 0.5688 | 0.8135 | -1.6239 |
| hist_gradient_boosting_squared | 36.4114 | 25.0243 | 50.5570 | 0.5886 | 0.8025 | -0.3033 |
| median_baseline | 65.9591 | 54.0000 | 88.7083 | -0.2665 | n/a | -40.6945 |
| partial_pooling_baseline | 39.4302 | 28.7449 | 55.6295 | 0.5019 | 0.7538 | -5.8053 |
| random_forest | 35.7356 | 25.8470 | 51.1857 | 0.5783 | 0.8088 | -8.8541 |
| ridge | 50.4765 | 42.0000 | 64.4873 | 0.3307 | 0.6785 | 7.1871 |

## Uncertainty and secondary-risk model

80% quantile interval coverage: 0.5245 (mean width 52.9105; test rows 286).

80% split-conformal interval coverage: 0.9196 (fixed width 74.4528; calibration rows 221; test rows 286).

Secondary-limit classifier ROC AUC: 0.7756; Brier: 0.0567; ECE: 0.0522; accuracy: 0.9300; base rate: 0.9367.

Majority-class baseline Brier: 0.0633; constant-prior baseline Brier: 0.0593. Beats majority Brier: `True`; beats prior Brier: `True`. The classifier remains disabled for financial decisions regardless of these diagnostics.

## Observed spend response

Response-curve points: 10. `causal_identified` is `false`: the supplied data has no within-cell spend variation, so these are observed cross-sectional associations, not marginal or causal response estimates. This is not causal evidence.

## Caveats

- 30 synthetic campaigns and roughly one thousand eligible labelled deliveries cannot establish production generalization.
- The point model uses observed delivery spend and engagement as features. It is historical performance estimation, not a future pre-delivery prediction, and it must not be interpreted as a structural spend-response or incremental-lift model.
- A/B evidence is sparse relative to the 500 scored requests; the model cannot manufacture causal evidence where none exists.
- The model is not connected to allocation in Stage 1. The deterministic planner and published output contract remain the source of truth.

## Reproduction

```text
python -m orchestrate.ml.training --dataset-dir dataset --artifacts code/orchestrate/ml/artifacts --report code/evaluation/ml_validation.md
```
