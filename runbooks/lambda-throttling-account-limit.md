# Lambda throttling caused by the account concurrency limit

Category: throttling. Service: AWS Lambda.

## Symptoms
- `Throttles` > 0 on one or more functions that have NO reserved concurrency.
- Account-level `ConcurrentExecutions` (or `ClaimedAccountConcurrency`) reaches the account limit.
- HTTP API returns 503; several functions are affected at the same time.

## How to confirm
- `aws lambda get-account-settings`: read `AccountLimit.ConcurrentExecutions` and `UnreservedConcurrentExecutions`.
- New accounts can have a very low limit (for example 10).
- `aws lambda get-function-concurrency --function-name <fn>` returns nothing, so this is not the reserved-concurrency case.

## Common causes
- A traffic spike or a long-running function using all available concurrency.
- Another function with large reserved concurrency leaving little unreserved capacity.
- Low default limit on a new account.

## Fix
- Request a higher limit in Service Quotas (`Concurrent executions` for Lambda).
- Reduce function `Duration` so each invocation frees capacity sooner.
- Buffer bursty work with SQS; reserve concurrency for critical functions.
- Clients should retry with exponential backoff.

## How to verify
- `Throttles` returns to 0 and account `ConcurrentExecutions` stays below the limit.
