# Lambda timeout or slowness caused by low memory

Category: timeout. Service: AWS Lambda.

## Symptoms
- `REPORT` lines show `Max Memory Used` at 90% or more of `Memory Size` (for example 118 MB of 128 MB), together with timeouts, out-of-memory errors or a clear rise in `Duration`. Memory use below 90% with no errors is normal and is not a cause.
- `Duration` grows steadily, sometimes ending in `Status: timeout`.
- Possible crash lines: `Runtime.OutOfMemory`, `Runtime exited with error: signal: killed`.

## How to confirm
- Compare `Max Memory Used` with `Memory Size` in several `REPORT` lines.
- `aws lambda get-function-configuration --function-name <fn>` to read `MemorySize` and `Timeout`.
- Lambda gives CPU in proportion to memory: a function at 128 MB doing CPU work is also CPU-starved.

## Common causes
- `memory_size` too low for the workload (large payloads, big libraries, data processing).
- Memory leak across warm invocations (global caches that keep growing).

## Fix
- Raise `memory_size` in Terraform (for example 128 MB to 512 MB) and redeploy; measure cost versus duration.
- Fix leaks: bound global caches, stream large objects instead of loading them whole.

## How to verify
- `Max Memory Used` stays clearly below `Memory Size` and `Duration` drops.
- No `Status: timeout` or out-of-memory errors in new invocations.