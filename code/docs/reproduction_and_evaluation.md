# Reproduction, Evaluation, and Release Evidence

This document states exactly what was run, how to repeat it, what each score
means, and what it does not prove. It is the reference for evaluation claims
and interview answers.

## The three data roles

| Data | Intended role | What it can establish |
| --- | --- | --- |
| 37 `sample_marketing_requests.csv` rows plus `sample_output.csv` | Public worked examples and compatibility regressions | Whether the implementation reproduces the supplied examples and output details. These were available during development; they are not a holdout. |
| 500 `marketing_requests.csv` rows | Full scored challenge run | Row coverage, valid schema, cutoff use, citations, metric recomputation, eligibility/cap/limit checks, and budget reconciliation. The participant has no gold plan labels, so this run cannot establish accuracy or business lift. |
| Future production pilot | Not included in this repository | Requires prospective, reviewed data, controlled experiments, independent outcomes, and monitoring before making a lift or ROI claim. |

The sample output is not included in the decision-agent prompt. The 37 public
examples are nevertheless not independent test data because they were
available to the developer. Report sample results as regression compatibility,
never as generalization.

## Reproduce the release run

Run these commands from the repository root in an environment with the
dependencies in `code/requirements.txt` installed:

```powershell
python code/main.py --check
python code/main.py --no-llm --quality
python -m pytest code/tests -q
python -m ruff check code
```

`--no-llm` disables hosted inference even if a provider key is present. The
full scored command generates root `output.csv` and refreshes:

- `code/evaluation/evaluation.md`: one independent verdict per scored case;
- `code/evaluation/agent_traces.jsonl`: one execution record per scored case;
- `code/evaluation/usage_report.md`: actual model calls, tokens, failures,
  cache hits, and estimated cost for that run;
- `code/evaluation/quality_metrics.md`: worked-example compatibility plus
  full-run compliance totals.

The release command does **not** make a live Groq request. To exercise the
agentic mode against approved data, configure `ORCHESTRATE_LLM_PROVIDER=groq`,
`ORCHESTRATE_LLM_BASE_URL=https://api.groq.com/openai/v1`,
`ORCHESTRATE_LLM_MODEL` to a supported model, and `ORCHESTRATE_API_KEY` from a
secret manager, then run a small reviewed pilot first. Do not copy real keys
into a terminal transcript, logs, source control, or an archive. Confirm
`trace.agentic_decision.mode` and usage counts; `--no-llm` or successful
generation alone is not evidence that the agent ran.

