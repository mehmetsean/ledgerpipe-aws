# IAM and wildcards

Status: the key policy, the bucket policies and the role policies for the five Lambda functions, the Glue job and the state machine are written in Terraform and checked with `terraform test` under mock providers. Nothing was applied to an account, so no policy was checked by AWS.

Rule: policies are built with `aws_iam_policy_document`, name their actions, and use no `*` action and no `*` resource. Each exception is listed here with a reason. `terraform test` checks the rule on the policy inputs (`infra/tests/storage.tftest.hcl`, `infra/tests/iam.tftest.hcl`), because under a mock provider the rendered JSON is a fake string.

## Key policy (`infra/modules/storage/kms.tf`)

- Resource `*` in both statements. In a key policy, the resource element refers to the key the policy is attached to, and the key policy resource element names the key itself, so `*` is used (https://docs.aws.amazon.com/kms/latest/developerguide/key-policy-overview.html).
- Principal: the account root, with named actions only: the key administration actions in the first statement and the use actions in the second. This lets IAM policies in the account grant the named use actions to roles, and it keeps the account able to fix the key. The use actions are `Decrypt`, `Encrypt`, `GenerateDataKey`, `GenerateDataKeyWithoutPlaintext`, `ReEncryptFrom` and `ReEncryptTo`. No `kms:*` action is used. The account id comes from `aws_caller_identity`, so no account id is in the files.

## Bucket policies (`infra/modules/storage/main.tf`)

- `s3:*` in the `DenyInsecureTransport` statement of every bucket. It is a Deny on `aws:SecureTransport` false, so the wildcard can only remove access, and a list of actions would leave out any action AWS adds later. This is the only wildcard action. The test requires that any wildcard action sits in a Deny statement.
- `access-logs` has one Allow: `s3:PutObject` on `logs/*` for the log delivery service principal, limited by `aws:SourceAccount` and by `aws:SourceArn` of the three source buckets.

## Role policies (`infra/modules/iam/main.tf`)

One role per function and one for the Glue job, each with an `access` policy and a `logs` policy. The state machine role has an `access` policy only. Every trust policy names one service principal and is limited by `aws:SourceAccount`. The role policies are built from names, so no role depends on a function or the state machine and there is no cycle: the ARNs of the functions, the job and the machine are written out from the names and the account, region and partition data sources.

| Role | Actions | Resources |
| --- | --- | --- |
| `on_landing` | `s3:GetObject` | landing `batches/*` |
| `on_landing` | `s3:ListBucket` | the landing bucket, prefix `batches/*` |
| `on_landing` | `states:StartExecution`, `states:DescribeExecution` | the state machine, its executions |
| `quality_gate` | `s3:GetObject`, `s3:GetObjectTagging` | landing `batches/*` |
| `quality_gate` | `s3:ListBucket` | the landing bucket, prefixes `batches/*` and `rejected/*` |
| `quality_gate` | `s3:PutObject`, `s3:PutObjectTagging`, `s3:DeleteObject` | landing `rejected/*` |
| `quality_gate` | `s3:PutObject` | lake `runs/*` |
| `copy_to_bronze` | `s3:GetObject`, `s3:GetObjectTagging` | landing `batches/*` |
| `copy_to_bronze` | `s3:ListBucket` | the landing bucket, prefix `batches/*` |
| `copy_to_bronze` | `s3:PutObject`, `s3:PutObjectTagging` | lake `bronze/*` |
| `swap_silver` | `s3:ListBucket` | the lake bucket, prefix `silver/*` |
| `swap_silver` | `s3:PutObjectTagging` | lake `silver/*` |
| `swap_silver` | `glue:GetDatabase`, `glue:GetTable`, `glue:UpdateTable` | catalog, database `ledger_silver`, the silver tables |
| `swap_silver` | `glue:GetPartitions`, `glue:BatchCreatePartition`, `glue:BatchUpdatePartition` | catalog, database `ledger_silver`, table `journal_lines` |
| `run_report` | `s3:PutObject` | lake `runs/*` |
| Glue job | `s3:GetObject` | lake `bronze/*` and `code/*` |
| Glue job | `s3:ListBucket` | the lake bucket, prefixes `bronze/*` and `code/*` |
| Glue job | `s3:PutObject`, `s3:AbortMultipartUpload` | lake `silver/*` |
| state machine | `lambda:InvokeFunction` | the four step functions, not `on_landing` |
| state machine | `glue:StartJobRun`, `glue:GetJobRun`, `glue:GetJobRuns`, `glue:BatchStopJobRun` | the transform job |
| state machine | `events:PutTargets`, `events:PutRule`, `events:DescribeRule` | EventBridge rules matching `StepFunctionsGetEventsFor*` (wildcard, see below, name unchecked) |
| state machine | `athena:StartQueryExecution`, `athena:GetQueryExecution`, `athena:StopQueryExecution`, `athena:GetDataCatalog` | the workgroup, the data catalog |
| state machine | `glue:GetDatabase`, `glue:GetTable`, `glue:CreateTable`, `glue:UpdateTable` | catalog, silver and gold databases, silver tables, gold tables |
| state machine | `s3:GetBucketLocation`, `s3:ListBucket`, `s3:GetObject`, `s3:PutObject`, `s3:AbortMultipartUpload` | the results bucket, `results/*` |

Every role that reads or writes an encrypted bucket has one `kms` statement on the key of the storage module, with `kms:Decrypt` and `kms:GenerateDataKey` (`on_landing` only `Decrypt`, `run_report` only `GenerateDataKey`). `swap_silver` has none, because it lists keys and sets tags and reads no object data. The key policy delegates these actions to IAM (see above). The action table check in `tests/test_iam_doc.py` leaves the `kms` actions out; `infra/tests/iam.tftest.hcl` pins them for every role.

The test `infra/tests/iam.tftest.hcl` pins the exact set of actions of every role, so an added or removed action fails it. `s3:PutObjectTagging` and `s3:GetObjectTagging` on the copy roles are a precaution, because a copy can carry the tags of the source. Whether the copy needs them was not checked on AWS.

### Wildcards in role policies

Every resource or condition value with a `*` in the role policies is in this table. `tests/test_iam_doc.py` fails when the Terraform file has a wildcard that is not in the first column, or the first column has one that the file does not have. The test `iam.tftest.hcl` pins the full list of resources with a wildcard. The text before a tail in the Terraform file is a bucket, a table or an account part and is not repeated here.

| Tail | Where | Why |
| --- | --- | --- |
| `/batches/*` | landing object ARN | Batch ids are not known when Terraform runs. Object actions need an object ARN. |
| `/rejected/*` | landing object ARN | One folder per batch, created at run time. |
| `/runs/*` | lake object ARN | One report folder per batch. |
| `/bronze/*` | lake object ARN | One folder per table and batch. |
| `/code/*` | lake object ARN | The Glue job reads its script and zip. The two file names are fixed, but the prefix keeps a new wheel readable. |
| `/silver/*` | lake object ARN | One folder per table and batch, and the old ones that swap_silver tags. |
| `/results/*` | results bucket object ARN | Athena writes one file per query. |
| `:rule/StepFunctionsGetEventsFor*` | event rules in the state machine role | Step Functions may create EventBridge rules for `.sync` integrations. The rule name prefix was not checked against AWS docs or a real run, so the policy matches it with a wildcard. |
| `:*` | log stream ARN of a log group, and the executions of the state machine | The log stream names are made at run time, so the policy names the log group and all of its streams. `states:DescribeExecution` takes an execution ARN, and the execution names are made at run time. |
| `/*` | gold table ARNs | The gold views are created by the state machine, not by Terraform, so the names are not known (see design.md). Limited to database `ledger_gold`. |
| `batches/*` | `s3:prefix` condition of `s3:ListBucket` | Limits listing to the prefix. |
| `rejected/*` | `s3:prefix` condition of `s3:ListBucket` | Same. |
| `silver/*` | `s3:prefix` condition of `s3:ListBucket` | Same. |
| `bronze/*` | `s3:prefix` condition of `s3:ListBucket` | Same. |
| `code/*` | `s3:prefix` condition of `s3:ListBucket` | Same. |
| `results/*` | `s3:prefix` condition of `s3:ListBucket` | Same. |

### Limits of the role policies

- Not run on AWS. A missing action shows up only in a real run. Known open points: a `HEAD` on a missing key may answer 403 instead of 404 when the `s3:ListBucket` grant has a prefix condition, because the condition key `s3:prefix` is absent on a `HEAD`; the handlers then raise an AWS error and do not return `incomplete`. The view queries may need read access to the silver data in S3 and `glue:GetPartitions` on the silver tables, which the state machine role does not have. Neither point was checked against AWS.
- The EventBridge permissions of the state machine role were not checked on real AWS, and neither was the rule name prefix.
- The state machine has no logging configuration, so it has no CloudWatch Logs statement.
- `swap_silver` tags the old objects after `UpdateTable`. If tagging fails, the table already points at the new batch and the old objects stay untagged, so the lifecycle rule does not expire them. The handler raises and the run ends in `ReportFailed`. Nothing repairs the missing tags today.
- `run_report` checks only the report bucket (`LAKE_BUCKET`). It gets `LANDING_BUCKET` like every function but never reads the landing bucket, and its role has no access to it.
- The IAM user or role that runs `terraform apply` needs its own rights. They are not in this repo.
