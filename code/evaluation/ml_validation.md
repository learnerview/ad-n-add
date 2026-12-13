# Predictive model boundary

The repository includes optional offline historical outcome-model training
and validation code. These models are not invoked by the campaign-planning
decision path and do not alter candidate eligibility, priorities, allocations,
or reported metrics.

This is intentional. The archive is observational, has limited campaign
coverage, and does not provide the within-cell spend variation needed to
identify incremental response to an additional dollar. A model trained to
predict historical outcomes would not by itself establish causal lift or a
business-optimal budget allocation.

## Appropriate current use

If a model is used for diagnostics, report its model version, training cutoff,
held-out campaigns/time periods, uncertainty interval, feature support, and
extrapolation risk. Label observed response curves non-causal. Do not present
the model as a causal response curve or feed unsupported predictions into the
allocator.

## Requirements before decision use

1. Define the intended population and decision estimand.
2. Collect randomized or otherwise credible budget variation.
3. Validate temporal and campaign holdouts and calibration.
4. Estimate uncertainty and support in each proposed market/channel.
5. Compare model decisions to a pre-registered business baseline.
6. Monitor realized outcomes, drift, and secondary-limit violations.
7. Preserve the current hard budget and eligibility controls.

Until those requirements are met, the agent uses evidence investigation and
candidate prioritization; the existing predictive artifacts remain
diagnostic-only.
