data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

data "aws_region" "current" {}

locals {
  p = data.aws_partition.current.partition
  r = data.aws_region.current.region
  a = data.aws_caller_identity.current.account_id

  landing = "arn:${local.p}:s3:::${var.landing_bucket}"
  lake    = "arn:${local.p}:s3:::${var.lake_bucket}"
  results = "arn:${local.p}:s3:::${var.results_bucket}"

  function_arns     = { for k, n in var.function_names : k => "arn:${local.p}:lambda:${local.r}:${local.a}:function:${n}" }
  state_machine_arn = "arn:${local.p}:states:${local.r}:${local.a}:stateMachine:${var.state_machine_name}"
  execution_arn     = "arn:${local.p}:states:${local.r}:${local.a}:execution:${var.state_machine_name}"
  glue_job_arn      = "arn:${local.p}:glue:${local.r}:${local.a}:job/${var.glue_job_name}"

  catalog_arn  = "arn:${local.p}:glue:${local.r}:${local.a}:catalog"
  silver_db    = "arn:${local.p}:glue:${local.r}:${local.a}:database/ledger_silver"
  gold_db      = "arn:${local.p}:glue:${local.r}:${local.a}:database/ledger_gold"
  gold_tables  = "arn:${local.p}:glue:${local.r}:${local.a}:table/ledger_gold"
  silver_table = { for t in var.silver_tables : t => "arn:${local.p}:glue:${local.r}:${local.a}:table/ledger_silver/${t}" }

  workgroup_arn = "arn:${local.p}:athena:${local.r}:${local.a}:workgroup/${var.workgroup_name}"
  catalog_data  = "arn:${local.p}:athena:${local.r}:${local.a}:datacatalog/AwsDataCatalog"

  glue_log_groups = [
    "arn:${local.p}:logs:${local.r}:${local.a}:log-group:/aws-glue/python-jobs/output",
    "arn:${local.p}:logs:${local.r}:${local.a}:log-group:/aws-glue/python-jobs/error",
  ]

  role_names = merge(
    var.function_names,
    { glue = var.glue_job_name, state_machine = var.state_machine_name },
  )

  role_services = merge(
    { for k in keys(var.function_names) : k => "lambda.amazonaws.com" },
    { glue = "glue.amazonaws.com", state_machine = "states.amazonaws.com" },
  )
}

data "aws_iam_policy_document" "assume" {
  for_each = local.role_services

  statement {
    sid     = "AssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = [each.value]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.a]
    }
  }
}

data "aws_iam_policy_document" "logs" {
  for_each = var.function_names

  statement {
    sid       = "WriteLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["arn:${local.p}:logs:${local.r}:${local.a}:log-group:/aws/lambda/${each.value}:*"]
  }
}

data "aws_iam_policy_document" "glue_logs" {
  statement {
    sid       = "CreateLogGroups"
    effect    = "Allow"
    actions   = ["logs:CreateLogGroup"]
    resources = local.glue_log_groups
  }

  statement {
    sid       = "WriteLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = [for g in local.glue_log_groups : "${g}:*"]
  }
}

