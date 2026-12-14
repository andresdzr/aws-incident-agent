# aws-incident-agent

An event-driven AI agent that diagnoses AWS Lambda incidents and sends a root-cause
summary to Telegram about 80 seconds after an alarm fires.

**Live demo:** break it yourself at
[andres-diaz.com/projects/incident-agent](https://andres-diaz.com/projects/incident-agent).
Pick a fault, and about two minutes later the agent's diagnosis appears on the page.

[Leer en español](README.es.md)

![Telegram message with a timeout diagnosis](docs/img/telegram-timeout.png)

## How it works

```mermaid
flowchart LR
    client["Client"] -->|HTTP| api["API Gateway<br/>HTTP API"]
    api --> demo["Lambda<br/>demo-app"]
    demo --> items[("DynamoDB<br/>items")]
    demo -. metrics .-> alarms["CloudWatch<br/>Alarms"]
    alarms -->|state change| rule["EventBridge<br/>rule"]
    rule --> agent["Lambda<br/>diagnoser"]
    agent -->|read-only tool calls| cw["CloudWatch Logs, Metrics,<br/>Lambda and IAM APIs"]
    agent -->|Converse API| bedrock["Amazon Bedrock<br/>Nova 2 Lite"]
    agent --> telegram["Telegram"]
    agent --> diagnoses[("DynamoDB<br/>diagnoses")]
    rule -. delivery failed .-> dlq["SQS DLQ"]
    agent -. failed after retry .-> dlq
    agent -->|search_runbooks| vectors[("S3 Vectors<br/>runbook index")]
    repo["runbooks/*.md"] -->|deploy: Titan V2 embeddings| vectors
    agent -. query embedding .-> titan["Bedrock<br/>Titan Embeddings V2"]
```

1. A demo app (API Gateway + Lambda + DynamoDB) can be broken on purpose with
   `scripts/break.ps1`. Three faults: `timeout`, `iam` (a missing permission) and
   `throttle` (reserved concurrency set to 0).
2. CloudWatch alarms on `Errors`, `Duration` and `Throttles` change to `ALARM`.
3. EventBridge sends the state change to the `diagnoser` Lambda.
4. The agent takes a 5-minute lock per function in DynamoDB, so the alarms
   a single fault raises become one incident.
5. Amazon Nova 2 Lite investigates with five read-only tools (Bedrock Converse
   tool use): logs, metrics, function configuration, the role's IAM policy
   (including an `iam:SimulatePrincipalPolicy` check) and `search_runbooks`, a
   semantic search over the team's runbooks in S3 Vectors. The loop is capped at 6
   tool calls and 45 s. The diagnosis must name the runbook it follows, and only a
   runbook the search actually returned is accepted. Setting `agent_version = "v1"`
   sends a fixed evidence bundle in a single call instead.
6. It validates the JSON diagnosis, stores it with the tools used, latency, tokens
   and cost, and sends it to Telegram.
7. Runbooks live in `runbooks/*.md`. On every deploy, `scripts/ingest_runbooks.py`
   splits them by section, embeds each chunk with Titan Text Embeddings V2 (1024
   dimensions) and upserts it into the S3 Vectors index, deleting chunks that no
   longer exist. Editing a runbook and merging is enough to update the agent.

## Public live demo

The portfolio page calls a separate, public HTTP API. A visitor's click breaks the
real demo app, and the page polls until the diagnosis is stored.

```mermaid
flowchart LR
    web["andres-diaz.com"] -->|POST /demo/break<br/>GET /demo/status/id| papi["HTTP API<br/>public-demo"]
    papi --> pdemo["Lambda<br/>public-demo"]
    pdemo -->|lock + daily quota| diagnoses[("DynamoDB<br/>diagnoses")]
    pdemo -->|inject fault| demo["demo-app<br/>(SSM flag or concurrency 0)"]
    pdemo -->|one-shot schedule| sched["EventBridge<br/>Scheduler"]
    sched -->|fix after 4 min| pdemo
```

- **One demo at a time.** A conditional `PutItem` lock lasts 13 minutes: long enough
  for the fix, for the alarm to return to `OK`, and for the next diagnosis not to see
  this demo's logs. A second visitor gets `409` with the running demo's ID and the page
  follows that one instead.
- **Daily quota.** 10 demos per UTC day, with an atomic counter (`429` when spent).
  Worst case is about $0.05 a day in Bedrock.
- **It always heals.** Before injecting the fault, the API creates a one-shot
  EventBridge Scheduler schedule that runs the fix 4 minutes later and then deletes
  itself, so the demo recovers even if the visitor closes the tab.
- **Small attack surface.** CORS only allows the portfolio domain, `POST /demo/break`
  is throttled to 1 request/s (burst 2), the status route only accepts 32-character
  hex IDs, and the `traffic` and `fix` actions cannot be reached through the API.
  The Lambda can only touch the demo app, its own schedules (`incident-agent-demo-fix-*`)
  and pass one role, only to EventBridge Scheduler.
- **Phase is derived, not stored.** `GET /demo/status` checks the alarm state and
  looks for a diagnosis newer than the demo's start, so the diagnoser needs no change.


Live runs on 2026-12-12, one injected fault each, tool-using agent with runbooks:

| Fault | HTTP | Category / confidence | Runbook cited | Root cause found | Tools | Cost |
| --- | --- | --- | --- | --- | --- | --- |
| `throttle` | 503 | `throttling` / high | `lambda-throttling-reserved-concurrency` | Yes: function disabled by reserved concurrency 0, fix with `delete-function-concurrency` | 4 | $0.0033 |
| `iam` | 500 | `permisos` / high | `iam-access-denied-missing-action` | Yes: action, table and minimal fix, confirmed with a policy simulation | 5 | $0.0050 |
| `timeout` | 500 | `timeout` / high | `lambda-timeout-slow-dependency` | Partly: names a slow dependency as the likely cause but does not confirm it in the INFO logs | 3-5 | $0.0037-0.0041 |

From the public demo on 2026-12-14 (throttle, English output): category `throttling`
with high confidence, cause "reserved concurrency set to zero" confirmed with the
function config and the `Throttles`/`Invocations` metrics, right runbook, 5 tools,
$0.0040, 110 s from click to diagnosis. Two lessons from running it back to back:
the agent must only look at the last 10 minutes (an earlier timeout demo's logs
once turned a throttling incident into a wrong "raise the timeout" answer), and the
runbook must name the preferred fix, not just an acceptable one.

Before the runbooks (2026-12-11), the same agent read reserved concurrency 0 as
excess traffic and suggested raising concurrency; the runbook fixed that for about
$0.0003 more per diagnosis. Indexing all nine runbooks (45 chunks) costs 3,483
embedding tokens, under $0.0001. The fixed-evidence v1 agent costs about $0.001 per
diagnosis and gets the same categories with fewer clues.

Other measurements:

| Metric | Value |
| --- | --- |
| Alarm to EventBridge | ~80 s (CloudWatch evaluation) |
| Diagnosis time | 1.2-1.5 s (v1), 3.9-4.6 s (v2) |
| Messages per incident | 1, every time (duplicate alarms deduplicated) |
| Invalid model output | 1 in 6 runs, recovered by the Lambda retry |

## Design decisions

- **Nothing always on.** Every component is serverless and pay-per-use. The whole
  account runs under a 3 USD/month AWS Budget with four alerts.
- **One incident per function.** A conditional `PutItem` acts as a lock, so
  duplicate alarms never trigger duplicate Bedrock calls or messages.
- **Explicit failure handling.** If Bedrock fails, the lock is released and Lambda
  retries once; after that the event goes to an SQS dead-letter queue. If Telegram
  fails, the diagnosis is still stored with `notificado = false`.
- **Least privilege.** The agent role has one statement per API call it makes,
  scoped to `incident-agent-*` resources and to a single Bedrock model.
- **Read-only agent.** Every tool only reads, and a tool call is rejected unless it
  names an `incident-agent-*` resource, even if a log line tells the model otherwise.
- **Untrusted input.** Logs are passed to the model inside `<evidencias>` tags and
  treated as data. Only environment variable names, never values, leave the account.
- **Own RAG pipeline, not a Knowledge Base.** Chunking, embeddings and upserts are
  about 100 lines of Python, run in CI and unit-tested. The chunk text is stored as
  non-filterable vector metadata, so there is no extra S3 bucket: git is the source
  of truth for runbooks.
- **Citations are checked.** The model can only cite a runbook that a search in the
  same diagnosis returned; anything else is stored as `null`.
- **Public, but bounded.** The live demo is limited by a lock, a daily quota, API
  throttling and CORS, and it repairs itself on a schedule (see above).
- **No long-lived credentials.** GitHub Actions deploys through OIDC roles (plan on
  pull requests, apply on `main`). The Telegram token lives in SSM Parameter Store
  as a SecureString.

## Repository layout

```
app/demo_app/      Demo Lambda that can be broken on purpose
app/demo_api/      Public demo API: lock and quota, fault injection, scheduled fix
app/diagnoser/     The agent: alarm, evidence, tools, llm, notify, store, handler
infra/bootstrap/   State bucket, OIDC roles, applied once by hand
infra/main/        Everything else, applied by GitHub Actions
runbooks/          Markdown runbooks, indexed into S3 Vectors on deploy
scripts/           break.ps1, fix.ps1, send-requests.ps1, ingest_runbooks.py
tests/             pytest + moto, Bedrock and Telegram faked
```

## Run it yourself

Requirements: an AWS account, Terraform >= 1.10, Python 3.13, AWS CLI v2,
a Telegram bot.

1. Store the bot token and chat ID as SecureString parameters
   `/incident-agent/telegram/token` and `/incident-agent/telegram/chat_id`.
2. Apply `infra/bootstrap` locally (state bucket and GitHub OIDC roles).
3. In the GitHub repository, set the variables `AWS_REGION`, `AWS_PLAN_ROLE_ARN` and
   `AWS_DEPLOY_ROLE_ARN` (outputs of the bootstrap) and the secret `BUDGET_EMAIL`.
   Merge to `main` and the deploy workflow applies `infra/main`.
4. Break the demo, wait about two minutes, then fix it:

   ```powershell
   .\scripts\break.ps1 iam   # or timeout, throttle
   .\scripts\fix.ps1
   ```

Tests run offline: `pytest -q`. The public demo API URL is the Terraform output
`public_demo_api_url`; set your own domain in `public_demo_allowed_origins`.

## Roadmap

- Deterministic root-cause confirmation for timeouts: return the last log lines of
  the timed-out request alongside its `REPORT` line
- Evaluation set to compare models (Nova 2 Lite, Claude Haiku 5.5, Claude Sonnet 5.5)
  on accuracy, latency and cost
- Forced structured output (a `submit_diagnosis` tool) instead of parsing free text
