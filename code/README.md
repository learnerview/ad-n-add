# Campaign Evidence Agent

A runnable, evidence-grounded campaign planning agent for the December 2026
Orchestrate challenge. For each scored request it reconstructs what was known at
the `as_of` cutoff, recomputes the client's primary and secondary metrics,
allocates budget only to eligible and compliant placements, and emits the exact
`output.csv` contract plus an independent evaluation and usage report.

## Requirements

- Python 3.11 or newer (developed on 3.14).
- Runtime uses only the Python standard library (`csv`, `json`, `sqlite3`,
  `re`, `math`, `dataclasses`). No install step is required to reproduce the CSV.
- Optional: `pytest` for the regression suite. Optional: an OpenRouter/OpenAI
  compatible key for the vision/LLM helper; without a key the pipeline uses the
  deterministic fallback.

```text
# requirements.txt (test-only)
pytest>=8
```

## Reproduce the submitted CSV

Run from the repository root (the folder that contains `dataset/`):

```powershell
python code/main.py --no-llm
```

This writes `output.csv` at the repository root, one row per scored request, and
regenerates `code/evaluation/evaluation.md` and
`code/evaluation/usage_report.md`. Use `python code/main.py` (without
`--no-llm`) to enable the hosted LLM/vision helper when a key is configured; the
allocation and metric decisions stay deterministic either way.

Other entry points:

```powershell
python code/main.py --input sample --limit 5   # smoke test on worked samples
python -m pytest code/tests -q                 # regression + business-rule tests
```

## How decisions are made

1. **Evidence** (`orchestrate/evidence.py`): eligible scopes, campaign ads,
   deliveries on or before `as_of`, qualifying outcomes, secondary rates, and
   the effective spend cap (scope cap or the latest approved ad limit).
2. **Metrics** (`orchestrate/metrics.py`): per placement, latest reported
   snapshot before the cutoff; a metric is confirmed only when its result window
   has settled; secondary value is numerator/denominator and is compared with
   the client's operator and limit.
3. **Allocation** (`orchestrate/allocator.py`): greedy fill by efficiency
   (cost per outcome, confirmed outcomes, or net value) for `cost_per_outcome`
   and `max_confirmed_outcomes`; a reservation-aware full-budget pick when the
   request carries a per-unit incentive cost. Only compliant candidates are
   funded; leftover budget is reported as unallocated.
4. **Comparisons** (`orchestrate/comparisons.py`): completed A/B tests are
   reconstructed from their arms and delivery records at the cutoff; proposed
   tests state arms, the varied element, held-fixed factors, a decision rule,
   and estimated cost / budget fit when the request quotes prices.
5. **Creative** (`orchestrate/creative.py`): a recommendation is emitted only
   when the question asks for a creative change; the focused ad matches the
   requested surface (video opening, image, copy, or delivery message), with
   cited segment timestamps or copy.

## How the evaluator reviews decisions

`orchestrate/evaluator.py` does not trust the plan. It reloads eligibility,
caps, outcomes, and secondary rates from the SQLite sources and checks every
row for three things:

- **Evidence**: allocations name a campaign ad and a case-eligible scope;
  evidence references are present and well-formed.
- **Reasoning**: reported metric statuses and values match the independent
  recomputation; analyzed comparisons name their arms and a comparison id.
- **Decision**: scope caps, client budget (`allocations + unallocated ==
  budget`), and the secondary limit are respected.

`evaluation/evaluation.md` records one verdict per scored case with the issues
that failed; `evaluation/usage_report.md` records model calls, tokens, and cost
for the run that produced the submitted CSV.

## Determinism and cost

All scoring-critical decisions (eligibility, metrics, allocation, comparisons)
are deterministic and depend only on the supplied files at `as_of`. The LLM and
vision helpers are optional, used only to phrase image/creative descriptions
when a key exists; they are never required to reproduce `output.csv`. With no
key, the usage report shows zero model calls and zero cost, and the run is fully
reproducible from the inputs.
