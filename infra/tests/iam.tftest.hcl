mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  landing_bucket     = "example-ledgerpipe-landing"
  lake_bucket        = "example-ledgerpipe-lake"
  results_bucket     = "example-ledgerpipe-athena-results"
  kms_key_arn        = "arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"
  glue_job_name      = "ledgerpipe-transform"
  state_machine_name = "ledgerpipe-run"
  workgroup_name     = "ledgerpipe"
  silver_tables      = ["accounts", "journal_lines", "vendors"]

  function_names = {
    on_landing     = "ledgerpipe-on_landing"
    quality_gate   = "ledgerpipe-quality_gate"
    run_report     = "ledgerpipe-run_report"
    copy_to_bronze = "ledgerpipe-copy_to_bronze"
    swap_silver    = "ledgerpipe-swap_silver"
  }
}

run "role_actions_are_exactly_the_ones_the_handlers_need" {
  command = plan

  module {
    source = "./modules/iam"
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition = toset(flatten([for s in data.aws_iam_policy_document.on_landing.statement : s.actions])) == toset([
      "s3:GetObject", "s3:ListBucket", "states:StartExecution", "states:DescribeExecution", "kms:Decrypt",
    ])
    error_message = "on_landing needs exactly these actions."
  }

  assert {
    condition = toset(flatten([for s in data.aws_iam_policy_document.quality_gate.statement : s.actions])) == toset([
      "s3:GetObject", "s3:GetObjectTagging", "s3:ListBucket", "s3:PutObject", "s3:PutObjectTagging", "s3:DeleteObject",
      "kms:Decrypt", "kms:GenerateDataKey",
    ])
    error_message = "quality_gate needs exactly these actions."
  }

  assert {
    condition = toset(flatten([for s in data.aws_iam_policy_document.copy_to_bronze.statement : s.actions])) == toset([
      "s3:GetObject", "s3:GetObjectTagging", "s3:ListBucket", "s3:PutObject", "s3:PutObjectTagging",
      "kms:Decrypt", "kms:GenerateDataKey",
    ])
    error_message = "copy_to_bronze needs exactly these actions."
  }

  assert {
    condition = toset(flatten([for s in data.aws_iam_policy_document.swap_silver.statement : s.actions])) == toset([
      "s3:ListBucket", "s3:PutObjectTagging", "glue:GetDatabase", "glue:GetTable", "glue:UpdateTable",
      "glue:GetPartitions", "glue:BatchCreatePartition", "glue:BatchUpdatePartition",
    ])
    error_message = "swap_silver needs exactly these actions."
  }

  assert {
    condition = toset(flatten([for s in data.aws_iam_policy_document.run_report.statement : s.actions])) == toset([
      "s3:PutObject", "kms:GenerateDataKey",
    ])
    error_message = "run_report needs exactly these actions."
  }

  assert {
    condition = toset(flatten([for s in data.aws_iam_policy_document.glue.statement : s.actions])) == toset([
      "s3:GetObject", "s3:ListBucket", "s3:PutObject", "s3:AbortMultipartUpload", "kms:Decrypt", "kms:GenerateDataKey",
    ])
    error_message = "The Glue job needs exactly these actions."
  }

  assert {
    condition = toset(flatten([for s in data.aws_iam_policy_document.state_machine.statement : s.actions])) == toset([
      "lambda:InvokeFunction",
      "events:PutTargets", "events:PutRule", "events:DescribeRule",
      "glue:StartJobRun", "glue:GetJobRun", "glue:GetJobRuns", "glue:BatchStopJobRun",
      "athena:StartQueryExecution", "athena:GetQueryExecution", "athena:StopQueryExecution", "athena:GetDataCatalog",
      "glue:GetDatabase", "glue:GetTable", "glue:CreateTable", "glue:UpdateTable",
      "s3:GetBucketLocation", "s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload",
      "kms:Decrypt", "kms:GenerateDataKey",
    ])
    error_message = "The state machine role needs exactly these actions."
  }
}

