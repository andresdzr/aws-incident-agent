# DynamoDB throttling

Category: throttling. Service: Amazon DynamoDB.

## Symptoms
- Log lines with `ProvisionedThroughputExceededException` or `ThrottlingException` from DynamoDB.
- Metrics `ThrottledRequests`, `ReadThrottleEvents` or `WriteThrottleEvents` > 0.
- Higher latency and HTTP 500 when the SDK runs out of retries.

## How to confirm
- `aws dynamodb describe-table --table-name <table>`: check `BillingModeSummary` (`PAY_PER_REQUEST` or `PROVISIONED`) and provisioned capacity.
- Compare `ConsumedReadCapacityUnits` / `ConsumedWriteCapacityUnits` with provisioned capacity.
- On-demand tables can still throttle on a hot partition key or a sudden spike above twice the previous peak.

## Common causes
- Provisioned capacity too low, or auto scaling too slow for the spike.
- Hot partition: many requests to the same partition key.
- Large scans consuming all read capacity.

## Fix
- Provisioned: raise capacity or enable auto scaling; consider on-demand for spiky traffic.
- Hot key: redesign the partition key or add write sharding.
- Replace scans with queries; use SDK retries with backoff (boto3 `retries={"mode": "adaptive"}`).

## How to verify
- `ThrottledRequests` returns to 0 and errors stop in the logs.