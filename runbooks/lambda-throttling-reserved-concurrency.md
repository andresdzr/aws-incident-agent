# Lambda throttling caused by reserved concurrency

Category: throttling. Service: AWS Lambda.

## Symptoms
- CloudWatch metric `Throttles` > 0 while `Invocations` drops to 0.
- HTTP API returns 503 Service Unavailable.
- No new log lines from the function: requests never reach the code.

## How to confirm
- `aws lambda get-function-concurrency --function-name <fn>`
- `ReservedConcurrentExecutions: 0` means the function is disabled: every invocation is throttled.
- If it is greater than 0, compare it with the peak `ConcurrentExecutions` metric.

## Common causes
- Reserved concurrency set to 0 (manual kill switch or a bad change).
- Reserved concurrency too low for current traffic.

## Fix
- Reserved concurrency 0: run `aws lambda delete-function-concurrency --function-name <fn>`. Prefer this over setting a small value such as 1, which caps the function and throttles again under load. Raising client retries does NOT help.
- Too low: raise or remove the reservation; add retries with backoff in clients.

## How to verify
- `Throttles` returns to 0 and requests get HTTP 200 again.