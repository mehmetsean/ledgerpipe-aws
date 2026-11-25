mock_provider "aws" {}

variables {
  landing_bucket     = "example-ledgerpipe-landing"
  role_arn           = "arn:aws:iam::111122223333:role/ledgerpipe-run"
  state_machine_name = "ledgerpipe-run"
  glue_job_name      = "ledgerpipe-transform"
  workgroup_name     = "ledgerpipe"

  function_arns = {
    on_landing     = "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-on_landing"
    quality_gate   = "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-quality_gate"
    run_report     = "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-run_report"
    copy_to_bronze = "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-copy_to_bronze"
    swap_silver    = "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-swap_silver"
  }
}

run "rule_matches_only_manifest_objects_in_the_landing_bucket" {
  command = plan

  module {
    source = "./modules/orchestration"
  }

  override_resource {
    target          = aws_cloudwatch_event_rule.manifest
    override_during = plan
    values          = { arn = "arn:aws:events:us-east-1:111122223333:rule/ledgerpipe-manifest-created" }
  }

  assert {
    condition = jsondecode(aws_cloudwatch_event_rule.manifest.event_pattern) == {
      source      = ["aws.s3"]
      detail-type = ["Object Created"]
      detail = {
        bucket = { name = ["example-ledgerpipe-landing"] }
        object = { key = [{ wildcard = "batches/*/manifest.json" }] }
      }
    }
    error_message = "The rule must match Object Created events for batches/<id>/manifest.json in the landing bucket."
  }

  assert {
    condition     = aws_cloudwatch_event_target.on_landing.arn == "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-on_landing" && aws_cloudwatch_event_target.on_landing.rule == aws_cloudwatch_event_rule.manifest.name
    error_message = "The rule targets on_landing."
  }

  assert {
    condition = (
      one(aws_cloudwatch_event_target.on_landing.retry_policy).maximum_retry_attempts == 3
      && one(aws_cloudwatch_event_target.on_landing.retry_policy).maximum_event_age_in_seconds == 3600
    )
    error_message = "The target retries 3 times within one hour."
  }

  assert {
    condition = (
      aws_lambda_permission.events.principal == "events.amazonaws.com"
      && aws_lambda_permission.events.action == "lambda:InvokeFunction"
      && aws_lambda_permission.events.function_name == "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-on_landing"
      && aws_lambda_permission.events.source_arn == aws_cloudwatch_event_rule.manifest.arn
    )
    error_message = "Only this rule may invoke on_landing."
  }

  assert {
    condition = (
      aws_lambda_permission.events.statement_id == "AllowManifestRule"
      && aws_cloudwatch_event_rule.manifest.name == "ledgerpipe-manifest-created"
      && aws_cloudwatch_event_rule.manifest.description == "A batch manifest.json was created in the landing bucket."
    )
    error_message = "The permission statement id, the rule name and the rule description are pinned."
  }
}

run "output_state_machine_arn_is_the_machine_not_the_rule" {
  command = plan

  module {
    source = "./modules/orchestration"
  }

  override_resource {
    target          = aws_sfn_state_machine.this
    override_during = plan
    values          = { arn = "arn:aws:states:us-east-1:111122223333:stateMachine:ledgerpipe-run" }
  }

  override_resource {
    target          = aws_cloudwatch_event_rule.manifest
    override_during = plan
    values          = { arn = "arn:aws:events:us-east-1:111122223333:rule/ledgerpipe-manifest-created" }
  }

  assert {
    condition     = output.state_machine_arn == "arn:aws:states:us-east-1:111122223333:stateMachine:ledgerpipe-run" && output.state_machine_arn == aws_sfn_state_machine.this.arn && output.state_machine_arn != aws_cloudwatch_event_rule.manifest.arn
    error_message = "The output state_machine_arn is the ARN of the state machine."
  }
}

