# AccessDenied caused by a missing IAM permission

Category: permissions. Service: AWS IAM.

## Symptoms
- Log line with `AccessDeniedException` and `is not authorized to perform: <service>:<Action> on resource: <arn>`.
- Message ends with `because no identity-based policy allows the <service>:<Action> action` (implicit deny) or `with an explicit deny` (explicit deny).
- `Errors` alarm fires and HTTP API returns 500 for the affected route.

## How to confirm
- Read the exact action and resource ARN from the error message.
- `aws iam simulate-principal-policy --policy-source-arn <role-arn> --action-names <service>:<Action> --resource-arns <arn>`: `implicitDeny` means the permission is missing; `explicitDeny` means a Deny statement, SCP or permission boundary blocks it.
- List the role policies: `aws iam list-role-policies` and `aws iam get-role-policy`.

## Common causes
- New code calls an API (for example `dynamodb:UpdateItem`) that the execution role was never granted.
- The policy grants the action on a different resource ARN (wrong table, missing `/index/*`).
- An explicit Deny in another policy or a permission boundary.

## Fix
- Add only the missing action on the specific resource ARN to the role policy in Terraform, then deploy. Do not use `"Action": "*"` or `"Resource": "*"`.
- For explicit deny, find and correct the Deny statement or boundary instead of adding more Allow statements.

## How to verify
- `simulate-principal-policy` returns `allowed`.
- The same request succeeds and no new `AccessDeniedException` lines appear.
