# aws-incident-agent

An event-driven AI agent that diagnoses AWS Lambda incidents and sends a root-cause
summary to Telegram about 80 seconds after an alarm fires.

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
```

1. A demo app (API Gateway + Lambda + DynamoDB) can be broken on purpose with
   `scripts/break.ps1`. Three faults: `timeout`, `iam` (a missing permission) and
   `throttle` (reserved concurrency set to 0).
2. CloudWatch alarms on `Errors`, `Duration` and `Throttles` change to `ALARM`.
3. EventBridge sends the state change to the `diagnoser` Lambda.
4. The agent takes a 5-minute lock per function in DynamoDB, so the alarms
   a single fault raises become one incident.
5. Amazon Nova 2 Lite investigates with four read-only tools (Bedrock Converse
   tool use): logs, metrics, function configuration and the role's IAM policy,
   including an `iam:SimulatePrincipalPolicy` check. The loop is capped at 5 tool
   calls and 45 s. Setting `agent_version = "v1"` sends a fixed evidence bundle
   (filtered logs, metrics and configuration) in a single call instead.
6. It validates the JSON diagnosis, stores it with the tools used, latency, tokens
   and cost, and sends it to Telegram.

## Results

Live runs on 2026-12-11, one injected fault each, with the tool-using agent (v2):

| Fault | HTTP | Category / confidence | Root cause found | Tools | Cost |
| --- | --- | --- | --- | --- | --- |
| `iam` | 500 | `permisos` / high | Yes: action, table and minimal fix, confirmed with a policy simulation (`implicitDeny`) | 3 | $0.0031 |
| `throttle` | 503 | `throttling` / high | Partly: cites reserved concurrency 0, but reads it as excess traffic | 4 | $0.0030 |
| `timeout` | 500 | `timeout` / high | Partly: says it exceeds 3 s, not *why* | 3 | $0.0027 |

The v1 agent (fixed evidence, one call) got the same three categories for about
$0.001 and 1.4 s per diagnosis, but used fewer clues: it ignored the reserved
concurrency it had been given. Both versions lack domain knowledge rather than
data, which is what the runbooks on the roadmap address.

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
- **No long-lived credentials.** GitHub Actions deploys through OIDC roles (plan on
  pull requests, apply on `main`). The Telegram token lives in SSM Parameter Store
  as a SecureString.

## Repository layout

```
app/demo_app/      Demo Lambda that can be broken on purpose
app/diagnoser/     The agent: alarm, evidence, tools, llm, notify, store, handler
infra/bootstrap/   State bucket, OIDC roles, applied once by hand
infra/main/        Everything else, applied by GitHub Actions
scripts/           break.ps1, fix.ps1, send-requests.ps1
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

Tests run offline: `pytest -q`.

## Roadmap

- Runbooks retrieved with RAG on S3 Vectors to explain *why*, not only *what*
- Evaluation set to compare models on accuracy, latency and cost
- Forced structured output (a `submit_diagnosis` tool) instead of parsing free text