The Groq adapter tests use a mocked HTTP transport and a synthetic test key;
they verify request construction, JSON mode, retries, and token accounting
without sending credentials or campaign data to Groq. They do not validate
live availability, model quality, or latency. The configured
`openai/gpt-oss-20b` model is documented as text-input-only, so the client skips
image requests for that model; visual semantics remain limited to local
measured metadata. The local rate table does not price this model and will
report live-call cost as unavailable rather than zero. See the [Groq model
specification](https://console.groq.com/docs/model/openai/gpt-oss-20b).

For a quick offline smoke test:

```powershell
python code/main.py --input sample --limit 5 --no-llm --out sample-smoke.csv
```

Do not use a limited smoke run as the scored full-run report.

## Release-run facts

The current packaged `output.csv` was produced by submitting all 500 case IDs
to `POST /v1/plans/batch` through FastAPI `TestClient` with hosted inference
disabled, then serializing the returned plans with the solution's CSV writer.
The API batch ran at `2026-12-13T07:20:25Z`; evaluator and usage reports were
generated at approximately `2026-12-13T07:20:28Z`. The CLI command above is the
documented offline reproduction path and uses the same planning service. The
recorded API-run result is:

| Check | Result | Interpretation |
| --- | ---: | --- |
| Scored requests / unique case IDs | 500 / 500 | Complete and unique row coverage. |
| Contract-valid plans | 500 / 500 | The generated output met the current structural checks. |
| Independent evaluator | 500 / 500 | The evaluator found no implemented-rule violations; it is not a hidden-gold accuracy score. |
| Budget reconciliation | 500 / 500 | Allocated plus unallocated dollars matched each request within the documented tolerance. |
| Allocations | 597 | Count of emitted placement records, not a quality score. |
| Decision metrics | 1,107 | Count of emitted candidate metric records. |
| Creative recommendations / comparisons | 210 / 222 | Output coverage counts, not correctness rates. |
| Evidence references | 4,432 | Count of cited source records. |
| Requested / allocated / unallocated | `$70,136 / $63,730 / $6,406` | Totals across the 500 requests. |
| Agentic decisions / local fallbacks | `0 / 500` | This output did not use a hosted model. |
| Hosted calls / tokens / estimated cost | `0 / 0 / $0` | Actual usage report for this run, not a model cost estimate. |

The supplied worked-example regression currently reports exact allocation sets
for 37/37 cases, exact amounts for 59/59 matching allocations, exact
unallocated amounts for 37/37 cases, and 100% agreement on the compared
primary/secondary metric values and statuses. The evidence-reference match is
99.45% precision and 95.61% recall (97.49% F1) against those examples. These
numbers describe compatibility with the published examples only.

## How to read each evaluator result

The independent evaluator reloads the source data and checks, case by case:

- one plan for the requested case and no unknown/duplicate plan rows;
- valid allocation and metric structures;
- client campaign ads, request scopes, and eligible placement status;
- positive, finite amounts; per-ad and aggregate scope caps;
- confirmed primary outcomes and confirmed secondary metrics that meet the
  request limit;
- decision metric keys and values recomputed from cutoff-safe raw records;
- allocation plus unallocated budget reconciliation;
- comparison structure, evidence IDs, and required proposed-test decision
  rules;
- creative recommendation sources and required output fields.

`evaluation.md` is a compliance audit of those implemented checks, not a
human preference score. The evaluator cannot know whether a future campaign
will earn more revenue, whether a copy concept is persuasive, or whether the
historical allocation policy generalizes.

The `--quality` report compares 37 generated plans with the public reference
plans. It reports micro-F1 for funded `(case_id, ad_id, scope_id)` sets,
precision, recall, exact-plan match, and numerical tolerances. It is not a
production classification benchmark. The runtime has a separate policy:
fail closed on funding if required evidence is missing or the secondary limit
is not confirmed. This intentionally prioritizes avoiding unsupported spend;
false-negative opportunity cost is tracked through unallocated budget and
eligible alternatives, not by weakening the limit.

## Repeatable engineering checks

The current source validation command is:

```powershell
python -m pytest code/tests -q
```

The release suite includes cutoff/metric/limit tests, reference-plan
regressions, grounding and critic checks, and mocked agent tests. Agent tests
prove that a structured model response can use a tool and influence a
priority, and that unknown candidates or mismatched evidence citations fall
back. Mock tests do not establish hosted-model quality or hallucination rate.

Static style check:

```powershell
python -m ruff check code
```

The container smoke test is separate. The Docker CLI was present, but the
Docker Desktop daemon endpoint was unavailable for this release verification,
so no fresh image build was validated. `docker compose config --quiet` did
pass, validating the Compose configuration without starting a container.
Build and test the image in the target CI environment before deployment.

## Reporting policy: run facts versus claims

| Safe statement | Not established by that statement |
| --- | --- |
| "The evaluator passed 500/500." | Hidden-case correctness, business lift, or causal impact. |
| "All 37 worked examples matched." | Generalization to unseen requests; the examples were public and used during development. |
| "The agentic path passed mocked tests." | Quality of Groq or another hosted model on the full workload. |
| "The budget and caps reconcile." | That spending the entire budget is wise; unsupported residual funds remain unallocated. |
| "The experiment interval excluded zero." | A causal effect, a pre-registered significance test, or adequate power. |

If any prompt, model, feature, threshold, dependency, or allocation rule
changes, rerun the tests and full release command, then replace the evaluation,
trace, usage, and quality reports with outputs from that exact run. Do not
combine metrics or token counts from different runs.

## Evidence for an interview

Use this exact pattern rather than approximate claims:

1. State the command that was run.
2. State the mode (`local_evidence_fallback` or `agentic`) from the generated
   trace, not from environment configuration.
3. Quote the exact row count, evaluator result, test count, and usage report
   from the same run.
4. State what the test did not measure.
5. Point to [the decision reference](decision_reference.md) for formulas,
   boundaries, and exact thresholds.
