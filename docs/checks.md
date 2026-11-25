# Static checks and pins

Status: tflint and checkov run on `infra/`. Both pass on the files in this repo with the skips below. Neither tool proves the Terraform is safe on a real account, and nothing was applied.

## Tools and pins

`tools.pins` holds one version per tool. `scripts/check_pins.py` compares it with the installed tools and with the AWS ruleset version in `.tflint.hcl`. A mismatch fails `make pins`.

- CI installs Terraform 1.15.2, the version in `tools.pins`.
- Terraform, tflint and its bundled terraform ruleset, the tflint AWS ruleset and checkov are pinned.
- tflint runs the `recommended` preset of the terraform ruleset and the AWS ruleset, over `infra/` and every module under it (`call_module_type = "all"`). The AWS ruleset is installed with `tflint --init`. Deep checking against an account is off, so no credentials are used. The Makefile passes the config file explicitly, because tflint looks for `.tflint.hcl` in each directory it checks. `make tflint` also runs the AWS rule `aws_instance_invalid_type` on `tests/tflint_fixture`, which holds one bad instance type and must fail, so a run where the AWS ruleset did not load fails.
- checkov runs with `--skip-download` (set in `.checkov.yaml`), so it makes no call to its vendor. It skips `infra/tests`, which holds `*.tftest.hcl` files that checkov cannot parse and that are not deployed.

## Skipped checkov checks

Each check below was failing on this code and was reviewed. None is fixed yet. The reason says why it was left. A skipped check is a known gap, not a pass.

| Check | Where | Reason |
| --- | --- | --- |
| `CKV_AWS_158` | Lambda log groups | Log groups use the default service encryption. A customer key needs a key policy statement for the logs service. Planned follow-up. |
| `CKV_AWS_50` | Lambda | X-Ray tracing is not enabled. The demo has no trace consumer. |
| `CKV_AWS_117` | Lambda | No VPC. The functions call only S3, Glue and Step Functions endpoints, and a VPC would need endpoints or a NAT gateway with a cost. |
| `CKV_AWS_116` | Lambda | No dead letter queue. The state machine and EventBridge retries are the failure path. Listed as a limit. |
| `CKV_AWS_173` | Lambda | Environment variables hold bucket names and settings only. The Terraform in this repo sets no secret values. They use the default key. |
| `CKV_AWS_272` | Lambda | No code signing. The code is built from the repo by Terraform. |
| `CKV_AWS_115` | Lambda | No reserved concurrency. The run starts one batch at a time through the state machine. Listed as a limit. |
| `CKV_AWS_195` | Glue job | No Glue security configuration. The job writes to the encrypted lake bucket only. Planned follow-up. |
| `CKV_AWS_284` | State machine | X-Ray tracing is not enabled, same reason as `CKV_AWS_50`. |
| `CKV_AWS_285` | State machine | No execution logging. Needs a log group and a role statement. Listed as a limit. |
| `CKV_AWS_111` | Key policy | Resource `*` in a key policy means the key itself. See docs/iam.md. |
| `CKV_AWS_356` | Key policy | Same as `CKV_AWS_111`. |
| `CKV_AWS_109` | Key policy | The account root has one statement with named key administration actions and one with named use actions, so the account can fix the key. See docs/iam.md. |
| `CKV2_AWS_62` | Buckets | The pipeline is started by one EventBridge rule on the landing bucket. Other buckets need no event notifications. |
| `CKV_AWS_144` | Buckets | No cross-region replication. The data is synthetic and a second region would double the storage cost. |