run "no_policy_has_a_wildcard_action" {
  command = plan

  module {
    source = "./modules/iam"
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition = alltrue([
      for d in concat(
        [
          data.aws_iam_policy_document.on_landing,
          data.aws_iam_policy_document.quality_gate,
          data.aws_iam_policy_document.copy_to_bronze,
          data.aws_iam_policy_document.swap_silver,
          data.aws_iam_policy_document.run_report,
          data.aws_iam_policy_document.glue,
          data.aws_iam_policy_document.state_machine,
          data.aws_iam_policy_document.glue_logs,
        ],
        values(data.aws_iam_policy_document.logs),
        values(data.aws_iam_policy_document.assume),
        ) : alltrue([
          for s in d.statement : s.effect == "Allow" && alltrue([for a in s.actions : !strcontains(a, "*")])
      ])
    ])
    error_message = "Every statement must be an Allow with no wildcard in an action."
  }
}

run "wildcard_resources_are_the_documented_ones" {
  command = plan

  module {
    source = "./modules/iam"
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition = toset(flatten([
      for d in concat(
        [
          data.aws_iam_policy_document.on_landing,
          data.aws_iam_policy_document.quality_gate,
          data.aws_iam_policy_document.copy_to_bronze,
          data.aws_iam_policy_document.swap_silver,
          data.aws_iam_policy_document.run_report,
          data.aws_iam_policy_document.glue,
          data.aws_iam_policy_document.state_machine,
          data.aws_iam_policy_document.glue_logs,
        ],
        values(data.aws_iam_policy_document.logs),
        ) : [
        for s in d.statement : [for r in s.resources : r if strcontains(r, "*")]
      ]
      ])) == toset([
      "arn:aws:s3:::example-ledgerpipe-landing/batches/*",
      "arn:aws:s3:::example-ledgerpipe-landing/rejected/*",
      "arn:aws:s3:::example-ledgerpipe-lake/runs/*",
      "arn:aws:s3:::example-ledgerpipe-lake/bronze/*",
      "arn:aws:s3:::example-ledgerpipe-lake/code/*",
      "arn:aws:s3:::example-ledgerpipe-lake/silver/*",
      "arn:aws:s3:::example-ledgerpipe-athena-results/results/*",
      "arn:aws:states:us-east-1:111122223333:execution:ledgerpipe-run:*",
      "arn:aws:glue:us-east-1:111122223333:table/ledger_gold/*",
      "arn:aws:events:us-east-1:111122223333:rule/StepFunctionsGetEventsFor*",
      "arn:aws:logs:us-east-1:111122223333:log-group:/aws/lambda/ledgerpipe-on_landing:*",
      "arn:aws:logs:us-east-1:111122223333:log-group:/aws/lambda/ledgerpipe-quality_gate:*",
      "arn:aws:logs:us-east-1:111122223333:log-group:/aws/lambda/ledgerpipe-run_report:*",
      "arn:aws:logs:us-east-1:111122223333:log-group:/aws/lambda/ledgerpipe-copy_to_bronze:*",
      "arn:aws:logs:us-east-1:111122223333:log-group:/aws/lambda/ledgerpipe-swap_silver:*",
      "arn:aws:logs:us-east-1:111122223333:log-group:/aws-glue/python-jobs/output:*",
      "arn:aws:logs:us-east-1:111122223333:log-group:/aws-glue/python-jobs/error:*",
    ])
    error_message = "The resources with a wildcard must be exactly the ones listed in docs/iam.md."
  }

  assert {
    condition = alltrue([
      for d in [
        data.aws_iam_policy_document.on_landing,
        data.aws_iam_policy_document.quality_gate,
        data.aws_iam_policy_document.copy_to_bronze,
        data.aws_iam_policy_document.swap_silver,
        data.aws_iam_policy_document.run_report,
        data.aws_iam_policy_document.glue,
        data.aws_iam_policy_document.state_machine,
        ] : alltrue([
          for s in d.statement : length(s.resources) > 0 && alltrue([for r in s.resources : r != "*"])
      ])
    ])
    error_message = "No statement may have an empty resource list or the resource *."
  }
}