run "state_machine_definition_parses_and_names_the_right_arns" {
  command = plan

  module {
    source = "./modules/orchestration"
  }

  assert {
    condition = (
      aws_sfn_state_machine.this.name == "ledgerpipe-run"
      && aws_sfn_state_machine.this.role_arn == "arn:aws:iam::111122223333:role/ledgerpipe-run"
      && aws_sfn_state_machine.this.type == "STANDARD"
    )
    error_message = "The machine is a standard machine named ledgerpipe-run with the given role."
  }

  assert {
    condition = (
      jsondecode(aws_sfn_state_machine.this.definition).StartAt == "QualityGate"
      && jsondecode(aws_sfn_state_machine.this.definition).States.QualityGate.Parameters.FunctionName == "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-quality_gate"
      && jsondecode(aws_sfn_state_machine.this.definition).States.CopyToBronze.Parameters.FunctionName == "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-copy_to_bronze"
      && jsondecode(aws_sfn_state_machine.this.definition).States.SwapSilver.Parameters.FunctionName == "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-swap_silver"
    )
    error_message = "The three task states call the quality_gate, copy_to_bronze and swap_silver functions."
  }

  assert {
    condition = alltrue([
      for s in ["ReportRejected", "ReportSucceeded", "ReportFailed"] :
      jsondecode(aws_sfn_state_machine.this.definition).States[s].Parameters.FunctionName == "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-run_report"
    ])
    error_message = "All three report states call run_report."
  }

  assert {
    condition = (
      jsondecode(aws_sfn_state_machine.this.definition).States.Transform.Parameters.JobName == "ledgerpipe-transform"
      && jsondecode(aws_sfn_state_machine.this.definition).States.CreateViews.ItemProcessor.States.CreateView.Parameters.WorkGroup == "ledgerpipe"
    )
    error_message = "Transform starts the Glue job and CreateView uses the workgroup."
  }

  assert {
    condition = (
      jsondecode(aws_sfn_state_machine.this.definition).StartAt == "QualityGate"
      && jsondecode(aws_sfn_state_machine.this.definition).States.QualityChoice.Default == "ReportRejected"
      && jsondecode(aws_sfn_state_machine.this.definition).States.QualityChoice.Choices[0].Next == "CopyToBronze"
      && jsondecode(aws_sfn_state_machine.this.definition).States.CopyToBronze.Next == "Transform"
      && jsondecode(aws_sfn_state_machine.this.definition).States.Transform.Next == "SwapSilver"
      && jsondecode(aws_sfn_state_machine.this.definition).States.SwapSilver.Next == "GoldQueries"
    )
    error_message = "The happy path runs QualityGate, CopyToBronze, Transform, SwapSilver, then the views, and a rejected batch goes to ReportRejected."
  }

  assert {
    condition = alltrue([
      for k, s in jsondecode(aws_sfn_state_machine.this.definition).States :
      alltrue([for c in s.Catch : c.Next == (k == "ReportFailed" ? "RunFailed" : "ReportFailed")]) if contains(keys(s), "Catch")
    ])
    error_message = "Every Catch goes to ReportFailed, and the Catch of ReportFailed goes to RunFailed."
  }

  assert {
    condition     = !strcontains(aws_sfn_state_machine.this.definition, "ledgerpipe-on_landing") && !strcontains(aws_sfn_state_machine.this.definition, "$${")
    error_message = "The definition has no placeholder left and never calls on_landing."
  }

  assert {
    condition = alltrue([
      for k, s in jsondecode(aws_sfn_state_machine.this.definition).States :
      s.Type != "Task" || contains([
        "arn:aws:states:::lambda:invoke",
        "arn:aws:states:::glue:startJobRun.sync",
      ], s.Resource)
    ])
    error_message = "Top level task states use the Lambda or the Glue integration."
  }
}

run "gold_queries_come_from_the_sql_files_in_name_order" {
  command = plan

  module {
    source = "./modules/orchestration"
  }

  assert {
    condition     = jsondecode(aws_sfn_state_machine.this.definition).States.GoldQueries.Type == "Pass" && jsondecode(aws_sfn_state_machine.this.definition).States.CreateViews.ItemsPath == "$.gold_queries"
    error_message = "GoldQueries is a Pass state that CreateViews reads."
  }

  assert {
    condition = (
      length(jsondecode(aws_sfn_state_machine.this.definition).States.GoldQueries.Result) > 0
      && jsonencode([for q in jsondecode(aws_sfn_state_machine.this.definition).States.GoldQueries.Result : q.name]) == jsonencode(sort([for q in jsondecode(aws_sfn_state_machine.this.definition).States.GoldQueries.Result : q.name]))
      && jsondecode(aws_sfn_state_machine.this.definition).States.GoldQueries.Result[0].name == "01_dim_account"
    )
    error_message = "The queries are not empty, are in name order and start with 01_dim_account."
  }

  assert {
    condition = alltrue([
      for q in jsondecode(aws_sfn_state_machine.this.definition).States.GoldQueries.Result :
      startswith(q.sql, "CREATE OR REPLACE VIEW ledger_gold.") && strcontains(q.sql, "ledger_gold.${replace(q.name, "/^[0-9]+_/", "")} AS")
    ])
    error_message = "Each query creates the view that its file name says."
  }
}
