# Lambda errors caused by a wrong configuration value

Category: configuration. Service: AWS Lambda.

## Symptoms
- `Errors` alarm fires right after a configuration change, with no new code deployed.
- A required environment variable is missing: the traceback ends in `os.environ["<NAME>"]` at module level (`in <module>`), the missing key is a variable name such as `'TABLE_NAME'`, and it fails during init, before the handler runs, on every invocation. Only this case: an error on a data field inside a handler function is a code error (`bad-deploy-code-error`).
- Logs show `AccessDenied` on a resource whose name is not in the role policy, for example a table with an unexpected suffix such as `-v2`: IAM is evaluated before AWS checks that the resource exists, so a wrong resource name looks like a missing permission.
- If the role allows the wrong name too (wildcards), logs show `ResourceNotFoundException` (`Requested resource not found`).
- Every invocation fails in the same way; HTTP API returns 500.

## How to confirm
- `get_function_config`: `last_modified` is a few minutes before the errors started, and `env_var_names` shows which variables the function has (a missing one points to the cause).
- `check_resource` with the table name from the `AccessDenied` message: `exists: false` confirms a wrong name, and `project_tables` shows the right one.
- Compare the resource name the function uses (for example `TABLE_NAME`) with the resources that really exist (`aws dynamodb list-tables`).
- The deploy pipeline did not run at that time: the change was made by hand or by a script, outside Terraform.

## Common causes
- An environment variable points to a renamed or deleted resource (table, bucket, queue).
- A required environment variable was removed.
- A manual change in the console that Terraform does not know about (drift).

## Fix
- Restore the right value with Terraform (`terraform apply` brings the variable back) or `aws lambda update-function-configuration --environment`.
- Avoid manual changes: manage environment variables only from Terraform and check drift with `terraform plan`.

## How to verify
- `Errors` returns to 0, requests get HTTP 200 and `terraform plan` shows no changes for the function.
