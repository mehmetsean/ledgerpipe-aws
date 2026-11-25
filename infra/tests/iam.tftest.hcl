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

run "every_statement_is_pinned_exactly" {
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
    condition = jsonencode({
      for s in data.aws_iam_policy_document.on_landing.statement : s.sid => {
        effect    = s.effect
        actions   = s.actions
        resources = s.resources
        condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
      }
      }) == jsonencode({
      ReadManifestAndFiles = {
        effect    = "Allow"
        actions   = toset(["s3:GetObject"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-landing/batches/*"])
        condition = []
      }
      ListBatches = {
        effect    = "Allow"
        actions   = toset(["s3:ListBucket"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-landing"])
        condition = [{ test = "StringLike", variable = "s3:prefix", values = toset(["batches/*"]) }]
      }
      StartRuns = {
        effect    = "Allow"
        actions   = toset(["states:StartExecution"])
        resources = toset(["arn:aws:states:us-east-1:111122223333:stateMachine:ledgerpipe-run"])
        condition = []
      }
      DescribeRuns = {
        effect    = "Allow"
        actions   = toset(["states:DescribeExecution"])
        resources = toset(["arn:aws:states:us-east-1:111122223333:execution:ledgerpipe-run:*"])
        condition = []
      }
      ReadWithKey = {
        effect    = "Allow"
        actions   = toset(["kms:Decrypt"])
        resources = toset(["arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"])
        condition = []
      }
    })
    error_message = "The on_landing policy must hold exactly these statements, actions, resources and conditions."
  }

  assert {
    condition = jsonencode({
      for s in data.aws_iam_policy_document.quality_gate.statement : s.sid => {
        effect    = s.effect
        actions   = s.actions
        resources = s.resources
        condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
      }
      }) == jsonencode({
      ReadBatch = {
        effect    = "Allow"
        actions   = toset(["s3:GetObject", "s3:GetObjectTagging"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-landing/batches/*"])
        condition = []
      }
      ListBatchAndRejected = {
        effect    = "Allow"
        actions   = toset(["s3:ListBucket"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-landing"])
        condition = [{ test = "StringLike", variable = "s3:prefix", values = toset(["batches/*", "rejected/*"]) }]
      }
      WriteRejected = {
        effect    = "Allow"
        actions   = toset(["s3:PutObject", "s3:PutObjectTagging", "s3:DeleteObject"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-landing/rejected/*"])
        condition = []
      }
      WriteCheckReport = {
        effect    = "Allow"
        actions   = toset(["s3:PutObject"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-lake/runs/*"])
        condition = []
      }
      UseKey = {
        effect    = "Allow"
        actions   = toset(["kms:Decrypt", "kms:GenerateDataKey"])
        resources = toset(["arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"])
        condition = []
      }
    })
    error_message = "The quality_gate policy must hold exactly these statements, actions, resources and conditions."
  }

  assert {
    condition = jsonencode({
      for s in data.aws_iam_policy_document.copy_to_bronze.statement : s.sid => {
        effect    = s.effect
        actions   = s.actions
        resources = s.resources
        condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
      }
      }) == jsonencode({
      ReadBatch = {
        effect    = "Allow"
        actions   = toset(["s3:GetObject", "s3:GetObjectTagging"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-landing/batches/*"])
        condition = []
      }
      ListBatches = {
        effect    = "Allow"
        actions   = toset(["s3:ListBucket"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-landing"])
        condition = [{ test = "StringLike", variable = "s3:prefix", values = toset(["batches/*"]) }]
      }
      WriteBronze = {
        effect    = "Allow"
        actions   = toset(["s3:PutObject", "s3:PutObjectTagging"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-lake/bronze/*"])
        condition = []
      }
      UseKey = {
        effect    = "Allow"
        actions   = toset(["kms:Decrypt", "kms:GenerateDataKey"])
        resources = toset(["arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"])
        condition = []
      }
    })
    error_message = "The copy_to_bronze policy must hold exactly these statements, actions, resources and conditions."
  }

  assert {
    condition = jsonencode({
      for s in data.aws_iam_policy_document.swap_silver.statement : s.sid => {
        effect    = s.effect
        actions   = s.actions
        resources = s.resources
        condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
      }
      }) == jsonencode({
      ListSilver = {
        effect    = "Allow"
        actions   = toset(["s3:ListBucket"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-lake"])
        condition = [{ test = "StringLike", variable = "s3:prefix", values = toset(["silver/*"]) }]
      }
      TagOldSilver = {
        effect    = "Allow"
        actions   = toset(["s3:PutObjectTagging"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-lake/silver/*"])
        condition = []
      }
      ReadSilverCatalog = {
        effect    = "Allow"
        actions   = toset(["glue:GetDatabase"])
        resources = toset(["arn:aws:glue:us-east-1:111122223333:catalog", "arn:aws:glue:us-east-1:111122223333:database/ledger_silver"])
        condition = []
      }
      ReadAndSwapTables = {
        effect    = "Allow"
        actions   = toset(["glue:GetTable", "glue:UpdateTable"])
        resources = toset(["arn:aws:glue:us-east-1:111122223333:catalog", "arn:aws:glue:us-east-1:111122223333:database/ledger_silver", "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/accounts", "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/journal_lines", "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/vendors"])
        condition = []
      }
      SwapPartitions = {
        effect    = "Allow"
        actions   = toset(["glue:GetPartitions", "glue:BatchCreatePartition", "glue:BatchUpdatePartition"])
        resources = toset(["arn:aws:glue:us-east-1:111122223333:catalog", "arn:aws:glue:us-east-1:111122223333:database/ledger_silver", "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/journal_lines"])
        condition = []
      }
    })
    error_message = "The swap_silver policy must hold exactly these statements, actions, resources and conditions."
  }

  assert {
    condition = jsonencode({
      for s in data.aws_iam_policy_document.run_report.statement : s.sid => {
        effect    = s.effect
        actions   = s.actions
        resources = s.resources
        condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
      }
      }) == jsonencode({
      WriteRunReport = {
        effect    = "Allow"
        actions   = toset(["s3:PutObject"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-lake/runs/*"])
        condition = []
      }
      WriteWithKey = {
        effect    = "Allow"
        actions   = toset(["kms:GenerateDataKey"])
        resources = toset(["arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"])
        condition = []
      }
    })
    error_message = "The run_report policy must hold exactly these statements, actions, resources and conditions."
  }

  assert {
    condition = jsonencode({
      for s in data.aws_iam_policy_document.glue.statement : s.sid => {
        effect    = s.effect
        actions   = s.actions
        resources = s.resources
        condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
      }
      }) == jsonencode({
      ReadBronzeAndCode = {
        effect    = "Allow"
        actions   = toset(["s3:GetObject"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-lake/bronze/*", "arn:aws:s3:::example-ledgerpipe-lake/code/*"])
        condition = []
      }
      ListBronze = {
        effect    = "Allow"
        actions   = toset(["s3:ListBucket"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-lake"])
        condition = [{ test = "StringLike", variable = "s3:prefix", values = toset(["bronze/*", "code/*"]) }]
      }
      WriteSilver = {
        effect    = "Allow"
        actions   = toset(["s3:PutObject", "s3:AbortMultipartUpload"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-lake/silver/*"])
        condition = []
      }
      UseKey = {
        effect    = "Allow"
        actions   = toset(["kms:Decrypt", "kms:GenerateDataKey"])
        resources = toset(["arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"])
        condition = []
      }
    })
    error_message = "The glue policy must hold exactly these statements, actions, resources and conditions."
  }

  assert {
    condition = jsonencode({
      for s in data.aws_iam_policy_document.state_machine.statement : s.sid => {
        effect    = s.effect
        actions   = s.actions
        resources = s.resources
        condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
      }
      }) == jsonencode({
      InvokeSteps = {
        effect    = "Allow"
        actions   = toset(["lambda:InvokeFunction"])
        resources = toset(["arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-quality_gate", "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-copy_to_bronze", "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-swap_silver", "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-run_report"])
        condition = []
      }
      RunTransformJob = {
        effect    = "Allow"
        actions   = toset(["glue:StartJobRun", "glue:GetJobRun", "glue:GetJobRuns", "glue:BatchStopJobRun"])
        resources = toset(["arn:aws:glue:us-east-1:111122223333:job/ledgerpipe-transform"])
        condition = []
      }
      WaitForSyncTasks = {
        effect    = "Allow"
        actions   = toset(["events:PutTargets", "events:PutRule", "events:DescribeRule"])
        resources = toset(["arn:aws:events:us-east-1:111122223333:rule/StepFunctionsGetEventsFor*"])
        condition = []
      }
      RunViewQueries = {
        effect    = "Allow"
        actions   = toset(["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:StopQueryExecution"])
        resources = toset(["arn:aws:athena:us-east-1:111122223333:workgroup/ledgerpipe"])
        condition = []
      }
      ReadDataCatalog = {
        effect    = "Allow"
        actions   = toset(["athena:GetDataCatalog"])
        resources = toset(["arn:aws:athena:us-east-1:111122223333:datacatalog/AwsDataCatalog"])
        condition = []
      }
      ReadCatalogForViews = {
        effect    = "Allow"
        actions   = toset(["glue:GetDatabase"])
        resources = toset(["arn:aws:glue:us-east-1:111122223333:catalog", "arn:aws:glue:us-east-1:111122223333:database/ledger_silver", "arn:aws:glue:us-east-1:111122223333:database/ledger_gold"])
        condition = []
      }
      ReadSilverTables = {
        effect    = "Allow"
        actions   = toset(["glue:GetTable"])
        resources = toset(["arn:aws:glue:us-east-1:111122223333:catalog", "arn:aws:glue:us-east-1:111122223333:database/ledger_silver", "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/accounts", "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/journal_lines", "arn:aws:glue:us-east-1:111122223333:table/ledger_silver/vendors"])
        condition = []
      }
      ManageGoldViews = {
        effect    = "Allow"
        actions   = toset(["glue:GetTable", "glue:CreateTable", "glue:UpdateTable"])
        resources = toset(["arn:aws:glue:us-east-1:111122223333:catalog", "arn:aws:glue:us-east-1:111122223333:database/ledger_gold", "arn:aws:glue:us-east-1:111122223333:table/ledger_gold/*"])
        condition = []
      }
      LocateResultsBucket = {
        effect    = "Allow"
        actions   = toset(["s3:GetBucketLocation"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-athena-results"])
        condition = []
      }
      ListResults = {
        effect    = "Allow"
        actions   = toset(["s3:ListBucket"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-athena-results"])
        condition = [{ test = "StringLike", variable = "s3:prefix", values = toset(["results/*"]) }]
      }
      ReadWriteResults = {
        effect    = "Allow"
        actions   = toset(["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"])
        resources = toset(["arn:aws:s3:::example-ledgerpipe-athena-results/results/*"])
        condition = []
      }
      UseKey = {
        effect    = "Allow"
        actions   = toset(["kms:Decrypt", "kms:GenerateDataKey"])
        resources = toset(["arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"])
        condition = []
      }
    })
    error_message = "The state_machine policy must hold exactly these statements, actions, resources and conditions."
  }

  assert {
    condition = jsonencode({
      for s in data.aws_iam_policy_document.glue_logs.statement : s.sid => {
        effect    = s.effect
        actions   = s.actions
        resources = s.resources
        condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
      }
      }) == jsonencode({
      CreateLogGroups = {
        effect    = "Allow"
        actions   = toset(["logs:CreateLogGroup"])
        resources = toset(["arn:aws:logs:us-east-1:111122223333:log-group:/aws-glue/python-jobs/output", "arn:aws:logs:us-east-1:111122223333:log-group:/aws-glue/python-jobs/error"])
        condition = []
      }
      WriteLogs = {
        effect    = "Allow"
        actions   = toset(["logs:CreateLogStream", "logs:PutLogEvents"])
        resources = toset(["arn:aws:logs:us-east-1:111122223333:log-group:/aws-glue/python-jobs/output:*", "arn:aws:logs:us-east-1:111122223333:log-group:/aws-glue/python-jobs/error:*"])
        condition = []
      }
    })
    error_message = "The glue_logs policy must hold exactly these statements, actions, resources and conditions."
  }

  assert {
    condition = alltrue([
      for k, d in data.aws_iam_policy_document.logs :
      jsonencode({
        for s in d.statement : s.sid => {
          effect    = s.effect
          actions   = s.actions
          resources = s.resources
          condition = [for c in s.condition : { test = c.test, variable = c.variable, values = c.values }]
        }
        }) == jsonencode({
        WriteLogs = {
          effect    = "Allow"
          actions   = toset(["logs:CreateLogStream", "logs:PutLogEvents"])
          resources = toset(["arn:aws:logs:us-east-1:111122223333:log-group:/aws/lambda/ledgerpipe-${k}:*"])
          condition = []
        }
      })
    ]) && length(data.aws_iam_policy_document.logs) == 5
    error_message = "Each Lambda log policy writes streams and events to its own log group and never creates a group."
  }
}

run "each_role_policy_is_its_own_document" {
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

  override_data {
    target          = data.aws_iam_policy_document.on_landing
    override_during = plan
    values          = { json = "{\"Id\":\"doc-on_landing\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.quality_gate
    override_during = plan
    values          = { json = "{\"Id\":\"doc-quality_gate\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.copy_to_bronze
    override_during = plan
    values          = { json = "{\"Id\":\"doc-copy_to_bronze\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.swap_silver
    override_during = plan
    values          = { json = "{\"Id\":\"doc-swap_silver\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.run_report
    override_during = plan
    values          = { json = "{\"Id\":\"doc-run_report\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.glue
    override_during = plan
    values          = { json = "{\"Id\":\"doc-glue\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.state_machine
    override_during = plan
    values          = { json = "{\"Id\":\"doc-state_machine\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.glue_logs
    override_during = plan
    values          = { json = "{\"Id\":\"doc-glue_logs\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.logs["on_landing"]
    override_during = plan
    values          = { json = "{\"Id\":\"doc-logs-on_landing\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.logs["quality_gate"]
    override_during = plan
    values          = { json = "{\"Id\":\"doc-logs-quality_gate\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.logs["copy_to_bronze"]
    override_during = plan
    values          = { json = "{\"Id\":\"doc-logs-copy_to_bronze\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.logs["swap_silver"]
    override_during = plan
    values          = { json = "{\"Id\":\"doc-logs-swap_silver\"}" }
  }

  override_data {
    target          = data.aws_iam_policy_document.logs["run_report"]
    override_during = plan
    values          = { json = "{\"Id\":\"doc-logs-run_report\"}" }
  }

  assert {
    condition     = aws_iam_role_policy.access["on_landing"].policy == "{\"Id\":\"doc-on_landing\"}" && aws_iam_role_policy.access["on_landing"].name == "access"
    error_message = "The on_landing role must get the on_landing policy document."
  }

  assert {
    condition     = aws_iam_role_policy.access["quality_gate"].policy == "{\"Id\":\"doc-quality_gate\"}" && aws_iam_role_policy.access["quality_gate"].name == "access"
    error_message = "The quality_gate role must get the quality_gate policy document."
  }

  assert {
    condition     = aws_iam_role_policy.access["copy_to_bronze"].policy == "{\"Id\":\"doc-copy_to_bronze\"}" && aws_iam_role_policy.access["copy_to_bronze"].name == "access"
    error_message = "The copy_to_bronze role must get the copy_to_bronze policy document."
  }

  assert {
    condition     = aws_iam_role_policy.access["swap_silver"].policy == "{\"Id\":\"doc-swap_silver\"}" && aws_iam_role_policy.access["swap_silver"].name == "access"
    error_message = "The swap_silver role must get the swap_silver policy document."
  }

  assert {
    condition     = aws_iam_role_policy.access["run_report"].policy == "{\"Id\":\"doc-run_report\"}" && aws_iam_role_policy.access["run_report"].name == "access"
    error_message = "The run_report role must get the run_report policy document."
  }

  assert {
    condition     = aws_iam_role_policy.access["glue"].policy == "{\"Id\":\"doc-glue\"}" && aws_iam_role_policy.access["glue"].name == "access"
    error_message = "The glue role must get the glue policy document."
  }

  assert {
    condition     = aws_iam_role_policy.access["state_machine"].policy == "{\"Id\":\"doc-state_machine\"}" && aws_iam_role_policy.access["state_machine"].name == "access"
    error_message = "The state_machine role must get the state_machine policy document."
  }

  assert {
    condition     = aws_iam_role_policy.logs["on_landing"].policy == "{\"Id\":\"doc-logs-on_landing\"}" && aws_iam_role_policy.logs["on_landing"].name == "logs"
    error_message = "The on_landing role must get its own log policy."
  }

  assert {
    condition     = aws_iam_role_policy.logs["quality_gate"].policy == "{\"Id\":\"doc-logs-quality_gate\"}" && aws_iam_role_policy.logs["quality_gate"].name == "logs"
    error_message = "The quality_gate role must get its own log policy."
  }

  assert {
    condition     = aws_iam_role_policy.logs["copy_to_bronze"].policy == "{\"Id\":\"doc-logs-copy_to_bronze\"}" && aws_iam_role_policy.logs["copy_to_bronze"].name == "logs"
    error_message = "The copy_to_bronze role must get its own log policy."
  }

  assert {
    condition     = aws_iam_role_policy.logs["swap_silver"].policy == "{\"Id\":\"doc-logs-swap_silver\"}" && aws_iam_role_policy.logs["swap_silver"].name == "logs"
    error_message = "The swap_silver role must get its own log policy."
  }

  assert {
    condition     = aws_iam_role_policy.logs["run_report"].policy == "{\"Id\":\"doc-logs-run_report\"}" && aws_iam_role_policy.logs["run_report"].name == "logs"
    error_message = "The run_report role must get its own log policy."
  }

  assert {
    condition     = aws_iam_role_policy.logs["glue"].policy == "{\"Id\":\"doc-glue_logs\"}" && length(aws_iam_role_policy.logs) == 6 && length(aws_iam_role_policy.access) == 7
    error_message = "Only the Glue role gets the Glue log policy and the machine role has no log policy."
  }
}

