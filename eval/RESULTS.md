# Evaluation results (phase 8)

30 labelled incidents were injected into the live demo service overnight on 14-15 December 2026
(run `2026-12-15`, 6 h 20 min unattended). Each incident was diagnosed by the production agent (real CloudWatch alarm,
Telegram message) and, with the fault still active, by four more variants of the agent on the same
evidence. Total Bedrock cost of the whole evaluation: **0.60 USD**.

**Production agent (v2 + tools + runbook RAG, Amazon Nova 2 Lite):**

- **Exact root cause in 22 of 30 incidents** (16 of the 18 plain faults, 6 of the 12 traps).
- **88 s median from fault to Telegram message** (p90 95 s); the agent itself takes 5 s, the rest is the CloudWatch alarm.
- **0.0047 USD per diagnosis** on average.

## How it was measured

- **Scenarios** ([scenarios.toml](scenarios.toml)): 6 timeout, 6 IAM, 4 throttling, 5 code error,
  5 configuration, 2 with two faults at once and 2 controls with nothing broken. 12 are traps: unrelated
  warnings in the logs, a misleading "timeout" warning, a wrong table name that AWS reports as
  AccessDenied, two faults at once, and healthy service with a synthetic alarm.
- **Runner** ([run.py](run.py)): break the demo, send traffic, wait for the production diagnosis,
  run the other variants in eval mode (no Telegram, no lock), fix, wait 11 min so logs never mix.
- **Variants**: v1 = one model call with fixed evidence; v2 = agent that chooses its tools (logs,
  metrics, function config, IAM simulation); + RAG = it can also search the runbooks. Models: Amazon
  Nova Micro, Nova 2 Lite and Nova Pro (EU inference profiles). Claude models were not available on
  this AWS account.
- **Scoring** ([scores.csv](scores.csv)): category is checked automatically against the label. Root
  cause and fix are scored 0-2 each (0 wrong, 1 partial or generic, 2 exact and would fix it), with a
  one-line reason for every one of the 150 diagnoses. The first pass was done by Claude (Anthropic)
  with that rubric; a sample of 20 was then checked by hand.
- **Cost**: tokens x Bedrock on-demand price in eu-west-1 (AWS Price List API, 2026-12-14). Lambda,
  DynamoDB and S3 Vectors are negligible.

Reproduce the tables: `python eval/report.py --run-id 2026-12-15`. Every row in
[results/2026-12-15.jsonl](results/2026-12-15.jsonl) links to the stored diagnosis (`pk` in the
`incident-agent-diagnoses` table).

## Results

### Accuracy and cost per variant

| Variant | Exact root cause | Category | Traps (12) | Root cause (0-60) | Fix (0-60) | Right runbook | Mean cost | Median agent time |
|---|---|---|---|---|---|---|---|---|
| v1 (fixed evidence), Nova 2 Lite | **15/30** | 25/30 | 9/12 | 42 | 43 | n/a | 0.0010 USD | 1.1 s |
| v2 tools, no RAG, Nova 2 Lite | **15/30** | 25/30 | 9/12 | 42 | 44 | n/a | 0.0032 USD | 3.4 s |
| v2 tools + RAG, Nova Micro | **19/30** | 24/30 | 7/12 | 43 | 41 | 22/30 | 0.0006 USD | 5.5 s |
| v2 tools + RAG, Nova Pro | **18/30** | 23/30 | 7/12 | 40 | 42 | 22/30 | 0.0104 USD | 6.1 s |
| v2 tools + RAG, Nova 2 Lite (production) | **22/30** | 23/30 | 7/12 | 47 | 46 | 20/30 | 0.0047 USD | 5.1 s |

### Time

| Time (n=28 real incidents) | Median | p90 | Max |
|---|---|---|---|
| Fault -> alarm (CloudWatch) | 82 s | 87 s | 100 s |
| Agent (production) | 5 s | 6 s | 10 s |
| Fault -> diagnosis saved and sent | 88 s | 95 s | 106 s |

### Confusion matrix (production: v2 + RAG, Nova 2 Lite)

| Real \ Predicted | timeout | permisos | throttling | error_codigo | configuracion | desconocido |
|---|---|---|---|---|---|---|
| timeout | 6 |  |  |  |  |  |
| permisos |  | 6 |  |  |  |  |
| throttling |  |  | 4 |  |  |  |
| error_codigo |  |  |  | 2 | 3 |  |
| configuracion |  | 3 |  |  | 2 |  |
| timeout+permisos |  | 2 |  |  |  |  |
| desconocido | 1 |  |  |  |  | 1 |

Total Bedrock cost of the evaluation: 0.60 USD


## What the numbers say

1. **Category accuracy alone is misleading.** The variants without runbooks get the category right
   more often (25/30), but they explain the cause exactly in only 15/30: for a timeout they say
   "it exceeded 3 s, raise the timeout", for throttling "too much load, raise concurrency". With
   tools and runbooks the agent finds *why* (a slow dependency, reserved concurrency set to 0) and
   proposes the right fix.
2. **The mid-size model is the best trade-off.** Nova Pro costs 2.2x more than Nova 2 Lite and scores
   lower; Nova Micro is 8x cheaper and close behind, but it invented an S3 permission problem on a
   healthy service and twice blamed the account concurrency quota.
3. **Retrieval can also hurt.** Runbooks are retrieved by similarity, and a close-but-wrong runbook
   pulls the model with it (see the failures below).

## Failures analysed

**1. A wrong table name looks like a permission problem (config-01, 02, 05; 0/15 across all variants).**
`TABLE_NAME` was changed by hand to `incident-agent-items-v2`, a table that does not exist. IAM is
evaluated before AWS checks that the resource exists, so the logs say `AccessDenied ... dynamodb:Scan
on incident-agent-items-v2`. Every variant proposed granting Scan on that table, which would only
turn the error into `ResourceNotFoundException`. The clues were there (the `-v2` suffix, a
`LastModified` minutes before the alarm) but the IAM runbook does not tell the agent to check that the
resource exists before asking for a permission.

**2. A runbook pulled code errors into "configuration" (code-01, 02, 03 in production).** The cause
text was right (`KeyError: 'price'` in `apply_vat`), but the category was `configuracion`: the
configuration runbook lists "`KeyError` during init" as a symptom, and similarity search ranked it
first for any `KeyError`. v1, which sees no runbooks, got all five code errors right.

**3. Inventing a cause on a healthy service (control-01).** With nothing broken, production v2 found a
runbook about low memory, matched it to normal memory usage and suggested raising memory with
confidence "alta". v1, v2 without RAG and Nova Micro answered `desconocido`, as expected.

Also: in throttle-02 production cited the DynamoDB throttling runbook (wrong service), and in both
two-fault scenarios every variant reported only the AccessDenied half and missed the timeouts.

## Limitations

- One run per scenario: model answers vary between runs, so differences of 1-2 points are noise.
- The same person wrote the scenarios, the labels, the runbooks and the agent.
- 30 incidents on one small demo service, with injected faults; real incidents are messier.

## Next

Phase 9 fixes the three failures above (resource-exists check in the IAM runbook, a stricter
configuration runbook, and "no evidence means desconocido" in the prompt) and re-runs the affected
scenarios to measure the change.
