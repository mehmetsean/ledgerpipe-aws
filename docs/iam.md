# IAM and wildcards

Status: early build. Only the key policy and the bucket policies exist. The roles for the Lambda functions, the Glue job and the state machine are planned.

Rule: policies are built with `aws_iam_policy_document`, name their actions, and use no `*` action and no `*` resource. Each exception is listed here with a reason. `terraform test` checks the rule on the policy inputs (`infra/tests/storage.tftest.hcl`), because under a mock provider the rendered JSON is a fake string.

## Key policy (`infra/modules/storage/kms.tf`)

- Resource `*` in both statements. In a key policy, the resource element refers to the key the policy is attached to, and AWS requires `*` there (https://docs.aws.amazon.com/kms/latest/developerguide/key-policy-overview.html).
- Principal: the account root, with named actions only. This lets IAM policies in the account grant the named use actions to roles, and it keeps the account able to fix the key. The use actions are `Decrypt`, `Encrypt`, `GenerateDataKey`, `GenerateDataKeyWithoutPlaintext`, `ReEncryptFrom` and `ReEncryptTo`. No `kms:*` action is used. The account id comes from `aws_caller_identity`, so no account id is in the files.

## Bucket policies (`infra/modules/storage/main.tf`)

- `s3:*` in the `DenyInsecureTransport` statement of every bucket. It is a Deny on `aws:SecureTransport` false, so the wildcard can only remove access, and a list of actions would leave out any action AWS adds later. This is the only wildcard action. The test requires that any wildcard action sits in a Deny statement.
- `access-logs` has one Allow: `s3:PutObject` on `logs/*` for the log delivery service principal, limited by `aws:SourceAccount` and by `aws:SourceArn` of the three source buckets.

## Not yet written

The role policies, with `glue:UpdateTable`, `glue:BatchUpdatePartition`, `s3:PutObjectTagging` and the other actions named in [spec.md](spec.md), are planned.
