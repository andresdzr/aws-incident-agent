# Code error after a deployment

Category: code error. Service: AWS Lambda.

## Symptoms
- `Errors` alarm fires, usually shortly after a deployment (or when new input reaches a code path that was never exercised).
- Logs show `[ERROR]` with a `Traceback` that ends inside the application code (a function of the handler module), for example `KeyError: 'price'` in `apply_vat`, `TypeError: can only concatenate str (not "int") to str`, `AttributeError`.
- `KeyError` on a field of the data (a dict key from a request or a database item) is a code bug, even if the configuration did not change.
- Import failures: `Runtime.ImportModuleError` or `Unable to import module`, often on every invocation.
- HTTP API returns 500.

## How to confirm
- `aws lambda get-function-configuration --function-name <fn>`: compare `LastModified` with the time the errors started, and check `CodeSha256`.
- Check the last deploy run in GitHub Actions and the merged commit.
- The stack trace points to the file, function and line that fails; the function is application code, not `os.environ` at module level (that is a missing environment variable, see `lambda-config-missing-resource`).

## Common causes
- A bug in the new code path or an unhandled input.
- Missing dependency in the deployment package (import error).
- Code that assumes a field is always present or always has the same type (missing `.get()`, no validation).

## Fix
- Fastest: `git revert` the bad commit, merge and let the pipeline redeploy the previous code.
- Then fix the bug with a test that reproduces it before deploying again.
- Missing dependency: add it to the package and redeploy.

## How to verify
- `Errors` returns to 0, the stack trace no longer appears, and requests get HTTP 200.