run "object_writes_stay_under_their_prefix" {
  command = plan

  module {
    source = "./modules/iam"
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition = (
      one([for s in data.aws_iam_policy_document.quality_gate.statement : s if s.sid == "WriteRejected"]).actions == toset(["s3:PutObject", "s3:PutObjectTagging", "s3:DeleteObject"])
      && one([for s in data.aws_iam_policy_document.quality_gate.statement : s if s.sid == "WriteRejected"]).resources == toset(["arn:aws:s3:::example-ledgerpipe-landing/rejected/*"])
      && one([for s in data.aws_iam_policy_document.quality_gate.statement : s if s.sid == "WriteCheckReport"]).resources == toset(["arn:aws:s3:::example-ledgerpipe-lake/runs/*"])
    )
    error_message = "quality_gate may delete only under rejected/ of the landing bucket and write reports only under runs/."
  }

  assert {
    condition = (
      one([for s in data.aws_iam_policy_document.copy_to_bronze.statement : s if s.sid == "WriteBronze"]).resources == toset(["arn:aws:s3:::example-ledgerpipe-lake/bronze/*"])
      && one([for s in data.aws_iam_policy_document.run_report.statement : s if s.sid == "WriteRunReport"]).resources == toset(["arn:aws:s3:::example-ledgerpipe-lake/runs/*"])
      && one([for s in data.aws_iam_policy_document.glue.statement : s if s.sid == "WriteSilver"]).resources == toset(["arn:aws:s3:::example-ledgerpipe-lake/silver/*"])
    )
    error_message = "copy_to_bronze, run_report and the Glue job write only under their own prefix."
  }

  assert {
    condition = (
      one([for s in data.aws_iam_policy_document.swap_silver.statement : s if s.sid == "TagOldSilver"]).actions == toset(["s3:PutObjectTagging"])
      && one([for s in data.aws_iam_policy_document.swap_silver.statement : s if s.sid == "TagOldSilver"]).resources == toset(["arn:aws:s3:::example-ledgerpipe-lake/silver/*"])
    )
    error_message = "swap_silver may tag objects only under silver/."
  }
}

run "glue_and_state_machine_statements_are_scoped" {
  command = plan

  module {
    source = "./modules/iam"
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition = (
      one([for s in data.aws_iam_policy_document.swap_silver.statement : s if s.sid == "SwapPartitions"]).resources == toset([
        "arn:aws:glue:us-east-1:111122223333:catalog",
        "arn:aws:glue:us-east-1:111122223333:database/ledger_silver",
        "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/journal_lines",
      ])
      && one([for s in data.aws_iam_policy_document.swap_silver.statement : s if s.sid == "ReadAndSwapTables"]).resources == toset([
        "arn:aws:glue:us-east-1:111122223333:catalog",
        "arn:aws:glue:us-east-1:111122223333:database/ledger_silver",
        "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/accounts",
        "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/journal_lines",
        "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/vendors",
      ])
    )
    error_message = "Partition actions are limited to journal_lines and table actions to the silver tables."
  }

  assert {
    condition = (
      one([for s in data.aws_iam_policy_document.state_machine.statement : s if s.sid == "InvokeSteps"]).resources == toset([
        "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-quality_gate",
        "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-copy_to_bronze",
        "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-swap_silver",
        "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-run_report",
      ])
      && one([for s in data.aws_iam_policy_document.state_machine.statement : s if s.sid == "RunTransformJob"]).resources == toset(["arn:aws:glue:us-east-1:111122223333:job/ledgerpipe-transform"])
      && one([for s in data.aws_iam_policy_document.state_machine.statement : s if s.sid == "WaitForSyncTasks"]).actions == toset(["events:PutTargets", "events:PutRule", "events:DescribeRule"])
      && one([for s in data.aws_iam_policy_document.state_machine.statement : s if s.sid == "WaitForSyncTasks"]).resources == toset(["arn:aws:events:us-east-1:111122223333:rule/StepFunctionsGetEventsFor*"])
      && one([for s in data.aws_iam_policy_document.state_machine.statement : s if s.sid == "RunViewQueries"]).resources == toset(["arn:aws:athena:us-east-1:111122223333:workgroup/ledgerpipe"])
    )
    error_message = "The state machine invokes the four step functions (not on_landing), one job and one workgroup."
  }

  assert {
    condition = (
      one([for s in data.aws_iam_policy_document.on_landing.statement : s if s.sid == "StartRuns"]).resources == toset(["arn:aws:states:us-east-1:111122223333:stateMachine:ledgerpipe-run"])
      && one([for s in data.aws_iam_policy_document.on_landing.statement : s if s.sid == "DescribeRuns"]).actions == toset(["states:DescribeExecution"])
    )
    error_message = "on_landing starts only the ledgerpipe-run machine and describes its executions."
  }
}

