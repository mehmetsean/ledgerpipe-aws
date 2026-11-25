mock_provider "aws" {}

variables {
  results_bucket = "example-ledgerpipe-athena-results"
  kms_key_arn    = "arn:aws:kms:us-east-1:111122223333:key/00000000-0000-0000-0000-000000000000"
}

run "workgroup_is_enforced_and_encrypted" {
  command = plan

  module {
    source = "./modules/athena"
  }

  assert {
    condition     = aws_athena_workgroup.this.name == "ledgerpipe"
    error_message = "The workgroup must be named ledgerpipe."
  }

  assert {
    condition     = aws_athena_workgroup.this.configuration[0].enforce_workgroup_configuration
    error_message = "The workgroup must enforce its configuration."
  }

  assert {
    condition = (
      aws_athena_workgroup.this.configuration[0].result_configuration[0].output_location == "s3://example-ledgerpipe-athena-results/results/"
      && aws_athena_workgroup.this.configuration[0].result_configuration[0].encryption_configuration[0].encryption_option == "SSE_KMS"
      && aws_athena_workgroup.this.configuration[0].result_configuration[0].encryption_configuration[0].kms_key_arn == var.kms_key_arn
    )
    error_message = "Results go to results/ in the results bucket, encrypted with the given key."
  }
}

run "cutoff_default_is_one_gibibyte" {
  command = plan

  module {
    source = "./modules/athena"
  }

  assert {
    condition     = aws_athena_workgroup.this.configuration[0].bytes_scanned_cutoff_per_query == 1073741824
    error_message = "The default cutoff is 1073741824 bytes."
  }
}

run "cutoff_follows_the_variable" {
  command = plan

  module {
    source = "./modules/athena"
  }

  variables {
    bytes_scanned_cutoff_per_query = 20000000
  }

  assert {
    condition     = aws_athena_workgroup.this.configuration[0].bytes_scanned_cutoff_per_query == 20000000
    error_message = "The cutoff must follow the variable."
  }
}

run "cutoff_below_athena_minimum_is_rejected" {
  command = plan

  module {
    source = "./modules/athena"
  }

  variables {
    bytes_scanned_cutoff_per_query = 9999999
  }

  expect_failures = [var.bytes_scanned_cutoff_per_query]
}

run "workgroup_state_engine_and_metrics" {
  command = plan

  module {
    source = "./modules/athena"
  }

  assert {
    condition     = aws_athena_workgroup.this.state == "ENABLED"
    error_message = "The workgroup must be ENABLED."
  }

  assert {
    condition     = aws_athena_workgroup.this.configuration[0].engine_version[0].selected_engine_version == "Athena engine version 3"
    error_message = "The workgroup must pin Athena engine version 3."
  }

  assert {
    condition     = aws_athena_workgroup.this.configuration[0].publish_cloudwatch_metrics_enabled
    error_message = "The workgroup must publish CloudWatch metrics."
  }
}