data "aws_iam_policy_document" "on_landing" {
  statement {
    sid       = "ReadManifestAndFiles"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${local.landing}/batches/*"]
  }

  statement {
    sid       = "ListBatches"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.landing]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["batches/*"]
    }
  }

  statement {
    sid       = "StartRuns"
    effect    = "Allow"
    actions   = ["states:StartExecution"]
    resources = [local.state_machine_arn]
  }

  statement {
    sid       = "DescribeRuns"
    effect    = "Allow"
    actions   = ["states:DescribeExecution"]
    resources = ["${local.execution_arn}:*"]
  }

  statement {
    sid       = "ReadWithKey"
    effect    = "Allow"
    actions   = ["kms:Decrypt"]
    resources = [var.kms_key_arn]
  }
}

data "aws_iam_policy_document" "quality_gate" {
  statement {
    sid       = "ReadBatch"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:GetObjectTagging"]
    resources = ["${local.landing}/batches/*"]
  }

  statement {
    sid       = "ListBatchAndRejected"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.landing]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["batches/*", "rejected/*"]
    }
  }

  statement {
    sid       = "WriteRejected"
    effect    = "Allow"
    actions   = ["s3:PutObject", "s3:PutObjectTagging", "s3:DeleteObject"]
    resources = ["${local.landing}/rejected/*"]
  }

  statement {
    sid       = "WriteCheckReport"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = ["${local.lake}/runs/*"]
  }

  statement {
    sid       = "UseKey"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
}

data "aws_iam_policy_document" "copy_to_bronze" {
  statement {
    sid       = "ReadBatch"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:GetObjectTagging"]
    resources = ["${local.landing}/batches/*"]
  }

  statement {
    sid       = "ListBatches"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.landing]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["batches/*"]
    }
  }

  statement {
    sid       = "WriteBronze"
    effect    = "Allow"
    actions   = ["s3:PutObject", "s3:PutObjectTagging"]
    resources = ["${local.lake}/bronze/*"]
  }

  statement {
    sid       = "UseKey"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
}

data "aws_iam_policy_document" "swap_silver" {
  statement {
    sid       = "ListSilver"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.lake]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["silver/*"]
    }
  }

  statement {
    sid       = "TagOldSilver"
    effect    = "Allow"
    actions   = ["s3:PutObjectTagging"]
    resources = ["${local.lake}/silver/*"]
  }

  statement {
    sid       = "ReadSilverCatalog"
    effect    = "Allow"
    actions   = ["glue:GetDatabase"]
    resources = [local.catalog_arn, local.silver_db]
  }

  statement {
    sid       = "ReadAndSwapTables"
    effect    = "Allow"
    actions   = ["glue:GetTable", "glue:UpdateTable"]
    resources = concat([local.catalog_arn, local.silver_db], values(local.silver_table))
  }

  statement {
    sid       = "SwapPartitions"
    effect    = "Allow"
    actions   = ["glue:GetPartitions", "glue:BatchCreatePartition", "glue:BatchUpdatePartition"]
    resources = [local.catalog_arn, local.silver_db, local.silver_table[var.partitioned_table]]
  }
}

data "aws_iam_policy_document" "run_report" {
  statement {
    sid       = "WriteRunReport"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = ["${local.lake}/runs/*"]
  }

  statement {
    sid       = "WriteWithKey"
    effect    = "Allow"
    actions   = ["kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
}

data "aws_iam_policy_document" "glue" {
  statement {
    sid       = "ReadBronzeAndCode"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${local.lake}/bronze/*", "${local.lake}/code/*"]
  }

  statement {
    sid       = "ListBronze"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.lake]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["bronze/*", "code/*"]
    }
  }

  statement {
    sid       = "WriteSilver"
    effect    = "Allow"
    actions   = ["s3:PutObject", "s3:AbortMultipartUpload"]
    resources = ["${local.lake}/silver/*"]
  }

  statement {
    sid       = "UseKey"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
}

data "aws_iam_policy_document" "state_machine" {
  statement {
    sid       = "InvokeSteps"
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [for k in ["quality_gate", "copy_to_bronze", "swap_silver", "run_report"] : local.function_arns[k]]
  }

  statement {
    sid       = "RunTransformJob"
    effect    = "Allow"
    actions   = ["glue:StartJobRun", "glue:GetJobRun", "glue:GetJobRuns", "glue:BatchStopJobRun"]
    resources = [local.glue_job_arn]
  }

  statement {
    sid       = "WaitForSyncTasks"
    effect    = "Allow"
    actions   = ["events:PutTargets", "events:PutRule", "events:DescribeRule"]
    resources = ["arn:${local.p}:events:${local.r}:${local.a}:rule/StepFunctionsGetEventsFor*"]
  }

  statement {
    sid       = "RunViewQueries"
    effect    = "Allow"
    actions   = ["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:StopQueryExecution"]
    resources = [local.workgroup_arn]
  }

  statement {
    sid       = "ReadDataCatalog"
    effect    = "Allow"
    actions   = ["athena:GetDataCatalog"]
    resources = [local.catalog_data]
  }

  statement {
    sid       = "ReadCatalogForViews"
    effect    = "Allow"
    actions   = ["glue:GetDatabase"]
    resources = [local.catalog_arn, local.silver_db, local.gold_db]
  }

  statement {
    sid       = "ReadSilverTables"
    effect    = "Allow"
    actions   = ["glue:GetTable"]
    resources = concat([local.catalog_arn, local.silver_db], values(local.silver_table))
  }

  statement {
    sid       = "ManageGoldViews"
    effect    = "Allow"
    actions   = ["glue:GetTable", "glue:CreateTable", "glue:UpdateTable"]
    resources = [local.catalog_arn, local.gold_db, "${local.gold_tables}/*"]
  }

  statement {
    sid       = "LocateResultsBucket"
    effect    = "Allow"
    actions   = ["s3:GetBucketLocation"]
    resources = [local.results]
  }

  statement {
    sid       = "ListResults"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [local.results]

    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["results/*"]
    }
  }

  statement {
    sid       = "ReadWriteResults"
    effect    = "Allow"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload"]
    resources = ["${local.results}/results/*"]
  }

  statement {
    sid       = "UseKey"
    effect    = "Allow"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
}

locals {
  access = {
    on_landing     = data.aws_iam_policy_document.on_landing.json
    quality_gate   = data.aws_iam_policy_document.quality_gate.json
    copy_to_bronze = data.aws_iam_policy_document.copy_to_bronze.json
    swap_silver    = data.aws_iam_policy_document.swap_silver.json
    run_report     = data.aws_iam_policy_document.run_report.json
    glue           = data.aws_iam_policy_document.glue.json
    state_machine  = data.aws_iam_policy_document.state_machine.json
  }

  log_policies = merge(
    { for k, d in data.aws_iam_policy_document.logs : k => d.json },
    { glue = data.aws_iam_policy_document.glue_logs.json },
  )
}

resource "aws_iam_role" "this" {
  for_each = local.role_names

  name               = each.value
  assume_role_policy = data.aws_iam_policy_document.assume[each.key].json
}

resource "aws_iam_role_policy" "access" {
  for_each = local.access

  name   = "access"
  role   = aws_iam_role.this[each.key].id
  policy = each.value
}

resource "aws_iam_role_policy" "logs" {
  for_each = local.log_policies

  name   = "logs"
  role   = aws_iam_role.this[each.key].id
  policy = each.value
}
