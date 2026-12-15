# AccessDenied caused by a missing IAM permission

Category: permissions. Service: AWS IAM.

## Symptoms
- Log line with `AccessDeniedException` and `is not authorized to perform: <service>:<Action> on resource: <arn>`.
- Message ends with `because no identity-based policy allows the <service>:<Action> action` (implicit deny) or `with an explicit deny` (explicit deny).
- `Errors` alarm fires and HTTP API returns 500 for the affected route.

## How to confirm
- Read the exact action and resource ARN from the error message.
- First check that the resource in the ARN exists (`check_resource` for a DynamoDB table, or `aws dynamodb describe-table`). IAM is evaluated before AWS checks that the resource exists, so a wrong name (for example a table with an unexpected suffix such as `-v2`) also gives `AccessDenied`. If the resource does not exist, this runbook does not apply: it is a configuration error, see `lambda-config-missing-resource`.
- `aws iam simulate-principal-policy --policy-source-arn <role-arn> --action-names <service>:<Action> --resource-arns <arn>`: `implicitDeny` means the permission is missing; `explicitDeny` means a Deny statement, SCP or permission boundary blocks it.
- List the role policies: `aws iam list-role-policies` and `aws iam get-role-policy`.

## Common causes
- New code calls an API (for example `dynamodb:UpdateItem`) that the execution role was never granted.
- The policy grants the action on a different resource ARN (missing `/index/*`, a table that was renamed in Terraform but not in the policy). Only when the resource really exists.
- An explicit Deny in another policy or a permission boundary.

## Fix
- Never grant a permission on a resource that does not exist: it only turns the error into `ResourceNotFoundException`. Fix the name instead.
- Add only the missing action on the specific resource ARN to the role policy in Terraform, then deploy. Do not use `"Action": "*"` or `"Resource": "*"`.
- For explicit deny, find and correct the Deny statement or boundary instead of adding more Allow statements.

## How to verify
- `simulate-principal-policy` returns `allowed`.
- The same request succeeds and no new `AccessDeniedException` lines appear.
