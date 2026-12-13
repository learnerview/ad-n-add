# Stage 1 ML validation

Model version: `stage1-delivery-outcome-1.0.0`  
Selected model: `hist_gradient_boosting_poisson`  
Dataset rows: 1584  
Training rows: 1085  
Training campaigns: 30  

## Scope and leakage controls

The unit is a campaign delivery. Each label is the latest non-null outcome report visible on or before that request's `as_of`; no future report or settlement is used. Peer ads, uncased scopes, and campaign ads outside their request case are excluded. Training uses eligible deliveries with a non-null outcome and positive spend.

Campaign holdout keeps every test campaign out of training. A second temporal holdout trains before 2026-06-01 and tests later. The campaign/time confound in the supplied data means the temporal result must not be read as a clean generalization estimate.

## Campaign holdout (cold start)

Train rows: 794; test rows: 291; held-out campaigns: 8.

| Model | MAE | Median AE | RMSE | R2 | Spearman | Mean bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| global_rate_baseline | 33.5444 | 22.6362 | 47.2395 | 0.5890 | 0.8069 | -1.5432 |
| hist_gradient_boosting_poisson | 31.8625 | 21.0637 | 46.2992 | 0.6052 | 0.8252 | 1.9640 |
| hist_gradient_boosting_squared | 36.3750 | 25.5841 | 50.5228 | 0.5299 | 0.7990 | 9.6619 |
| median_baseline | 57.0893 | 52.0000 | 75.3280 | -0.0450 | n/a | -15.6392 |
| partial_pooling_baseline | 33.5444 | 22.6362 | 47.2395 | 0.5890 | 0.8069 | -1.5432 |
| random_forest | 32.1815 | 21.9834 | 45.2702 | 0.6226 | 0.8389 | 3.7739 |
| ridge | 51.0526 | 36.0053 | 67.8338 | 0.1526 | 0.5763 | -4.4104 |

## Warm-start case holdout

Cases are held out while campaign history remains available. This tests a new request for an existing campaign and is where partial pooling can be evaluated; it is not an unseen-campaign result.

Train rows: 818; test rows: 267; held-out campaigns represented: 30.

| Model | MAE | Median AE | RMSE | R2 | Spearman | Mean bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| global_rate_baseline | 36.0710 | 24.6585 | 52.1201 | 0.5379 | 0.7676 | -0.9674 |
| hist_gradient_boosting_poisson | 28.8646 | 18.5368 | 41.9185 | 0.7011 | 0.8557 | -4.4732 |
| hist_gradient_boosting_squared | 29.2248 | 17.1132 | 42.8750 | 0.6873 | 0.8534 | -2.6861 |
| median_baseline | 57.6067 | 43.0000 | 79.1786 | -0.0665 | n/a | -19.7715 |
| partial_pooling_baseline | 36.9005 | 25.3342 | 52.5403 | 0.5304 | 0.7749 | 0.0996 |
| random_forest | 30.9145 | 18.6650 | 45.7050 | 0.6446 | 0.8296 | -2.9564 |
| ridge | 32.4599 | 21.7713 | 45.4383 | 0.6488 | 0.8136 | -0.8297 |

## Temporal holdout

Train rows: 522; test rows: 563; test campaigns: 18.

| Model | MAE | Median AE | RMSE | R2 | Spearman | Mean bias |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| global_rate_baseline | 37.2782 | 27.0603 | 52.3874 | 0.5583 | 0.7869 | -4.9539 |
| hist_gradient_boosting_poisson | 36.5201 | 25.1774 | 51.6592 | 0.5705 | 0.8164 | 0.6682 |
| hist_gradient_boosting_squared | 35.4842 | 23.5991 | 49.3222 | 0.6085 | 0.8130 | 2.8161 |
| median_baseline | 65.9591 | 54.0000 | 88.7083 | -0.2665 | n/a | -40.6945 |
| partial_pooling_baseline | 39.4302 | 28.7449 | 55.6295 | 0.5019 | 0.7538 | -5.8053 |
| random_forest | 35.7820 | 26.1685 | 51.0366 | 0.5808 | 0.8080 | -8.4956 |
| ridge | 52.4620 | 43.1881 | 66.6258 | 0.2855 | 0.6676 | 11.2664 |

## Uncertainty and secondary-risk model

80% quantile interval coverage: 0.5280 (mean width 53.4697; test rows 286).

80% split-conformal interval coverage: 0.9091 (fixed width 76.6559; calibration rows 221; test rows 286).

Secondary-limit classifier ROC AUC: 0.7011; Brier: 0.0657; ECE: 0.0737; accuracy: 0.9333; base rate: 0.9367.

## Observed spend response

Response-curve points: 10. `causal_identified` is `false`: the supplied data has no within-cell spend variation, so these are observed cross-sectional associations, not marginal or causal response estimates.

## Caveats

- 30 synthetic campaigns and roughly one thousand eligible labelled deliveries cannot establish production generalization.
- The point model uses observed delivery spend and engagement as features. It is not causal and must not be interpreted as a structural spend-response model.
- A/B evidence is sparse relative to the 500 scored requests; the model cannot manufacture causal evidence where none exists.
- The model is not connected to allocation in Stage 1. The deterministic planner and published output contract remain the source of truth.

## Reproduction

```text
python -m orchestrate.ml.training --dataset-dir dataset --artifacts code/orchestrate/ml/artifacts --report code/evaluation/ml_validation.md
```
