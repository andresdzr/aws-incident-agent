# AccessDenied caused by AWS KMS

Category: permissions. Service: AWS KMS.

## Symptoms
- Log line with `KMS.AccessDeniedException`, `AccessDeniedException` mentioning `kms:Decrypt`, `kms:GenerateDataKey` or `kms:Encrypt`.
- Errors such as `KMSInvalidStateException` or `is pending deletion` / `is disabled`.
- Failures when reading encrypted SSM parameters, S3 objects, DynamoDB tables or Lambda environment variables.

## How to confirm
- Get the key ARN from the error message.
- `aws kms describe-key --key-id <key-arn>`: check `KeyState` (`Enabled`, `Disabled`, `PendingDeletion`).
- Check both sides: the role policy must allow the KMS action AND the key policy must allow the role (or the account root with IAM delegation).

## Common causes
- Execution role lacks `kms:Decrypt` (or `kms:GenerateDataKey` for writes) on the customer managed key.
- Key policy does not trust the role or the account.
- The key was disabled or scheduled for deletion.

## Fix
- Grant `kms:Decrypt` / `kms:GenerateDataKey` on the specific key ARN in the role policy (Terraform).
- Update the key policy if it does not delegate to IAM.
- Disabled key: `aws kms enable-key`. Pending deletion: `aws kms cancel-key-deletion`, then enable it.
- AWS managed keys (for example `alias/aws/ssm`) usually need no extra KMS permissions.

## How to verify
- The read or write succeeds and no new KMS errors appear in the logs.