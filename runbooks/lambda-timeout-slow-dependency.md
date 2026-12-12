# Lambda timeout caused by a slow dependency

Category: timeout. Service: AWS Lambda.

## Symptoms
- `REPORT` log line with `Status: timeout` and `Duration` equal to the configured timeout (for example `Duration: 3000.00 ms` with a 3 s timeout).
- Python 3.13 runtimes may not print a `Task timed out` line; the `REPORT` line is the reliable signal.
- HTTP API returns 500 to clients while the function times out.
- CloudWatch `Errors` and `Duration` alarms fire close together.

## How to confirm
- Search the function logs for INFO lines with the CloudWatch Logs filter pattern `INFO` (the default error pattern skips them). The last call that started before the `REPORT ... Status: timeout` line and never logged a result is the slow dependency (for example `calling_slow_dependency`, HTTP calls, database queries).
- `aws lambda get-function-configuration --function-name <fn>` and compare `Timeout` with the `Duration` metric (p99/max).
- If `Max Memory Used` is close to `Memory Size`, check the low-memory runbook instead.

## Common causes
- A downstream API, database or AWS service responding slowly or not at all.
- No client-side timeout on the dependency call, so the function waits until Lambda kills it.
- A recent change added a slow call (sleep, retry loop, large query).

## Fix
- Find and fix the slow dependency, or remove the injected delay.
- Set a client timeout on every outbound call that is shorter than the function timeout, and return a controlled error.
- Raising the Lambda timeout is only a stopgap: it hides the slow dependency and raises cost.

## How to verify
- New `REPORT` lines show `Duration` well below the timeout and no `Status: timeout`.
- `Errors` returns to 0 and clients get HTTP 200.
