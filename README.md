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
    agent -->|logs, metrics, config| cw["CloudWatch Logs,<br/>Metrics, Lambda API"]
    agent -->|Converse API| bedrock["Amazon Bedrock<br/>Nova 2 Lite"]
    agent --> telegram["Telegram"]
    agent --> diagnoses[("DynamoDB<br/>diagnoses")]
    rule -. delivery failed .-> dlq["SQS DLQ"]
    agent -. failed after retry .-> dlq
```

1. A demo app (API Gateway + Lambda + DynamoDB) can be broken on purpose with
   `scripts/break.ps1`. Today it injects a timeout.
2. CloudWatch alarms on `Errors`, `Duration` and `Throttles` change to `ALARM`.
3. EventBridge sends the state change to the `diagnoser` Lambda.
4. The agent takes a 5-minute lock per function in DynamoDB, so the two alarms
   a single timeout raises become one incident.
5. It collects evidence from the last 15 minutes: filtered and deduplicated logs,
   per-minute metrics and the function configuration.
6. It asks Amazon Nova 2 Lite (Bedrock Converse API) for a strict JSON diagnosis,
   validates it, stores it with latency, tokens and cost, and sends it to Telegram.

## Results

First end-to-end run with an injected timeout:

| Metric | Value |
| --- | --- |
| Alarm to EventBridge | ~80 s (CloudWatch evaluation) |
| Diagnosis (Bedrock call) | 1.8 s |
| Tokens | 635 in, 287 out |
| Cost per diagnosis | ~$0.001 |
| Messages for 2 alarms | 1 (second alarm deduplicated) |
| Category / confidence | `timeout` / high, citing the `REPORT ... Status: timeout` log line |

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
- **Untrusted input.** Logs are passed to the model inside `<evidencias>` tags and
  treated as data. Only environment variable names, never values, leave the account.
- **No long-lived credentials.** GitHub Actions deploys through OIDC roles (plan on
  pull requests, apply on `main`). The Telegram token lives in SSM Parameter Store
  as a SecureString.

## Repository layout

```
app/demo_app/      Demo Lambda that can be broken on purpose
app/diagnoser/     The agent: alarm, evidence, llm, notify, store, handler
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
   .\scripts\break.ps1 timeout
   .\scripts\fix.ps1
   ```

Tests run offline: `pytest -q`.

## Roadmap

- More fault types (permissions, throttling, dependency errors)
- Runbooks retrieved with RAG on S3 Vectors to explain *why*, not only *what*
- Evaluation set to compare models on accuracy, latency and cost