run "every_data_role_uses_only_the_given_key" {
  command = plan

  module {
    source = "./modules/iam"
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition = alltrue([
      for d in [
        data.aws_iam_policy_document.on_landing,
        data.aws_iam_policy_document.quality_gate,
        data.aws_iam_policy_document.copy_to_bronze,
        data.aws_iam_policy_document.run_report,
        data.aws_iam_policy_document.glue,
        data.aws_iam_policy_document.state_machine,
      ] : length([for s in d.statement : s if anytrue([for a in s.actions : startswith(a, "kms:")])]) == 1
      && alltrue([
        for s in d.statement : s.resources == toset([var.kms_key_arn]) if anytrue([for a in s.actions : startswith(a, "kms:")])
      ])
    ])
    error_message = "Each role that touches an encrypted bucket has one kms statement on the given key only."
  }

  assert {
    condition     = length([for s in data.aws_iam_policy_document.swap_silver.statement : s if anytrue([for a in s.actions : startswith(a, "kms:")])]) == 0
    error_message = "swap_silver reads no data and needs no key."
  }
}

run "roles_are_assumed_by_the_right_service_and_account" {
  command = plan

  module {
    source = "./modules/iam"
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition     = length(aws_iam_role.this) == 7
    error_message = "Seven roles: five for Lambda, one for Glue and one for Step Functions."
  }

  assert {
    condition     = alltrue([for k, d in data.aws_iam_policy_document.assume : one(d.statement).actions == toset(["sts:AssumeRole"])])
    error_message = "Trust policies allow sts:AssumeRole only."
  }

  assert {
    condition = alltrue([
      for k, d in data.aws_iam_policy_document.assume :
      one(one(d.statement).principals).identifiers == toset([contains(["glue", "state_machine"], k) ? "${k == "glue" ? "glue" : "states"}.amazonaws.com" : "lambda.amazonaws.com"])
    ])
    error_message = "Lambda roles trust lambda, the Glue role trusts glue and the machine role trusts states."
  }

  assert {
    condition = alltrue([
      for k, d in data.aws_iam_policy_document.assume :
      toset(flatten([for c in one(d.statement).condition : c.values if c.variable == "aws:SourceAccount"])) == toset(["111122223333"])
    ])
    error_message = "Every trust policy is limited to this account."
  }

  assert {
    condition     = aws_iam_role.this["on_landing"].name == "ledgerpipe-on_landing" && aws_iam_role.this["glue"].name == "ledgerpipe-transform" && aws_iam_role.this["state_machine"].name == "ledgerpipe-run"
    error_message = "Role names follow the function, job and machine names."
  }
}

run "arns_are_built_from_the_names" {
  command = plan

  module {
    source = "./modules/iam"
  }

  override_data {
    target          = data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition = (
      output.state_machine_arn == "arn:aws:states:us-east-1:111122223333:stateMachine:ledgerpipe-run"
      && output.function_arns["swap_silver"] == "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-swap_silver"
      && length(output.function_arns) == 5
    )
    error_message = "ARNs come from the names, so no role depends on a function."
  }
}

run "function_names_need_the_five_keys" {
  command = plan

  module {
    source = "./modules/iam"
  }

  variables {
    function_names = {
      on_landing = "ledgerpipe-on_landing"
    }
  }

  expect_failures = [var.function_names]
}
