mock_provider "archive" {}

mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}"
    }
  }
}

variables {
  bucket_prefix = "example-ledgerpipe"
}

run "root_wires_the_modules" {
  command = plan

  assert {
    condition = (
      output.workgroup_name == "ledgerpipe"
      && output.database_names["gold"] == "ledger_gold"
      && output.bucket_names["lake"] == "example-ledgerpipe-lake"
      && length(output.bucket_names) == 4
    )
    error_message = "The root outputs must come from the three modules."
  }

  assert {
    condition     = module.athena.workgroup_name == "ledgerpipe"
    error_message = "The athena module must be wired."
  }
}

run "root_wires_compute_orchestration_and_iam" {
  command = plan

  override_data {
    target          = module.iam.data.aws_caller_identity.current
    override_during = plan
    values          = { account_id = "111122223333" }
  }

  override_data {
    target          = module.iam.data.aws_region.current
    override_during = plan
    values          = { region = "us-east-1" }
  }

  override_data {
    target          = module.iam.data.aws_partition.current
    override_during = plan
    values          = { partition = "aws" }
  }

  assert {
    condition = (
      output.glue_job_name == "ledgerpipe-transform"
      && output.rule_name == "ledgerpipe-manifest-created"
      && jsonencode(output.function_names) == jsonencode({
        copy_to_bronze = "ledgerpipe-copy_to_bronze"
        on_landing     = "ledgerpipe-on_landing"
        quality_gate   = "ledgerpipe-quality_gate"
        run_report     = "ledgerpipe-run_report"
        swap_silver    = "ledgerpipe-swap_silver"
      })
    )
    error_message = "The root outputs must name the job, the rule and the five functions."
  }

  assert {
    condition = (
      module.iam.state_machine_arn == "arn:aws:states:us-east-1:111122223333:stateMachine:ledgerpipe-run"
      && module.iam.function_arns["on_landing"] == "arn:aws:lambda:us-east-1:111122223333:function:ledgerpipe-on_landing"
    )
    error_message = "The iam module must build the state machine ARN from the machine name."
  }
}

run "root_defaults_and_key_output" {
  command = plan

  override_resource {
    target          = module.storage.aws_kms_key.this
    override_during = plan
    values          = { arn = "arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000" }
  }

  assert {
    condition     = var.region == "us-east-1" && var.log_retention_days == 14 && var.superseded_expiry_days == 7
    error_message = "The region defaults to us-east-1 and Lambda logs are kept 14 days."
  }

  assert {
    condition     = output.kms_key_arn == "arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"
    error_message = "The root output kms_key_arn is the storage key ARN."
  }
}

run "bucket_prefix_with_capitals_is_rejected" {
  command = plan

  variables {
    bucket_prefix = "Example-Ledgerpipe"
  }

  expect_failures = [var.bucket_prefix]
}

run "bucket_prefix_that_is_too_short_is_rejected" {
  command = plan

  variables {
    bucket_prefix = "ab"
  }

  expect_failures = [var.bucket_prefix]
}

run "bucket_prefix_of_32_characters_is_accepted" {
  command = plan

  variables {
    bucket_prefix = "abcdefghijklmnopqrstuvwxyz012345"
  }

  assert {
    condition     = length(var.bucket_prefix) == 32 && output.bucket_names["lake"] == "abcdefghijklmnopqrstuvwxyz012345-lake"
    error_message = "A prefix of 32 characters is valid."
  }
}

run "bucket_prefix_of_33_characters_is_rejected" {
  command = plan

  variables {
    bucket_prefix = "abcdefghijklmnopqrstuvwxyz0123456"
  }

  expect_failures = [var.bucket_prefix]
}

run "bucket_prefix_of_4_characters_is_accepted" {
  command = plan

  variables {
    bucket_prefix = "abcd"
  }

  assert {
    condition     = output.bucket_names["lake"] == "abcd-lake"
    error_message = "A prefix of 4 characters is valid."
  }
}

run "bucket_prefix_of_3_characters_is_rejected" {
  command = plan

  variables {
    bucket_prefix = "abc"
  }

  expect_failures = [var.bucket_prefix]
}
