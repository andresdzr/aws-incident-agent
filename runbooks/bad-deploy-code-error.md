# Code error after a deployment

Category: code error. Service: AWS Lambda.

## Symptoms
- `Errors` alarm fires shortly after a deployment.
- Logs show `[ERROR]` with a `Traceback`, for example `KeyError`, `TypeError`, `AttributeError`.
- Import failures: `Runtime.ImportModuleError` or `Unable to import module`, often on every invocation.
- HTTP API returns 500.

## How to confirm
- `aws lambda get-function-configuration --function-name <fn>`: compare `LastModified` with the time the errors started, and check `CodeSha256`.
- Check the last deploy run in GitHub Actions and the merged commit.
- The stack trace points to the file and line that fails.

## Common causes
- A bug in the new code path or an unhandled input.
- Missing dependency in the deployment package (import error).
- Wrong or missing environment variable after a configuration change.

## Fix
- Fastest: `git revert` the bad commit, merge and let the pipeline redeploy the previous code.
- Then fix the bug with a test that reproduces it before deploying again.
- Missing dependency: add it to the package and redeploy.

## How to verify
- `Errors` returns to 0, the stack trace no longer appears, and requests get HTTP 200.