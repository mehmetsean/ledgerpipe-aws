locals {
  gold_dir = "${path.module}/../../../sql/gold"

  gold_queries = [
    for f in sort(tolist(fileset(local.gold_dir, "*.sql"))) : {
      name = trimsuffix(f, ".sql")
      sql  = file("${local.gold_dir}/${f}")
    }
  ]

  definition = templatefile("${path.module}/../../statemachine/ledgerpipe-run.asl.json.tftpl", {
    quality_gate_arn   = var.function_arns["quality_gate"]
    copy_to_bronze_arn = var.function_arns["copy_to_bronze"]
    swap_silver_arn    = var.function_arns["swap_silver"]
    run_report_arn     = var.function_arns["run_report"]
    glue_job_name      = var.glue_job_name
    athena_workgroup   = var.workgroup_name
    gold_queries       = jsonencode(local.gold_queries)
  })
}

resource "aws_sfn_state_machine" "this" {
  name       = var.state_machine_name
  role_arn   = var.role_arn
  type       = "STANDARD"
  definition = local.definition
}

resource "aws_cloudwatch_event_rule" "manifest" {
  name        = "ledgerpipe-manifest-created"
  description = "A batch manifest.json was created in the landing bucket."

  event_pattern = jsonencode({
    source      = ["aws.s3"]
    detail-type = ["Object Created"]
    detail = {
      bucket = { name = [var.landing_bucket] }
      object = { key = [{ wildcard = "batches/*/manifest.json" }] }
    }
  })
}

resource "aws_cloudwatch_event_target" "on_landing" {
  rule = aws_cloudwatch_event_rule.manifest.name
  arn  = var.function_arns["on_landing"]

  retry_policy {
    maximum_event_age_in_seconds = 3600
    maximum_retry_attempts       = 3
  }
}

resource "aws_lambda_permission" "events" {
  statement_id  = "AllowManifestRule"
  action        = "lambda:InvokeFunction"
  function_name = var.function_arns["on_landing"]
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.manifest.arn
}
