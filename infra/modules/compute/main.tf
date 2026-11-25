locals {
  src = "${path.module}/../../../src"

  files = sort(tolist(fileset(local.src, "ledgerpipe/**/*.py")))

  settings = {
    on_landing     = { memory = 256, timeout = 60 }
    quality_gate   = { memory = 512, timeout = 240 }
    run_report     = { memory = 256, timeout = 30 }
    copy_to_bronze = { memory = 256, timeout = 120 }
    swap_silver    = { memory = 256, timeout = 240 }
  }

  environment = {
    for k, n in var.function_names : k => merge(
      { LANDING_BUCKET = var.landing_bucket, LAKE_BUCKET = var.lake_bucket },
      k == "on_landing" ? { STATE_MACHINE_ARN = var.state_machine_arn } : {},
    )
  }

  code_key   = "code/ledgerpipe.zip"
  script_key = "code/glue_job.py"
}

data "archive_file" "code" {
  type        = "zip"
  output_path = "${path.module}/.build/ledgerpipe.zip"

  dynamic "source" {
    for_each = local.files

    content {
      content  = file("${local.src}/${source.value}")
      filename = source.value
    }
  }
}

resource "aws_cloudwatch_log_group" "lambda" {
  for_each = var.function_names

  name              = "/aws/lambda/${each.value}"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "this" {
  for_each = var.function_names

  function_name    = each.value
  role             = var.role_arns[each.key]
  runtime          = "python3.12"
  handler          = "ledgerpipe.handlers.${each.key}.handler"
  filename         = data.archive_file.code.output_path
  source_code_hash = data.archive_file.code.output_base64sha256
  memory_size      = local.settings[each.key].memory
  timeout          = local.settings[each.key].timeout

  environment {
    variables = local.environment[each.key]
  }

  depends_on = [aws_cloudwatch_log_group.lambda]
}

resource "aws_s3_object" "code" {
  bucket      = var.lake_bucket
  key         = local.code_key
  source      = data.archive_file.code.output_path
  source_hash = data.archive_file.code.output_md5
  kms_key_id  = var.kms_key_arn
}

resource "aws_s3_object" "script" {
  bucket      = var.lake_bucket
  key         = local.script_key
  source      = "${local.src}/ledgerpipe/glue_job.py"
  source_hash = filemd5("${local.src}/ledgerpipe/glue_job.py")
  kms_key_id  = var.kms_key_arn
}

resource "aws_glue_job" "transform" {
  name         = var.glue_job_name
  role_arn     = var.role_arns["glue"]
  glue_version = "3.0"
  max_capacity = 0.0625
  timeout      = 60

  command {
    name            = "pythonshell"
    python_version  = "3.9"
    script_location = "s3://${var.lake_bucket}/${aws_s3_object.script.key}"
  }

  default_arguments = {
    "--extra-py-files" = join(",", concat(["s3://${var.lake_bucket}/${aws_s3_object.code.key}"], var.extra_py_files))
    "--LAKE_BUCKET"    = var.lake_bucket
  }

  execution_property {
    max_concurrent_runs = 1
  }
}
